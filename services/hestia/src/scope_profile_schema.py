"""Versioned schema validation for Oracle scope profile payloads (COM-949).

One source of truth for required fields, allowed values and cross-field
constraints so the Hestia routes, the admin UI and the tests agree. Every
violation carries the offending field, a stable machine code and a message
the admin UI can render inline next to that field.

The oracle-scope-profiles schema names the per-profile allocations map
``allocations_map``: a schema field named ``allocations`` would collide with
PUT /api/v1/oracle/scope/profiles/allocations, whose request body is the bare
map. No field named ``allocations`` is exposed here. Existing profile items
without ``allocations_map`` resolve to the backward-compatible default.
"""

import re

SCOPE_PROFILE_SCHEMA_VERSION = 1

NAME_PATTERN = r"^[a-z0-9][a-z0-9_-]{0,47}$"
NAME_MAX_LENGTH = 48
# "allocations" collides with PUT /api/v1/oracle/scope/profiles/allocations.
RESERVED_NAMES = ("allocations",)
LABEL_MAX_LENGTH = 120
SCOPE_TEXT_MAX_LENGTH = 4000
LIST_MAX_ITEMS = 50
LIST_ITEM_MAX_LENGTH = 200
BUSINESS_INTENT_FIELDS = ("what", "audience", "goals", "metrics")
LEGACY_BUSINESS_INTENT_FIELDS = ("product", "outcomes")
_BUSINESS_INTENT_TEXT_ALIASES = {"what": ("product",)}
_BUSINESS_INTENT_LIST_ALIASES = {"metrics": ("outcomes",)}
BUSINESS_INTENT_TEXT_MAX_LENGTH = 500
BUSINESS_INTENT_LIST_MAX_ITEMS = 20
BUSINESS_INTENT_ITEM_MAX_LENGTH = 200
DEFAULT_BUSINESS_INTENT = {"what": "", "audience": "", "goals": [], "metrics": []}
DEFAULT_ALLOCATION_NAMES = ("admin", "vimalmenon", "completeautomate")
ALLOCATION_MIN = 10
ALLOCATION_MAX = 100
ALLOCATION_TOTAL = 100
ALLOCATION_MAX_SWING = 10
DEFAULT_ALLOCATIONS_MAP = {"admin": 20, "vimalmenon": 30, "completeautomate": 50}

_NAME_RE = re.compile(NAME_PATTERN)

_ALLOWED_FIELDS = {
    "create": {
        "name",
        "label",
        "scope_text",
        "in_scope",
        "out_of_scope",
        "business_intent",
    },
    "clone": {"name", "label"},
    "update": {
        "label",
        "scope_text",
        "in_scope",
        "out_of_scope",
        "business_intent",
        "expected_version",
    },
}
_UPDATABLE_FIELDS = (
    "label",
    "scope_text",
    "in_scope",
    "out_of_scope",
    "business_intent",
    "expected_version",
)

SCOPE_PROFILE_SCHEMA = {
    "version": SCOPE_PROFILE_SCHEMA_VERSION,
    "fields": {
        "name": {
            "required": True,
            "pattern": NAME_PATTERN,
            "max_length": NAME_MAX_LENGTH,
            "reserved": list(RESERVED_NAMES),
        },
        "label": {"required": False, "max_length": LABEL_MAX_LENGTH},
        "scope_text": {"required": False, "max_length": SCOPE_TEXT_MAX_LENGTH},
        "in_scope": {
            "required": False,
            "max_items": LIST_MAX_ITEMS,
            "item_max_length": LIST_ITEM_MAX_LENGTH,
        },
        "out_of_scope": {
            "required": False,
            "max_items": LIST_MAX_ITEMS,
            "item_max_length": LIST_ITEM_MAX_LENGTH,
        },
        "business_intent": {
            "required": False,
            "type": "object",
            "fields": {
                "what": {"max_length": BUSINESS_INTENT_TEXT_MAX_LENGTH},
                "audience": {"max_length": BUSINESS_INTENT_TEXT_MAX_LENGTH},
                "goals": {
                    "max_items": BUSINESS_INTENT_LIST_MAX_ITEMS,
                    "item_max_length": BUSINESS_INTENT_ITEM_MAX_LENGTH,
                },
                "metrics": {
                    "max_items": BUSINESS_INTENT_LIST_MAX_ITEMS,
                    "item_max_length": BUSINESS_INTENT_ITEM_MAX_LENGTH,
                },
            },
        },
        "allocations_map": {
            "required": False,
            "type": "map",
            "keys": list(DEFAULT_ALLOCATION_NAMES),
            "value_type": "integer",
            "min": ALLOCATION_MIN,
            "max": ALLOCATION_MAX,
            "total": ALLOCATION_TOTAL,
            "default": dict(DEFAULT_ALLOCATIONS_MAP),
        },
    },
    "cross_field": [
        "in_scope and out_of_scope must not share the same entry",
        "update requires at least one mutable field or expected_version",
        "business_intent lists are deduplicated case-insensitively",
        "allocations_map values must sum to 100",
    ],
}


