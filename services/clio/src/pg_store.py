"""PostgreSQL-backed KV store for clio mirroring :mod:`dynamo_client`.

The table layout is ``(app TEXT, id TEXT, data JSONB, PRIMARY KEY (app, id))``.
Callers keep using the same method names and signatures as ``DynamoClient`` so
the FastAPI route layer does not change.

Database selection is controlled by ``config.settings.store_backend`` (env
``CLIO_BACKEND``/``STORE_BACKEND``/``KV_BACKEND``; default ``dynamo``).
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
from contextlib import contextmanager
from decimal import Decimal
from typing import Any, Iterator

from botocore.exceptions import ClientError
from config import settings

try:  # psycopg is optional for local unit tests that fake the driver
    import psycopg  # type: ignore
except ImportError:  # pragma: no cover - exercised only when driver is absent
    psycopg = None  # type: ignore

logger = logging.getLogger(__name__)

_IDENTIFIER_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_FIELD_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z0-9_]+)*$")
_TABLE_SCHEMA_TEMPLATE = """
CREATE TABLE IF NOT EXISTS {table} (
    app TEXT NOT NULL,
    id TEXT NOT NULL,
    data JSONB NOT NULL DEFAULT '{{}}'::jsonb,
    PRIMARY KEY (app, id)
)
"""

_TOKEN_RE = re.compile(
    r"\s*(?:(?P<lparen>\()|(?P<rparen>\))|(?P<comma>,)|(?P<op><>|<=|>=|=|<|>)"
    r"|(?P<value>:[A-Za-z_][A-Za-z0-9_]*)"
    r"|(?P<name>\#?[A-Za-z_][A-Za-z0-9_.]*))"
)
_UPDATE_CLAUSE_RE = re.compile(r"\b(SET|REMOVE|ADD|DELETE)\b", re.IGNORECASE)
_ASSIGNMENT_RE = re.compile(
    r"^\s*(?P<field>\#?[A-Za-z_][A-Za-z0-9_.]*)\s*=\s*(?P<value>:[A-Za-z_][A-Za-z0-9_]*)\s*$"
)


class PgStoreError(RuntimeError):
    """Raised for malformed expressions or missing configuration."""


def _is_backend_postgres() -> bool:
    return (getattr(settings, "store_backend", "dynamo") or "dynamo").strip().lower() in {
        "postgres",
        "postgresql",
        "pg",
    }


def _to_json_text(value: Any) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def _json_dump(data: dict[str, Any]) -> str:
    return json.dumps(data, default=_json_default)


def _json_default(value: Any) -> Any:
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    return str(value)


def _row_values(row: Any) -> tuple[Any, Any, Any]:
    """Extract (app, id, data) from a tuple row or mapping row."""
    if isinstance(row, dict):
        return row.get("app"), row.get("id"), row.get("data")
    if hasattr(row, "keys"):
        try:
            return row["app"], row["id"], row["data"]
        except Exception:
            pass
    return row[0], row[1], row[2]


def _parse_data(raw: Any) -> dict[str, Any]:
    if raw is None:
        return {}
    if isinstance(raw, dict):
        return dict(raw)
    if isinstance(raw, (bytes, bytearray)):
        raw = raw.decode("utf-8")
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except ValueError:
            return {}
        return parsed if isinstance(parsed, dict) else {}
    return {}


def _row_to_item(row: Any) -> dict[str, Any]:
    app, id_, raw = _row_values(row)
    data = _parse_data(raw)
    data["app"] = app
    data["id"] = id_
    return data


# ─── Expression parsing ───


def _tokenize(expression: str) -> list[tuple[str, str]]:
    tokens: list[tuple[str, str]] = []
    pos = 0
    length = len(expression)
    while pos < length:
        if expression[pos].isspace():
            pos += 1
            continue
        match = _TOKEN_RE.match(expression, pos)
        if not match:
            raise PgStoreError(f"Invalid expression near: {expression[pos:pos + 20]!r}")
        pos = match.end()
        kind = match.lastgroup or ""
        value = match.group(kind)
        tokens.append((kind, value))
    return tokens


class _ExpressionParser:
    def __init__(self, tokens: list[tuple[str, str]]):
        self.tokens = tokens
        self.pos = 0

    def peek(self) -> tuple[str, str] | None:
        return self.tokens[self.pos] if self.pos < len(self.tokens) else None

    def take(self) -> tuple[str, str]:
        token = self.peek()
        if token is None:
            raise PgStoreError("Unexpected end of expression")
        self.pos += 1
        return token

    def _peek_keyword(self, keyword: str) -> bool:
        token = self.peek()
        return token is not None and token[0] == "name" and token[1].upper() == keyword

    def _take_keyword(self, keyword: str) -> None:
        if not self._peek_keyword(keyword):
            raise PgStoreError(f"Expected {keyword}")
        self.take()

    def parse(self):
        node = self.parse_or()
        if self.pos != len(self.tokens):
            raise PgStoreError("Unexpected trailing tokens in expression")
        return node

    def parse_or(self):
        nodes = [self.parse_and()]
        while self._peek_keyword("OR"):
            self.take()
            nodes.append(self.parse_and())
        return nodes[0] if len(nodes) == 1 else ("or", nodes)

    def parse_and(self):
        nodes = [self.parse_not()]
        while self._peek_keyword("AND"):
            self.take()
            nodes.append(self.parse_not())
        return nodes[0] if len(nodes) == 1 else ("and", nodes)

    def parse_not(self):
        if self._peek_keyword("NOT"):
            self.take()
            return ("not", self.parse_not())
        return self.parse_primary()

    def parse_primary(self):
        token = self.peek()
        if token is None:
            raise PgStoreError("Unexpected end of expression")
        if token[0] == "lparen":
            self.take()
            node = self.parse_or()
            if self.peek() is None or self.peek()[0] != "rparen":
                raise PgStoreError("Unclosed parenthesis")
            self.take()
            return node
        if (
            token[0] == "name"
            and token[1].upper() not in {"AND", "OR", "NOT", "BETWEEN", "IN"}
            and self._next_is_lparen()
        ):
            name = self.take()[1].lower()
            self.take()  # lparen
            args = []
            if self.peek() is not None and self.peek()[0] != "rparen":
                args.append(self.parse_operand())
                while self.peek() is not None and self.peek()[0] == "comma":
                    self.take()
                    args.append(self.parse_operand())
            if self.peek() is None or self.peek()[0] != "rparen":
                raise PgStoreError("Unclosed function call")
            self.take()
            return ("func", name, args)

        left = self.parse_operand()
        if self._peek_keyword("BETWEEN"):
            self.take()
            low = self.parse_operand()
            self._take_keyword("AND")
            high = self.parse_operand()
            return ("between", left, low, high)
        if self._peek_keyword("IN"):
            self.take()
            if self.peek() is None or self.peek()[0] != "lparen":
                raise PgStoreError("Expected '(' after IN")
            self.take()
            options = []
            if self.peek() is not None and self.peek()[0] != "rparen":
                options.append(self.parse_operand())
                while self.peek() is not None and self.peek()[0] == "comma":
                    self.take()
                    options.append(self.parse_operand())
            if self.peek() is None or self.peek()[0] != "rparen":
                raise PgStoreError("Unclosed IN list")
            self.take()
            return ("in", left, options)
        token = self.peek()
        if token is not None and token[0] == "op":
            op = self.take()[1]
            right = self.parse_operand()
            return ("cmp", op, left, right)
        raise PgStoreError("Expected comparison operator")

    def _next_is_lparen(self) -> bool:
        if self.pos + 1 >= len(self.tokens):
            return False
        return self.tokens[self.pos + 1][0] == "lparen"

    def parse_operand(self):
        token = self.take()
        if token[0] == "value":
            return ("val", token[1])
        if token[0] == "name":
            return ("field", token[1])
        raise PgStoreError(f"Expected field or value, got {token[1]!r}")


def parse_expression(expression: str):
    """Parse a Dynamo-style condition/filter expression into an AST."""
    tokens = _tokenize(expression or "")
    if not tokens:
        raise PgStoreError("Empty expression")
    return _ExpressionParser(tokens).parse()


def _resolve_field(field: str, names: dict[str, str] | None) -> str:
    if field.startswith("#"):
        resolved = (names or {}).get(field)
        if not resolved:
            raise PgStoreError(f"Unresolved expression attribute name {field}")
        field = resolved
    if not _FIELD_RE.match(field):
        raise PgStoreError(f"Invalid field name {field!r}")
    return field


def _field_sql(field: str) -> str:
    if field in ("app", "id"):
        return field
    if "." in field:
        path = ",".join(field.split("."))
        return f"data #>> '{{{path}}}'"
    return f"data->>'{field}'"


def _lookup_value(token: str, values: dict[str, Any]) -> Any:
    if token not in values:
        raise PgStoreError(f"Missing expression attribute value {token}")
    return values[token]


def _compile_sql_operand(node, values: dict[str, Any], names: dict[str, str] | None) -> tuple[str, list[Any]]:
    kind, value = node
    if kind == "val":
        return "%s::text", [_to_json_text(_lookup_value(value, values))]
    field = _resolve_field(value, names)
    return _field_sql(field), []


def compile_condition_sql(
    expression: str,
    values: dict[str, Any] | None,
    names: dict[str, str] | None = None,
) -> tuple[str, list[Any]]:
    """Compile a Dynamo condition/filter expression to SQL + parameters."""
    values = values or {}
    ast = parse_expression(expression)
    return _compile_node(ast, values, names or {})


def _group_sql(sql: str) -> str:
    stripped = sql.strip()
    if stripped.startswith("(") and stripped.endswith(")"):
        depth = 0
        for index, char in enumerate(stripped):
            if char == "(":
                depth += 1
            elif char == ")":
                depth -= 1
                if depth == 0 and index != len(stripped) - 1:
                    break
        else:
            return stripped
    return f"({stripped})"


def _compile_node(node, values: dict[str, Any], names: dict[str, str]) -> tuple[str, list[Any]]:
    kind = node[0]
    if kind in ("and", "or"):
        parts = [_compile_node(child, values, names) for child in node[1]]
        sql = f" {kind.upper()} ".join(_group_sql(part[0]) for part in parts)
        params: list[Any] = []
        for part in parts:
            params.extend(part[1])
        return sql, params
    if kind == "not":
        sql, params = _compile_node(node[1], values, names)
        return f"NOT {_group_sql(sql)}", params
    if kind == "cmp":
        _, op, left, right = node
        l_sql, l_params = _compile_sql_operand(left, values, names)
        r_sql, r_params = _compile_sql_operand(right, values, names)
        return f"({l_sql} {op} {r_sql})", l_params + r_params
    if kind == "between":
        _, field_node, low_node, high_node = node
        f_sql, f_params = _compile_sql_operand(field_node, values, names)
        l_sql, l_params = _compile_sql_operand(low_node, values, names)
        h_sql, h_params = _compile_sql_operand(high_node, values, names)
        return f"({f_sql} BETWEEN {l_sql} AND {h_sql})", f_params + l_params + h_params
    if kind == "in":
        _, field_node, options = node
        f_sql, f_params = _compile_sql_operand(field_node, values, names)
        option_sqls = []
        params = list(f_params)
        for option in options:
            o_sql, o_params = _compile_sql_operand(option, values, names)
            option_sqls.append(o_sql)
            params.extend(o_params)
        return f"({f_sql} IN ({', '.join(option_sqls)}))", params
    if kind == "func":
        _, name, args = node
        if name in ("attribute_exists", "attribute_not_exists"):
            if len(args) != 1 or args[0][0] != "field":
                raise PgStoreError(f"{name} expects one field argument")
            field = _resolve_field(args[0][1], names)
            if field in ("app", "id"):
                return ("TRUE" if name == "attribute_exists" else "FALSE"), []
            top = field.split(".")[0]
            exists_sql = "(data ? %s)"
            if name == "attribute_exists":
                return exists_sql, [top]
            return f"NOT {exists_sql}", [top]
        if name == "begins_with":
            if len(args) != 2 or args[0][0] != "field" or args[1][0] != "val":
                raise PgStoreError("begins_with expects (field, :value)")
            field = _resolve_field(args[0][1], names)
            prefix = _to_json_text(_lookup_value(args[1][1], values))
            return f"left({_field_sql(field)}, %s) = %s", [len(prefix), prefix]
        if name == "contains":
            if len(args) != 2 or args[0][0] != "field" or args[1][0] != "val":
                raise PgStoreError("contains expects (field, :value)")
            field = _resolve_field(args[0][1], names)
            needle = _to_json_text(_lookup_value(args[1][1], values))
            return f"(strpos(COALESCE({_field_sql(field)}, ''), %s) > 0)", [needle]
        raise PgStoreError(f"Unsupported expression function {name}")
    raise PgStoreError(f"Unsupported expression node {kind}")


def _get_field_value(item: dict[str, Any] | None, field: str) -> Any:
    if item is None:
        return None
    if field in ("app", "id"):
        return item.get(field)
    current: Any = item
    for part in field.split("."):
        if isinstance(current, dict) and part in current:
            current = current[part]
        else:
            return None
    return current


def _eval_node(node, item: dict[str, Any] | None, values: dict[str, Any], names: dict[str, str]) -> bool:
    kind = node[0]
    if kind == "and":
        return all(_eval_node(child, item, values, names) for child in node[1])
    if kind == "or":
        return any(_eval_node(child, item, values, names) for child in node[1])
    if kind == "not":
        return not _eval_node(node[1], item, values, names)
    if kind == "cmp":
        _, op, left, right = node
        left_value = _eval_operand(left, item, values, names)
        right_value = _eval_operand(right, item, values, names)
        if op == "=":
            return left_value == right_value
        if op == "<>":
            return left_value != right_value
        try:
            if op == "<":
                return left_value < right_value
            if op == ">":
                return left_value > right_value
            if op == "<=":
                return left_value <= right_value
            if op == ">=":
                return left_value >= right_value
        except TypeError:
            return False
    if kind == "between":
        value = _eval_operand(node[1], item, values, names)
        low = _eval_operand(node[2], item, values, names)
        high = _eval_operand(node[3], item, values, names)
        try:
            return low <= value <= high
        except TypeError:
            return False
    if kind == "in":
        value = _eval_operand(node[1], item, values, names)
        return any(value == _eval_operand(option, item, values, names) for option in node[2])
    if kind == "func":
        _, name, args = node
        if name == "attribute_exists":
            field = _resolve_field(args[0][1], names)
            return _get_field_value(item, field) is not None
        if name == "attribute_not_exists":
            field = _resolve_field(args[0][1], names)
            return _get_field_value(item, field) is None
        left = _eval_operand(args[0], item, values, names)
        right = _eval_operand(args[1], item, values, names)
        if name == "begins_with":
            return left is not None and right is not None and str(left).startswith(str(right))
        if name == "contains":
            return left is not None and right is not None and str(right) in str(left)
    raise PgStoreError(f"Unsupported expression node {kind}")


def _eval_operand(node, item: dict[str, Any] | None, values: dict[str, Any], names: dict[str, str]) -> Any:
    kind, value = node
    if kind == "val":
        return _lookup_value(value, values)
    return _get_field_value(item, _resolve_field(value, names))


def evaluate_condition(
    expression: str | None,
    item: dict[str, Any] | None,
    values: dict[str, Any] | None,
    names: dict[str, str] | None = None,
) -> bool:
    """Evaluate a Dynamo condition expression against an item (None = absent)."""
    if not expression or not expression.strip():
        return True
    ast = parse_expression(expression)
    return _eval_node(ast, item, values or {}, names or {})


def _resolve_update_field(token: str, names: dict[str, str]) -> str:
    field = token.strip()
    if field.startswith("#"):
        resolved = names.get(field)
        if not resolved:
            raise PgStoreError(f"Unresolved expression attribute name {field}")
        field = resolved
    if not _FIELD_RE.match(field):
        raise PgStoreError(f"Invalid field name {field!r}")
    return field


def parse_update_expression(
    update_expression: str,
    values: dict[str, Any],
    names: dict[str, str] | None = None,
) -> tuple[dict[str, Any], set[str], dict[str, Any]]:
    """Parse a Dynamo UpdateExpression into (sets, removes, adds)."""
    names = names or {}
    text = (update_expression or "").strip()
    if not text:
        raise PgStoreError("Empty update expression")

    clauses = list(_UPDATE_CLAUSE_RE.finditer(text))
    if not clauses or clauses[0].start() != 0:
        raise PgStoreError("UpdateExpression must start with SET, REMOVE or ADD")
    # Make sure clause keywords are not inside a value/identifier (regex word boundary
    # is enough for Dynamo expressions we use; ignore any match inside a :value).
    clause_markers: list[tuple[str, int, int]] = []
    for match in clauses:
        start, end = match.span(1)
        # skip if it is preceded by ':' (expression attribute value)
        if start > 0 and text[start - 1] == ":":
            continue
        clause_markers.append((match.group(1).upper(), start, end))

    sets: dict[str, Any] = {}
    removes: set[str] = set()
    adds: dict[str, Any] = {}
    for index, (kind, _start, body_start) in enumerate(clause_markers):
        body_end = clause_markers[index + 1][1] if index + 1 < len(clause_markers) else len(text)
        body = text[body_start:body_end].strip()
        if not body:
            continue
        if kind == "SET":
            for part in _split_top_level_commas(body):
                match = _ASSIGNMENT_RE.match(part)
                if not match:
                    raise PgStoreError(f"Invalid SET assignment {part!r}")
                field = _resolve_update_field(match.group("field"), names)
                value_token = match.group("value")
                sets[field] = _lookup_value(value_token, values)
        elif kind == "REMOVE":
            for part in _split_top_level_commas(body):
                field = _resolve_update_field(part.strip(), names)
                removes.add(field)
        elif kind == "ADD":
            for part in _split_top_level_commas(body):
                pieces = part.strip().split()
                if len(pieces) != 2 or not pieces[1].startswith(":"):
                    raise PgStoreError(f"Invalid ADD clause {part!r}")
                field = _resolve_update_field(pieces[0], names)
                adds[field] = _lookup_value(pieces[1], values)
        else:
            raise PgStoreError(f"Unsupported update clause {kind}")
    return sets, removes, adds


def _split_top_level_commas(text: str) -> list[str]:
    parts: list[str] = []
    depth = 0
    start = 0
    for index, char in enumerate(text):
        if char in "([":
            depth += 1
        elif char in ")]":
            depth = max(0, depth - 1)
        elif char == "," and depth == 0:
            parts.append(text[start:index])
            start = index + 1
    parts.append(text[start:])
    return parts


class PgStore:
    """PostgreSQL KV store with the same surface as :class:`DynamoClient`."""

    def __init__(
        self,
        database_url: str | None = None,
        table_name: str | None = None,
    ) -> None:
        self._database_url = database_url
        self._table_name = table_name or getattr(settings, "pg_table_name", "vimal")
        self._initialized_tables: set[str] = set()
        self._lock = threading.Lock()
        logger.info("PgStore configured (table=%s)", self._table_name)

    # ─── config / connection helpers ───

    def _resolve_url(self) -> str:
        url = (
            self._database_url
            or getattr(settings, "database_url", "")
            or getattr(settings, "postgres_url", "")
        )
        url = (url or "").strip()
        if not url:
            for key in (
                "CLIO_DATABASE_URL",
                "DATABASE_URL",
                "CLIO_POSTGRES_URL",
                "POSTGRES_URL",
            ):
                value = (os.getenv(key) or "").strip()
                if value:
                    url = value
                    break
        if not url:
            raise PgStoreError(
                "PostgreSQL URL is required: set CLIO_DATABASE_URL or DATABASE_URL"
            )
        return url

    @contextmanager
    def _connection(self) -> Iterator[Any]:
        if psycopg is None:
            raise PgStoreError("psycopg is required for the PostgreSQL backend")
        conn = psycopg.connect(self._resolve_url())
        try:
            yield conn
            commit = getattr(conn, "commit", None)
            if callable(commit):
                commit()
        except Exception:
            rollback = getattr(conn, "rollback", None)
            if callable(rollback):
                try:
                    rollback()
                except Exception:
                    pass
            raise
        finally:
            close = getattr(conn, "close", None)
            if callable(close):
                close()

    def _resolve_table(self, table_name: str | None) -> str:
        table = (table_name or self._table_name or "vimal").strip()
        if not _IDENTIFIER_RE.match(table):
            raise PgStoreError(f"Invalid table name {table!r}")
        return table

    def ensure_table(self, table_name: str | None = None) -> str:
        """Create the KV table if it does not exist; returns the resolved name."""
        table = self._resolve_table(table_name)
        with self._lock:
            if table in self._initialized_tables:
                return table
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(_TABLE_SCHEMA_TEMPLATE.format(table=table))
        with self._lock:
            self._initialized_tables.add(table)
        return table

    # Public alias useful for startup/cutover scripts.
    init_schema = ensure_table

    # ─── CRUD ───

    def get_item(self, table_name: str, key: dict[str, Any]) -> dict[str, Any] | None:
        """Fetch one item by app (and optional id)."""
        table = self.ensure_table(table_name)
        app = key.get("app")
        if app is None:
            raise ValueError("key must include 'app'")
        item_id = key.get("id")
        sql = f"SELECT app, id, data FROM {table} WHERE app = %s"
        params: list[Any] = [app]
        if item_id is not None:
            sql += " AND id = %s"
            params.append(item_id)
        sql += " ORDER BY id ASC LIMIT 1"
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(sql, params)
            row = cursor.fetchone()
        if not row:
            return None
        return _row_to_item(row)

    def put_item(self, table_name: str, item: dict[str, Any]) -> dict[str, Any]:
        """Upsert an item preserving app and id as the primary key."""
        table = self.ensure_table(table_name)
        app = item.get("app")
        item_id = item.get("id")
        if app is None or item_id is None:
            raise ValueError("item must include 'app' and 'id'")
        data = {key: value for key, value in item.items() if key not in ("app", "id")}
        sql = (
            f"INSERT INTO {table} (app, id, data) VALUES (%s, %s, %s::jsonb) "
            "ON CONFLICT (app, id) DO UPDATE SET data = EXCLUDED.data "
            "RETURNING app, id, data"
        )
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(sql, [app, item_id, _json_dump(data)])
            row = cursor.fetchone()
        saved = _row_to_item(row) if row else {**data, "app": app, "id": item_id}
        return saved

    def update_item(
        self,
        table_name: str,
        key: dict[str, Any],
        update_expression: str,
        expression_attr_values: dict[str, Any],
        expression_attr_names: dict[str, str] | None = None,
        return_values: str = "ALL_NEW",
        condition_expression: str | None = None,
    ) -> dict[str, Any] | None:
        """Apply a Dynamo-style UpdateExpression to the JSONB data document."""
        table = self.ensure_table(table_name)
        app = key.get("app")
        item_id = key.get("id")
        if app is None or item_id is None:
            raise ValueError("key must include 'app' and 'id'")

        values = expression_attr_values or {}
        names = expression_attr_names or {}
        sets, removes, adds = parse_update_expression(
            update_expression, values, names
        )

        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                f"SELECT app, id, data FROM {table} WHERE app = %s AND id = %s",
                [app, item_id],
            )
            row = cursor.fetchone()
            existing = _row_to_item(row) if row else None

            if condition_expression and not evaluate_condition(
                condition_expression, existing, values, names
            ):
                raise ClientError(
                    {
                        "Error": {
                            "Code": "ConditionalCheckFailedException",
                            "Message": "The conditional request failed",
                        }
                    },
                    "UpdateItem",
                )

            base_data = (
                {
                    key_name: value
                    for key_name, value in existing.items()
                    if key_name not in ("app", "id")
                }
                if existing
                else {}
            )
            for field, value in sets.items():
                base_data[field] = value
            for field, value in adds.items():
                if isinstance(value, (int, float)) and not isinstance(value, bool):
                    current = base_data.get(field, 0)
                    if isinstance(current, (int, float)):
                        base_data[field] = current + value
                    else:
                        base_data[field] = value
                else:
                    base_data[field] = value
            for field in removes:
                top = field.split(".")[0]
                base_data.pop(top, None)

            new_item = {**base_data, "app": app, "id": item_id}
            cursor.execute(
                f"INSERT INTO {table} (app, id, data) VALUES (%s, %s, %s::jsonb) "
                "ON CONFLICT (app, id) DO UPDATE SET data = EXCLUDED.data "
                "RETURNING app, id, data",
                [app, item_id, _json_dump(base_data)],
            )
            returned = cursor.fetchone()

        if str(return_values or "").upper() == "NONE":
            return None
        if returned:
            try:
                return _row_to_item(returned)
            except Exception:
                pass
        return new_item

    def delete_item(self, table_name: str, key: dict[str, Any]) -> bool:
        """Delete an item (or every item for the app when id is omitted)."""
        table = self.ensure_table(table_name)
        app = key.get("app")
        if app is None:
            raise ValueError("key must include 'app'")
        item_id = key.get("id")
        sql = f"DELETE FROM {table} WHERE app = %s"
        params: list[Any] = [app]
        if item_id is not None:
            sql += " AND id = %s"
            params.append(item_id)
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(sql, params)
        return True

    def query(
        self,
        table_name: str,
        key_condition_expression: str,
        expression_attr_values: dict[str, Any],
        expression_attr_names: dict[str, str] | None = None,
        filter_expression: str | None = None,
        index_name: str | None = None,
        limit: int | None = None,
    ) -> list[dict[str, Any]]:
        """Query items matching a Dynamo key condition, optionally filtered."""
        table = self.ensure_table(table_name)
        values = expression_attr_values or {}
        names = expression_attr_names or {}
        key_sql, key_params = compile_condition_sql(
            key_condition_expression, values, names
        )
        where = _group_sql(key_sql)
        params = list(key_params)
        if filter_expression:
            filter_sql, filter_params = compile_condition_sql(
                filter_expression, values, names
            )
            where += f" AND {_group_sql(filter_sql)}"
            params.extend(filter_params)
        sql = f"SELECT app, id, data FROM {table} WHERE {where} ORDER BY id ASC"
        if limit is not None:
            sql += " LIMIT %s"
            params.append(limit)
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(sql, params)
            rows = cursor.fetchall() or []
        return [_row_to_item(row) for row in rows]

    def scan(
        self,
        table_name: str,
        filter_expression: str | None = None,
        expression_attr_values: dict[str, Any] | None = None,
        expression_attr_names: dict[str, str] | None = None,
        limit: int | None = None,
    ) -> list[dict[str, Any]]:
        """Scan items, optionally applying a Dynamo filter expression."""
        table = self.ensure_table(table_name)
        values = expression_attr_values or {}
        names = expression_attr_names or {}
        sql = f"SELECT app, id, data FROM {table}"
        params: list[Any] = []
        if filter_expression:
            filter_sql, filter_params = compile_condition_sql(
                filter_expression, values, names
            )
            sql += f" WHERE ({filter_sql})"
            params.extend(filter_params)
        sql += " ORDER BY app ASC, id ASC"
        if limit is not None:
            sql += " LIMIT %s"
            params.append(limit)
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(sql, params)
            rows = cursor.fetchall() or []
        return [_row_to_item(row) for row in rows]