def _error(field: str, code: str, message: str) -> dict:
    return {"field": field, "code": code, "message": message}


class ProfileValidationError(ValueError):
    """A payload failed schema validation; ``errors`` is field-level."""

    def __init__(self, errors: list[dict], message: str | None = None):
        self.errors = list(errors)
        self.field = self.errors[0]["field"] if self.errors else None
        super().__init__(message or "; ".join(e["message"] for e in self.errors))

    def to_detail(self) -> dict:
        return {
            "message": str(self),
            "field": self.field,
            "schema_version": SCOPE_PROFILE_SCHEMA_VERSION,
            "errors": self.errors,
        }


def _validate_name(name) -> tuple[str | None, list[dict]]:
    if name is None or not isinstance(name, str):
        if name is not None:
            return None, [
                _error("name", "invalid_type", "profile name must be a string")
            ]
        return None, [_error("name", "required", "profile name is required")]

    normalized = name.strip()
    if not normalized:
        return None, [_error("name", "required", "profile name is required")]
    if len(normalized) > NAME_MAX_LENGTH:
        return None, [
            _error(
                "name",
                "too_long",
                f"profile name must be at most {NAME_MAX_LENGTH} characters",
            )
        ]
    if not _NAME_RE.match(normalized):
        return None, [
            _error(
                "name",
                "invalid_value",
                "profile name must start with a lowercase letter or digit and "
                "contain only lowercase letters, digits, hyphens or underscores",
            )
        ]
    if normalized in RESERVED_NAMES:
        return None, [
            _error("name", "invalid_value", f"profile name '{normalized}' is reserved")
        ]
    return normalized, []


def _validate_label(label, errors: list[dict]) -> str | None:
    if not isinstance(label, str):
        errors.append(_error("label", "invalid_type", "label must be a string"))
        return None
    normalized = label.strip()
    if len(normalized) > LABEL_MAX_LENGTH:
        errors.append(
            _error(
                "label",
                "too_long",
                f"label must be at most {LABEL_MAX_LENGTH} characters",
            )
        )
        return None
    if "\n" in normalized or "\r" in normalized:
        errors.append(_error("label", "invalid_value", "label must be a single line"))
        return None
    return normalized


def _validate_scope_text(scope_text, errors: list[dict]) -> str | None:
    if not isinstance(scope_text, str):
        errors.append(
            _error("scope_text", "invalid_type", "scope_text must be a string")
        )
        return None
    normalized = scope_text.strip()
    if not normalized:
        errors.append(
            _error(
                "scope_text",
                "invalid_value",
                "scope_text must not be empty when provided",
            )
        )
        return None
    if len(normalized) > SCOPE_TEXT_MAX_LENGTH:
        errors.append(
            _error(
                "scope_text",
                "too_long",
                f"scope_text must be at most {SCOPE_TEXT_MAX_LENGTH} characters",
            )
        )
        return None
    return normalized


def _validate_list(
    field: str,
    value,
    errors: list[dict],
    *,
    max_items: int = LIST_MAX_ITEMS,
    item_max_length: int = LIST_ITEM_MAX_LENGTH,
    reject_duplicates: bool = True,
) -> list[str] | None:
    if not isinstance(value, list):
        errors.append(
            _error(field, "invalid_type", f"{field} must be a list of strings")
        )
        return None
    if len(value) > max_items:
        errors.append(
            _error(
                field,
                "too_many",
                f"{field} must have at most {max_items} entries",
            )
        )
    items: list[str] = []
    seen: set[str] = set()
    for index, raw in enumerate(value, start=1):
        if not isinstance(raw, str):
            errors.append(
                _error(field, "invalid_type", f"{field} item {index} must be a string")
            )
            continue
        item = raw.strip()
        if not item:
            errors.append(
                _error(
                    field, "invalid_value", f"{field} item {index} must not be empty"
                )
            )
            continue
        if len(item) > item_max_length:
            errors.append(
                _error(
                    field,
                    "too_long",
                    f"{field} item {index} must be at most "
                    f"{item_max_length} characters",
                )
            )
            continue
        folded = item.casefold()
        if folded in seen:
            if reject_duplicates:
                errors.append(
                    _error(
                        field, "duplicate", f"{field} contains duplicate entry '{item}'"
                    )
                )
            continue
        seen.add(folded)
        items.append(item)
    return items


def _validate_business_intent(value, errors: list[dict]) -> dict | None:
    if value is None:
        return None
    if not isinstance(value, dict):
        errors.append(
            _error(
                "business_intent", "invalid_type", "business_intent must be an object"
            )
        )
        return None

    start = len(errors)
    normalized: dict = {}
    accepted = set(BUSINESS_INTENT_FIELDS) | set(LEGACY_BUSINESS_INTENT_FIELDS)
    for key in value:
        if key not in accepted:
            errors.append(
                _error(
                    f"business_intent.{key}", "unknown_field", f"unknown field '{key}'"
                )
            )

    for key in ("what", "audience"):
        aliases = _BUSINESS_INTENT_TEXT_ALIASES.get(key, ())
        provided_key = next((name for name in (key, *aliases) if name in value), key)
        raw = value.get(provided_key)
        if raw is None:
            raw = ""
        field = f"business_intent.{provided_key}"
        if not isinstance(raw, str):
            errors.append(
                _error(field, "invalid_type", f"{provided_key} must be a string")
            )
            continue
        text = raw.strip()
        if len(text) > BUSINESS_INTENT_TEXT_MAX_LENGTH:
            errors.append(
                _error(
                    field,
                    "too_long",
                    f"{provided_key} must be at most {BUSINESS_INTENT_TEXT_MAX_LENGTH} characters",
                )
            )
        normalized[key] = text

    for key in ("goals", "metrics"):
        aliases = _BUSINESS_INTENT_LIST_ALIASES.get(key, ())
        provided_key = next((name for name in (key, *aliases) if name in value), key)
        raw = value.get(provided_key)
        normalized[key] = _validate_list(
            f"business_intent.{provided_key}",
            [] if raw is None else raw,
            errors,
            max_items=BUSINESS_INTENT_LIST_MAX_ITEMS,
            item_max_length=BUSINESS_INTENT_ITEM_MAX_LENGTH,
            reject_duplicates=False,
        )
    return normalized if len(errors) == start else None


def cross_field_list_errors(
    in_scope: list[str] | None, out_of_scope: list[str] | None
) -> list[dict]:
    """Return errors for entries that appear in both scope lists."""
    if not isinstance(in_scope, list) or not isinstance(out_of_scope, list):
        return []
    in_folded = {
        entry.strip().casefold() for entry in in_scope if isinstance(entry, str)
    }
    errors: list[dict] = []
    reported: set[str] = set()
    for entry in out_of_scope:
        if not isinstance(entry, str):
            continue
        stripped = entry.strip()
        folded = stripped.casefold()
        if folded in in_folded and folded not in reported:
            reported.add(folded)
            errors.append(
                _error(
                    "out_of_scope",
                    "cross_field",
                    f"out_of_scope entry '{stripped}' also appears in in_scope",
                )
            )
    return errors


def validate_profile_payload(payload: dict, *, mode: str = "create") -> dict:
    """Validate a scope profile payload and return its normalized form.

    Raises ``ProfileValidationError`` with every field-level error found.
    """
    if mode not in _ALLOWED_FIELDS:
        raise ValueError(f"unknown validation mode: {mode}")
    if not isinstance(payload, dict):
        raise ProfileValidationError(
            [_error("payload", "invalid_type", "profile payload must be an object")]
        )

    allowed = _ALLOWED_FIELDS[mode]
    errors: list[dict] = []
    normalized: dict = {}

    for key in payload:
        if key not in allowed:
            errors.append(_error(str(key), "unknown_field", f"unknown field '{key}'"))

    if "name" in allowed:
        name, name_errors = _validate_name(payload.get("name"))
        errors.extend(name_errors)
        if name is not None:
            normalized["name"] = name

    if "label" in payload and payload.get("label") is not None:
        label = _validate_label(payload["label"], errors)
        if label is not None:
            normalized["label"] = label

    if "scope_text" in payload and payload.get("scope_text") is not None:
        scope_text = _validate_scope_text(payload["scope_text"], errors)
        if scope_text is not None:
            normalized["scope_text"] = scope_text

    for field in ("in_scope", "out_of_scope"):
        if field in payload and payload.get(field) is not None:
            items = _validate_list(field, payload[field], errors)
            if items is not None:
                normalized[field] = items

    if "business_intent" in allowed and payload.get("business_intent") is not None:
        business_intent = _validate_business_intent(payload["business_intent"], errors)
        if business_intent is not None:
            normalized["business_intent"] = business_intent

    if "expected_version" in payload and payload.get("expected_version") is not None:
        version = payload["expected_version"]
        if isinstance(version, bool) or not isinstance(version, int) or version < 0:
            errors.append(
                _error(
                    "expected_version",
                    "invalid_value",
                    "expected_version must be a non-negative integer",
                )
            )
        else:
            normalized["expected_version"] = version

    if mode == "update" and all(payload.get(key) is None for key in _UPDATABLE_FIELDS):
        errors.append(
            _error(
                "payload",
                "cross_field",
                "at least one of label, scope_text, in_scope, out_of_scope, business_intent or "
                "expected_version is required",
            )
        )

    if "in_scope" in normalized and "out_of_scope" in normalized:
        errors.extend(
            cross_field_list_errors(normalized["in_scope"], normalized["out_of_scope"])
        )

    if errors:
        raise ProfileValidationError(errors)
    return normalized


def stored_allocation_violations(
    proposed: dict[str, int],
    current: dict | None,
    names: tuple[str, ...] = DEFAULT_ALLOCATION_NAMES,
) -> list[dict]:
    """Return field-level violations for a proposed map against stored allocations.

    Does not mutate either map and returns [] when current is None.
    Checks that stored keys are present, their values are integers, and no
    allocation changes by more than 10 points.
    """
    if current is None:
        return []

    errors: list[dict] = []
    for name in names:
        if name not in current:
            errors.append(
                _error(
                    name,
                    "required",
                    f"stored allocation for '{name}' is required",
                )
            )
            continue
        stored = current[name]
        if isinstance(stored, bool) or not isinstance(stored, int):
            errors.append(
                _error(
                    name,
                    "invalid_type",
                    f"stored allocation for '{name}' must be an integer",
                )
            )
            continue
        diff = abs(proposed[name] - stored)
        if diff > ALLOCATION_MAX_SWING:
            errors.append(
                _error(
                    name,
                    "cross_field",
                    f"allocation for '{name}' may not change by more "
                    f"than {ALLOCATION_MAX_SWING} points (change is {diff})",
                )
            )
    return errors


def validate_allocations(
    allocations,
    current: dict | None = None,
    names: tuple[str, ...] = DEFAULT_ALLOCATION_NAMES,
) -> dict:
    """Validate a full allocations map; raise ProfileValidationError on failure."""
    if not isinstance(allocations, dict):
        raise ProfileValidationError(
            [_error("allocations", "invalid_type", "allocations must be a map")]
        )

    expected = set(names)
    extra = [key for key in allocations if key not in expected]
    missing = [key for key in names if key not in allocations]
    if extra or missing:
        errors = [
            _error(str(key), "unknown_field", f"unknown allocation '{key}'")
            for key in sorted(extra, key=str)
        ]
        errors.extend(
            _error(key, "required", f"allocation for '{key}' is required")
            for key in missing
        )
        raise ProfileValidationError(
            errors,
            message=f"allocations must have exactly keys {', '.join(names)}",
        )

    errors: list[dict] = []
    normalized: dict[str, int] = {}
    for name in names:
        value = allocations[name]
        if isinstance(value, bool) or not isinstance(value, int):
            errors.append(
                _error(
                    name,
                    "invalid_type",
                    f"allocation for '{name}' must be an integer",
                )
            )
        elif value < ALLOCATION_MIN:
            errors.append(
                _error(
                    name,
                    "invalid_value",
                    f"allocation for '{name}' must be at least {ALLOCATION_MIN}",
                )
            )
        elif value > ALLOCATION_MAX:
            errors.append(
                _error(
                    name,
                    "invalid_value",
                    f"allocation for '{name}' must be at most {ALLOCATION_MAX}",
                )
            )
        else:
            normalized[name] = value

    if len(normalized) == len(names):
        total = sum(normalized.values())
        if total != ALLOCATION_TOTAL:
            errors.append(
                _error(
                    "allocations",
                    "cross_field",
                    f"allocations must sum to exactly {ALLOCATION_TOTAL} "
                    f"(got {total})",
                )
            )
        errors.extend(stored_allocation_violations(normalized, current, names))

    if errors:
        raise ProfileValidationError(errors)
    return normalized


def default_allocations_map() -> dict[str, int]:
    """Return a fresh copy of the backward-compatible default allocations map."""
    return dict(DEFAULT_ALLOCATIONS_MAP)


def resolve_allocations_map(item: dict | None) -> dict[str, int]:
    """Read an item's allocations map, defaulting for backward compatibility.

    Existing ``profiles`` items that predate ``allocations_map`` (or omit it)
    read as the default map instead of raising; a present map is validated.
    """
    allocations_map = item.get("allocations_map") if isinstance(item, dict) else None
    if allocations_map is None:
        return default_allocations_map()
    return validate_allocations(allocations_map)
