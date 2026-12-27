"""DynamoDB persistence for Mnemosyne issue documents and their read models."""

import base64
import json
import re
from datetime import datetime, timedelta, timezone
from time import sleep
from uuid import uuid4

import boto3
from boto3.dynamodb.types import TypeDeserializer, TypeSerializer
from config import settings
from models import COMPACT_ISSUE_FIELDS, compact_issue, extract_acceptance_criteria

ISSUE_APP = "mnemosyne-issue"
STATE_APP = "mnemosyne-state"
LABEL_APP = "mnemosyne-label"
CHILD_APP = "mnemosyne-child"
COMMENT_APP = "mnemosyne-comment"
HISTORY_APP = "mnemosyne-history"
COUNTER_APP = "mnemosyne-counter"
SEQ_APP = "mnemosyne-seq"
ISSUE_SEQ_ID = "issue"

UNSET = object()
_SERIALIZER = TypeSerializer()
_DESERIALIZER = TypeDeserializer()
_IDENTIFIER = re.compile(r"COM-([0-9]+)")
_KEY_NAMES = {"#app": "app", "#id": "id"}
_EXISTS = "attribute_exists(#app) AND attribute_exists(#id)"
_ABSENT = "attribute_not_exists(#app) AND attribute_not_exists(#id)"
_CARD_FIELDS = (
    "identifier",
    "title",
    "state",
    "priority",
    "parent",
    "labels",
    "created_at",
    "updated_at",
)


def get_client():
    options = {"region_name": settings.aws_region}
    for name in ("aws_access_key_id", "aws_secret_access_key"):
        if value := getattr(settings, name):
            options[name] = value
    if settings.dynamo_endpoint_url:
        options["endpoint_url"] = settings.dynamo_endpoint_url
    return boto3.client("dynamodb", **options)


def reset_client() -> None:
    """No-op: clients are not cached."""


def ensure_table(client=None, table_name: str | None = None) -> None:
    client = client if client is not None else get_client()
    table_name = table_name or settings.dynamo_table_name
    try:
        table = client.describe_table(TableName=table_name)["Table"]
        if table["TableStatus"] == "ACTIVE":
            return
    except client.exceptions.ResourceNotFoundException:
        try:
            client.create_table(
                TableName=table_name,
                BillingMode="PAY_PER_REQUEST",
                KeySchema=[
                    {"AttributeName": "app", "KeyType": "HASH"},
                    {"AttributeName": "id", "KeyType": "RANGE"},
                ],
                AttributeDefinitions=[
                    {"AttributeName": name, "AttributeType": "S"}
                    for name in ("app", "id")
                ],
            )
        except client.exceptions.ResourceInUseException:
            pass  # Another bootstrap created the table.
    client.get_waiter("table_exists").wait(TableName=table_name)


def pad_identifier(identifier: str) -> str:
    match = _IDENTIFIER.fullmatch(identifier)
    return f"COM-{match[1].lstrip('0').zfill(6)}" if match else identifier


def _unpad(identifier: str) -> str:
    match = _IDENTIFIER.fullmatch(identifier)
    return f"COM-{match[1].lstrip('0') or '0'}" if match else identifier


def issue_key(identifier: str) -> str:
    return pad_identifier(identifier)


def state_card_key(state: str, identifier: str) -> str:
    return f"{state}#{pad_identifier(identifier)}"


def label_item_key(label: str, identifier: str) -> str:
    return f"{label}#{pad_identifier(identifier)}"


def child_link_key(parent: str, child: str) -> str:
    return f"{pad_identifier(parent)}#{pad_identifier(child)}"


def history_key(identifier: str, seq: int) -> str:
    return f"{pad_identifier(identifier)}#{seq:06d}"


def comment_key(identifier: str, created_at: str, ulid: str) -> str:
    return f"{pad_identifier(identifier)}#{created_at}#{ulid}"


def _serialize(values: dict) -> dict:
    return {name: _SERIALIZER.serialize(value) for name, value in values.items()}


def _attrs(item: dict) -> dict:
    attrs = {
        name: _DESERIALIZER.deserialize(value)
        for name, value in item.items()
        if name not in ("app", "id")
    }
    if attrs.get("priority") is not None:
        attrs["priority"] = int(attrs["priority"])
    return attrs


def _with_lifecycle_fields(issue: dict) -> dict:
    issue["acceptance_criteria"] = issue.get(
        "acceptance_criteria"
    ) or extract_acceptance_criteria(issue.get("description"))
    issue["picked_at"] = issue.get("picked_at") or issue.get("started_at")
    issue["finished_at"] = issue.get("finished_at") or issue.get("completed_at")
    # Parse ux_reviews from a JSON string when present.
    ux_reviews_raw = issue.get("ux_reviews")
    if isinstance(ux_reviews_raw, str):
        try:
            issue["ux_reviews"] = json.loads(ux_reviews_raw)
        except (ValueError, TypeError):
            issue["ux_reviews"] = []
    elif not isinstance(ux_reviews_raw, list):
        issue["ux_reviews"] = []
    return issue


def _issue_attrs(item: dict) -> dict:
    attrs = _attrs(item)
    attrs["identifier"] = _unpad(attrs["identifier"])
    return _with_lifecycle_fields(attrs)


def _key(app: str, record_id: str) -> dict:
    return {"app": {"S": app}, "id": {"S": record_id}}


def encode_cursor(key: dict | None) -> str | None:
    if key is None:
        return None
    return base64.urlsafe_b64encode(
        json.dumps(key, separators=(",", ":")).encode()
    ).decode()


def decode_cursor(cursor: str | None) -> dict | None:
    if cursor is None:
        return None
    try:
        if not re.fullmatch(r"[A-Za-z0-9_-]+={0,2}", cursor):
            raise ValueError
        key = json.loads(base64.b64decode(cursor, altchars=b"-_", validate=True))
        if not isinstance(key, dict) or not key:
            raise ValueError
        return key
    except (ValueError, TypeError) as exc:
        raise ValueError("invalid cursor") from exc


def _condition(expression: str) -> dict:
    return {"ConditionExpression": expression, "ExpressionAttributeNames": _KEY_NAMES}


def _action(operation: str, **kwargs) -> dict:
    return {operation: {"TableName": settings.dynamo_table_name, **kwargs}}


def _put(app: str, record_id: str, attrs: dict, **kwargs) -> dict:
    return _action("Put", Item={**_serialize(attrs), **_key(app, record_id)}, **kwargs)


def _add(app: str, record_id: str, delta: int) -> dict:
    return {
        "TableName": settings.dynamo_table_name,
        "Key": _key(app, record_id),
        "UpdateExpression": "ADD #value :delta",
        "ExpressionAttributeNames": {"#value": "value"},
        "ExpressionAttributeValues": _serialize({":delta": delta}),
    }


def _transact(client, actions: list[dict]) -> None:
    if len(actions) > 100:
        raise ValueError("DynamoDB transactions support at most 100 actions")
    keys = set()
    for action in actions:
        payload = next(iter(action.values()))
        key = payload["Item"] if "Item" in payload else payload["Key"]
        pair = (key["app"]["S"], key["id"]["S"])
        if pair in keys:
            raise ValueError(f"duplicate DynamoDB transaction action for {pair}")
        keys.add(pair)
    client.transact_write_items(TransactItems=actions)


def _increment(client, app: str, record_id: str) -> int:
    update = _add(app, record_id, 1)
    update["UpdateExpression"] = "ADD #value :one"
    update["ExpressionAttributeValues"] = _serialize({":one": 1})
    result = client.update_item(**update, ReturnValues="UPDATED_NEW")
    return int(result["Attributes"]["value"]["N"])


def next_identifier(client=None) -> str:
    client = client if client is not None else get_client()
    return f"COM-{_increment(client, SEQ_APP, ISSUE_SEQ_ID)}"


def _history_counter(identifier: str) -> str:
    return f"history#{pad_identifier(identifier)}"


def _history_item(identifier: str, entry: dict) -> dict:
    attrs = {key: value for key, value in entry.items() if key != "seq"}
    return _put(
        HISTORY_APP, history_key(identifier, entry["seq"]), attrs, **_condition(_ABSENT)
    )


def _issue_put_transaction(
    client,
    *,
    issue: dict,
    old_issue: dict | None = None,
    expected_state: str | None = None,
    added_labels: list[str] | None = None,
    removed_labels: list[str] | None = None,
    counter_deltas: dict[str, int] | None = None,
    history_entries: list[dict] | None = None,
    extra_items: list[dict] | None = None,
) -> None:
    identifier, state = issue["identifier"], issue["state"]
    condition = _ABSENT if old_issue is None else _EXISTS
    names, values = dict(_KEY_NAMES), {}
    if expected_state is not None:
        condition += " AND #state = :expected_state"
        names["#state"] = "state"
        values[":expected_state"] = expected_state
    if old_issue is not None:
        condition += " AND " + _version_condition(old_issue, names, values)
    actions = [
        _put(
            ISSUE_APP,
            issue_key(identifier),
            issue,
            ConditionExpression=condition,
            ExpressionAttributeNames=names,
            **({"ExpressionAttributeValues": _serialize(values)} if values else {}),
        ),
        _put(
            STATE_APP,
            state_card_key(state, identifier),
            {field: issue.get(field) for field in _CARD_FIELDS},
        ),
    ]
    if old_issue is not None and old_issue["state"] != state:
        actions.append(
            _action(
                "Delete",
                Key=_key(STATE_APP, state_card_key(old_issue["state"], identifier)),
            )
        )
    for label in added_labels or ():
        actions.append(
            _put(
                LABEL_APP, label_item_key(label, identifier), {"identifier": identifier}
            )
        )
    for label in removed_labels or ():
        actions.append(
            _action("Delete", Key=_key(LABEL_APP, label_item_key(label, identifier)))
        )

    parent = issue.get("parent")
    old_parent = old_issue.get("parent") if old_issue is not None else None
    if parent and (
        not old_parent or pad_identifier(old_parent) != pad_identifier(parent)
    ):
        actions.append(
            _put(
                CHILD_APP,
                child_link_key(parent, identifier),
                {"identifier": identifier},
            )
        )
    if old_parent and (
        not parent or pad_identifier(old_parent) != pad_identifier(parent)
    ):
        actions.append(
            _action(
                "Delete", Key=_key(CHILD_APP, child_link_key(old_parent, identifier))
            )
        )

    for counter, delta in (counter_deltas or {}).items():
        actions.append({"Update": _add(COUNTER_APP, counter, delta)})
    actions.extend(_history_item(identifier, entry) for entry in history_entries or ())
    actions.extend(extra_items or ())
    _transact(client, actions)


def _version_condition(issue: dict, names: dict, values: dict) -> str:
    names["#updated_at"] = "updated_at"
    if "updated_at" not in issue:
        return "attribute_not_exists(#updated_at)"
    values[":previous_update"] = issue["updated_at"]
    return "#updated_at = :previous_update"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def _edit_time(issue: dict) -> str:
    now = _now()
    if now == issue.get("updated_at"):
        return (datetime.fromisoformat(now) + timedelta(microseconds=1)).isoformat()
    return now


def _history(
    identifier: str, seq: int, field: str, old_value, new_value, actor: str, at: str
) -> dict:
    return {
        "seq": seq,
        "issue_id": identifier,
        "field": field,
        "old_value": old_value,
        "new_value": new_value,
        "actor": actor,
        "at": at,
    }


def _parent_for(identifier: str, parent: str | None) -> str | None:
    if parent is None:
        return None
    parent = _unpad(parent)
    if parent == identifier:
        raise ValueError("issue cannot be its own parent")
    return parent


def create_issue(
    identifier: str | None = None,
    title: str = "",
    description: str = "",
    priority: int | None = None,
    parent: str | None = None,
    actor: str = "elara",
    labels: list[str] | None = None,
    created_at: str | None = None,
    url: str | None = None,
    client=None,
) -> dict:
    client = client if client is not None else get_client()
    identifier = _unpad(identifier or next_identifier(client))
    parent = _parent_for(identifier, parent)
    issue = {
        **_new_issue(identifier),
        "title": title,
        "description": description,
        "priority": priority,
        "parent": parent,
        "url": url,
        "created_by": actor,
        "created_at": created_at or _now(),
        "labels": sorted(set(labels or ())),
    }
    return _insert_issue(
        client, _with_lifecycle_fields(issue), actor, issue["created_at"]
    )


def _new_issue(identifier: str) -> dict:
    return dict(
        identifier=identifier,
        title="",
        description="",
        state="Backlog",
        priority=None,
        parent=None,
        url=None,
        created_at=None,
        created_by="elara",
        started_at=None,
        completed_at=None,
        grooming_started_at=None,
        grooming_completed_at=None,
        assignee=None,
        linear_id=None,
        qa_verdict=None,
        qa_findings="",
        qa_evidence=[],
        qa_reviewed_at=None,
        qa_reviewer=None,
        qa_submission_token=None,
        qa_specs_revision=None,
        labels=[],
    )


def _insert_issue(
    client, issue: dict, actor: str, now: str, *, seq: int = 0, **kwargs
) -> dict:
    issue["updated_at"] = now
    identifier, labels = issue["identifier"], issue["labels"]
    _issue_put_transaction(
        client,
        issue=issue,
        added_labels=labels,
        counter_deltas={
            "total": 1,
            f"state#{issue['state']}": 1,
            **{f"label#{label}": 1 for label in labels},
        },
        history_entries=[
            _history(identifier, seq, "created", None, issue["title"], actor, now)
        ],
        **kwargs,
    )
    return issue


def get_issue(identifier: str, *, client=None, consistent: bool = True) -> dict | None:
    client = client if client is not None else get_client()
    item = client.get_item(
        TableName=settings.dynamo_table_name,
        Key=_key(ISSUE_APP, issue_key(identifier)),
        ConsistentRead=consistent,
    ).get("Item")
    return _issue_attrs(item) if item else None


def _require_issue(client, identifier: str) -> dict:
    issue = get_issue(identifier, client=client)
    if issue is None:
        raise ValueError(f"issue {identifier} not found")
    return issue


def _commit_edit(
    client,
    old: dict,
    issue: dict,
    fields: list[str],
    actor: str,
    *,
    now: str,
    extra_items: list[dict] | None = None,
    **kwargs,
) -> dict:
    issue["updated_at"] = now
    identifier = issue["identifier"]
    counter_id = _history_counter(identifier)
    actions = list(extra_items or ())
    seq = 0
    if fields:
        seq = get_counter(counter_id, client)
        reserve = _add(COUNTER_APP, counter_id, len(fields))
        # Reserve the history sequence inside the edit so rejected writes leave it unchanged.
        reserve["ConditionExpression"] = (
            "#value = :previous"
            if seq
            else "attribute_not_exists(#value) OR #value = :previous"
        )
        reserve["ExpressionAttributeValues"][":previous"] = _SERIALIZER.serialize(seq)
        actions.append({"Update": reserve})
    _issue_put_transaction(
        client,
        issue=issue,
        old_issue=old,
        history_entries=[
            _history(
                identifier,
                seq + offset,
                field,
                old.get(field),
                issue[field],
                actor,
                now,
            )
            for offset, field in enumerate(fields, start=1)
        ],
        extra_items=actions,
        **kwargs,
    )
    return issue


def _edit_issue(
    client,
    old: dict,
    changes: dict,
    actor: str,
    *,
    expected_state: str | None = None,
    now: str | None = None,
    **kwargs,
) -> dict:
    changes = {
        field: value for field, value in changes.items() if value != old.get(field)
    }
    if not changes and not kwargs.get("extra_items"):
        return old
    issue = {**old, **changes}
    added = sorted(set(issue["labels"]) - set(old["labels"]))
    removed = sorted(set(old["labels"]) - set(issue["labels"]))
    deltas = {f"label#{label}": 1 for label in added}
    deltas.update({f"label#{label}": -1 for label in removed})
    if issue["state"] != old["state"]:
        deltas.update({f"state#{old['state']}": -1, f"state#{issue['state']}": 1})
    return _commit_edit(
        client,
        old,
        issue,
        list(changes),
        actor,
        now=now or _edit_time(old),
        expected_state=old["state"] if expected_state is None else expected_state,
        added_labels=added,
        removed_labels=removed,
        counter_deltas=deltas,
        **kwargs,
    )


def update_issue(
    identifier: str,
    *,
    title: str | None = None,
    description: str | None = None,
    parent=UNSET,
    priority=UNSET,
    url=UNSET,
    assignee=UNSET,
    qa_verdict=UNSET,
    qa_findings=UNSET,
    qa_evidence=UNSET,
    qa_reviewed_at=UNSET,
    qa_reviewer=UNSET,
    qa_submission_token=UNSET,
    qa_specs_revision=UNSET,
    started_at=UNSET,
    completed_at=UNSET,
    grooming_started_at=UNSET,
    grooming_completed_at=UNSET,
    created_by=UNSET,
    linear_id=UNSET,
    acceptance_criteria=UNSET,
    test_notes=UNSET,
    ux_reviews=UNSET,
    state=UNSET,
    expected_issue: dict | None = None,
    actor: str = "elara",
    client=None,
) -> dict:
    client = client if client is not None else get_client()
    old = (
        expected_issue
        if expected_issue is not None
        else _require_issue(client, identifier)
    )
    changes = {
        field: value
        for field, value in dict(
            title=UNSET if title is None else title,
            description=UNSET if description is None else description,
            parent=UNSET if parent is UNSET else _parent_for(old["identifier"], parent),
            priority=priority,
            url=url,
            assignee=assignee,
            qa_verdict=qa_verdict,
            qa_findings=qa_findings,
            qa_evidence=qa_evidence,
            qa_reviewed_at=qa_reviewed_at,
            qa_reviewer=qa_reviewer,
            qa_submission_token=qa_submission_token,
            qa_specs_revision=qa_specs_revision,
            started_at=started_at,
            completed_at=completed_at,
            grooming_started_at=grooming_started_at,
            grooming_completed_at=grooming_completed_at,
            created_by=created_by,
            linear_id=linear_id,
            acceptance_criteria=acceptance_criteria,
            test_notes=test_notes,
            ux_reviews=ux_reviews,
            state=state,
        ).items()
        if value is not UNSET
    }
    return _edit_issue(client, old, changes, actor)


def update_state(
    identifier: str,
    new_state: str,
    *,
    expected_state: str | None = None,
    expected_issue: dict | None = None,
    changes: dict | None = None,
    actor: str = "elara",
    client=None,
) -> dict:
    client = client if client is not None else get_client()
    old = (
        expected_issue
        if expected_issue is not None
        else _require_issue(client, identifier)
    )
    previous = old["state"]
    expected_state = previous if expected_state is None else expected_state
    if new_state == previous:
        if expected_state != previous:
            _issue_put_transaction(
                client, issue=old, old_issue=old, expected_state=expected_state
            )
        return old
    now = _edit_time(old)
    if changes is None:
        changes = {}
        if new_state == "Done" and not old["completed_at"]:
            changes["completed_at"] = now
        if new_state == "Grooming" and not old["grooming_started_at"]:
            changes["grooming_started_at"] = now
        # The low-level state setter historically records just the state change.
        return _commit_edit(
            client,
            old,
            {**old, **changes, "state": new_state},
            ["state"],
            actor,
            now=now,
            expected_state=expected_state,
            counter_deltas={f"state#{previous}": -1, f"state#{new_state}": 1},
        )
    return _edit_issue(
        client,
        old,
        {**changes, "state": new_state},
        actor,
        now=now,
        expected_state=expected_state,
    )


def _change_label(
    identifier: str, label: str, *, add: bool, actor: str, client
) -> dict:
    client = client if client is not None else get_client()
    old = _require_issue(client, identifier)
    labels = set(old["labels"])
    if (label in labels) == add:
        return old
    labels.symmetric_difference_update({label})
    return _edit_issue(client, old, {"labels": sorted(labels)}, actor)


def add_label(
    identifier: str, label: str, *, actor: str = "elara", client=None
) -> dict:
    return _change_label(identifier, label, add=True, actor=actor, client=client)


def remove_label(
    identifier: str, label: str, *, actor: str = "elara", client=None
) -> dict:
    return _change_label(identifier, label, add=False, actor=actor, client=client)


def _issue_check(identifier: str) -> dict:
    return _action(
        "ConditionCheck",
        Key=_key(ISSUE_APP, issue_key(identifier)),
        **_condition(_EXISTS),
    )


def add_comment(
    identifier: str,
    author: str | None,
    body: str,
    *,
    created_at: str | None = None,
    ulid: str | None = None,
    include_id: bool = False,
    client=None,
) -> dict:
    client = client if client is not None else get_client()
    issue = _require_issue(client, identifier)
    identifier = issue["identifier"]
    created_at = created_at or _now()
    ulid = ulid or uuid4().hex[:26]
    comment = dict(issue_id=identifier, author=author, body=body, created_at=created_at)
    key = comment_key(identifier, created_at, ulid)
    _edit_issue(
        client,
        issue,
        {},
        author or "elara",
        extra_items=[_put(COMMENT_APP, key, comment, **_condition(_ABSENT))],
    )
    return _comment_with_id(comment, key) if include_id else comment


def add_history(
    identifier: str,
    field: str,
    old_value,
    new_value,
    *,
    actor: str = "elara",
    at: str | None = None,
    client=None,
) -> dict:
    client = client if client is not None else get_client()
    identifier = _require_issue(client, identifier)["identifier"]
    seq = _increment(client, COUNTER_APP, _history_counter(identifier))
    entry = _history(identifier, seq, field, old_value, new_value, actor, at or _now())
    _transact(client, [_issue_check(identifier), _history_item(identifier, entry)])
    return entry


def _compact_projection() -> tuple[str, dict[str, str]]:
    names = {f"#p{i}": field for i, field in enumerate(COMPACT_ISSUE_FIELDS)}
    return ", ".join(names), names


def _query_page(
    client,
    app: str,
    prefix: str | None,
    consistent: bool,
    projection: tuple[str, dict[str, str]] | None = None,
    **kwargs,
) -> dict:
    expression = "#app = :app"
    names, values = {"#app": "app"}, {":app": app}
    if prefix is not None:
        expression += " AND begins_with(#id, :prefix)"
        names["#id"] = "id"
        values[":prefix"] = prefix
    if projection is not None:
        kwargs["ProjectionExpression"], projection_names = projection
        names.update(projection_names)
    return client.query(
        TableName=settings.dynamo_table_name,
        KeyConditionExpression=expression,
        ExpressionAttributeNames=names,
        ExpressionAttributeValues=_serialize(values),
        ConsistentRead=consistent,
        **kwargs,
    )


def _query(client, app: str, prefix: str, consistent: bool = True):
    start = {}
    while True:
        page = _query_page(
            client, app, prefix, consistent, ScanIndexForward=True, **start
        )
        yield from page["Items"]
        if not (key := page.get("LastEvaluatedKey")):
            return
        start = {"ExclusiveStartKey": key}


def _comment_with_id(comment: dict, key: str) -> dict:
    identifier = comment["issue_id"]
    return {**comment, "id": f"{identifier}{key[len(pad_identifier(identifier)):]}"}


def list_comments(
    identifier: str, *, client=None, consistent: bool = True, include_id: bool = False
) -> list[dict]:
    client = client if client is not None else get_client()
    return [
        _comment_with_id(_attrs(item), item["id"]["S"]) if include_id else _attrs(item)
        for item in _query(
            client, COMMENT_APP, f"{pad_identifier(identifier)}#", consistent
        )
    ]


def list_history(
    identifier: str, *, client=None, consistent: bool = True
) -> list[dict]:
    client = client if client is not None else get_client()
    return [
        {**_attrs(item), "seq": int(item["id"]["S"].rsplit("#", 1)[1])}
        for item in _query(
            client, HISTORY_APP, f"{pad_identifier(identifier)}#", consistent
        )
    ]


def list_children(
    parent_identifier: str, *, client=None, consistent: bool = True
) -> list[str]:
    client = client if client is not None else get_client()
    prefix = f"{pad_identifier(parent_identifier)}#"
    return [
        _unpad(
            item["identifier"]["S"]
            if "identifier" in item
            else item["id"]["S"][len(prefix) :]
        )
        for item in _query(client, CHILD_APP, prefix, consistent)
    ]


def list_state_cards(
    state: str, *, limit: int = 100, next_token: str | None = None, client=None
) -> dict:
    client = client if client is not None else get_client()
    start = (
        {"ExclusiveStartKey": _key(STATE_APP, next_token)}
        if next_token is not None
        else {}
    )
    page = _query_page(
        client,
        STATE_APP,
        f"{state}#",
        True,
        ScanIndexForward=False,
        Limit=limit,
        **start,
    )
    key = page.get("LastEvaluatedKey")
    return {
        "items": [_issue_attrs(item) for item in page["Items"]],
        "next_cursor": key["id"]["S"] if key else None,
    }


def list_issue_ids_by_label(label: str, client=None) -> list[str]:
    client = client if client is not None else get_client()
    return [
        _unpad(item["identifier"]["S"])
        for item in _query(client, LABEL_APP, f"{label}#")
        if item["id"]["S"] == label_item_key(label, item["identifier"]["S"])
    ]


def get_issues_by_label(label: str, client=None) -> list[dict]:
    client = client if client is not None else get_client()
    return _batch_get_issues(client, list_issue_ids_by_label(label, client))


def _batch_get_issues(client, identifiers: list[str]) -> list[dict]:
    table = settings.dynamo_table_name
    issues = {}
    for offset in range(0, len(identifiers), 100):
        keys = [
            _key(ISSUE_APP, issue_key(identifier))
            for identifier in identifiers[offset : offset + 100]
        ]
        pending = {table: {"Keys": keys, "ConsistentRead": True}}
        for attempt in range(6):
            result = client.batch_get_item(RequestItems=pending)
            for item in result["Responses"].get(table, ()):
                issue = _issue_attrs(item)
                issues[issue["identifier"]] = issue
            if not (pending := result.get("UnprocessedKeys")):
                break
            if attempt < 5:
                sleep(0.05 * 2**attempt)
        else:
            raise RuntimeError(
                "DynamoDB BatchGetItem left issue keys unprocessed after retries"
            )
    return [issues[identifier] for identifier in identifiers if identifier in issues]


def list_issues(
    state: str | None = None,
    label: str | None = None,
    limit: int = 50,
    offset: int = 0,
    cursor: str | None = None,
    *,
    compact: bool = False,
    client=None,
) -> dict:
    client = client if client is not None else get_client()
    key = decode_cursor(cursor)
    if label is not None:
        if key is not None:
            index = key.get("offset")
            if key.keys() != {"offset"} or type(index) is not int or index < 0:
                raise ValueError("invalid cursor")
            offset = index
        issues = get_issues_by_label(label, client)
        if state is not None:
            issues = [issue for issue in issues if issue["state"] == state]
        issues.sort(
            key=lambda issue: (issue["created_at"] or "", issue["identifier"]),
            reverse=True,
        )
        total = (
            len(issues) if state is not None else get_counter(f"label#{label}", client)
        )
        end = offset + limit
        items = issues[offset:end]
        return {
            "items": [compact_issue(item) for item in items] if compact else items,
            "total": total,
            "next_cursor": (
                encode_cursor({"offset": end}) if end < len(issues) else None
            ),
        }

    app, prefix = (ISSUE_APP, None) if state is None else (STATE_APP, f"{state}#")
    if key is not None:
        sort_key = key.get("id")
        if (
            key.keys() != {"app", "id"}
            or key["app"] != {"S": app}
            or not isinstance(sort_key, dict)
            or sort_key.keys() != {"S"}
            or not isinstance(sort_key["S"], str)
            or not sort_key["S"]
            or (prefix is not None and not sort_key["S"].startswith(prefix))
        ):
            raise ValueError("invalid cursor")
        offset = 0
    total = get_counter("total" if state is None else f"state#{state}", client)
    projection = _compact_projection() if compact and state is None else None

    def fetch(size: int, start: dict | None) -> dict:
        return _query_page(
            client,
            app,
            prefix,
            True,
            projection=projection,
            Limit=size,
            ScanIndexForward=False,
            **({"ExclusiveStartKey": start} if start is not None else {}),
        )

    while offset > 0:
        page = fetch(min(offset, 250), key)
        offset -= len(page["Items"])
        if not (key := page.get("LastEvaluatedKey")):
            return {"items": [], "total": total, "next_cursor": None}

    page = fetch(limit, key)
    raw_items = page["Items"]
    key = page.get("LastEvaluatedKey") or None
    while state is None and key is not None and len(raw_items) < limit:
        page = fetch(limit - len(raw_items), key)
        raw_items.extend(page["Items"])
        key = page.get("LastEvaluatedKey") or None
    items = [_issue_attrs(item) for item in raw_items]
    if state is not None:
        items = [
            issue
            for issue in _batch_get_issues(
                client, [item["identifier"] for item in items]
            )
            if issue["state"] == state
        ]
    return {
        "items": [compact_issue(item) for item in items] if compact else items,
        "total": total,
        "next_cursor": encode_cursor(key),
    }


def _delete(app: str, record_id: str, **kwargs) -> dict:
    return _action("Delete", Key=_key(app, record_id), **kwargs)


def delete_issue(identifier: str, *, client=None) -> bool:
    client = client if client is not None else get_client()
    old = get_issue(identifier, client=client)
    if old is None:
        return False
    identifier, state = old["identifier"], old["state"]
    names, values = dict(_KEY_NAMES), {}
    condition = _EXISTS + " AND " + _version_condition(old, names, values)
    labels = old["labels"]
    actions = [
        _delete(
            ISSUE_APP,
            issue_key(identifier),
            ConditionExpression=condition,
            ExpressionAttributeNames=names,
            **({"ExpressionAttributeValues": _serialize(values)} if values else {}),
        ),
        _delete(STATE_APP, state_card_key(state, identifier)),
        *(_delete(LABEL_APP, label_item_key(label, identifier)) for label in labels),
    ]
    if old["parent"]:
        actions.append(_delete(CHILD_APP, child_link_key(old["parent"], identifier)))
    actions.extend(
        _delete(CHILD_APP, child_link_key(identifier, child))
        for child in list_children(identifier, client=client)
    )
    actions.extend(
        {"Update": _add(COUNTER_APP, counter, -1)}
        for counter in (
            "total",
            f"state#{state}",
            *(f"label#{label}" for label in labels),
        )
    )
    _transact(client, actions)
    return True


def import_issue(
    identifier: str, fields: dict, comments: list[dict], old: dict | None
) -> None:
    client = get_client()
    identifier = _unpad(identifier)
    fields = {**fields, "parent": _parent_for(identifier, fields["parent"])}
    prefix = f"{pad_identifier(identifier)}#"
    previous = {
        item["id"]["S"]: _attrs(item) for item in _query(client, COMMENT_APP, prefix)
    }
    replacement = {}
    for index, comment in enumerate(comments):
        at = comment.get("created_at")
        key = comment_key(identifier, at or "", f"import-{index:09d}")
        replacement[key] = dict(
            issue_id=identifier,
            author=comment.get("author"),
            body=comment.get("body", ""),
            created_at=at,
        )
    actions = [
        _delete(COMMENT_APP, key) for key in previous.keys() - replacement.keys()
    ]
    actions.extend(
        _put(COMMENT_APP, key, comment)
        for key, comment in replacement.items()
        if comment != previous.get(key)
    )
    if match := _IDENTIFIER.fullmatch(identifier):
        # Advance the allocator without moving it backward under concurrent imports.
        update = _add(SEQ_APP, ISSUE_SEQ_ID, int(match[1]))
        update["UpdateExpression"] = "SET #value = :delta"
        update["ConditionExpression"] = (
            "attribute_not_exists(#value) OR #value < :delta"
        )
        try:
            client.update_item(**update)
        except client.exceptions.ConditionalCheckFailedException:
            pass
    if old is None:
        seq = 0
        if client.get_item(
            TableName=settings.dynamo_table_name,
            Key=_key(HISTORY_APP, history_key(identifier, 0)),
            ConsistentRead=True,
        ).get("Item"):
            seq = _increment(client, COUNTER_APP, _history_counter(identifier))
        _insert_issue(
            client,
            {**_new_issue(identifier), **fields},
            "import",
            _now(),
            seq=seq,
            extra_items=actions,
        )
    else:
        _edit_issue(client, old, fields, "import", extra_items=actions)


def get_counter(counter_id: str, client=None) -> int:
    client = client if client is not None else get_client()
    item = client.get_item(
        TableName=settings.dynamo_table_name,
        Key=_key(COUNTER_APP, counter_id),
        ConsistentRead=True,
    ).get("Item")
    return int(item["value"]["N"]) if item else 0


def get_counts(client=None) -> dict:
    client = client if client is not None else get_client()
    return {
        "total": get_counter("total", client),
        **{
            group: {
                item["id"]["S"].split("#", 1)[1]: int(item["value"]["N"])
                for item in _query(client, COUNTER_APP, prefix)
            }
            for group, prefix in (("states", "state#"), ("labels", "label#"))
        },
    }


def count_app_items(app_name: str, client=None) -> int:
    """Return the number of items stored under one app partition."""
    client = client if client is not None else get_client()
    total = 0
    kwargs: dict = {
        "TableName": settings.dynamo_table_name,
        "KeyConditionExpression": "#app = :app",
        "ExpressionAttributeNames": {"#app": "app"},
        "ExpressionAttributeValues": {":app": {"S": app_name}},
        "Select": "COUNT",
    }
    while True:
        response = client.query(**kwargs)
        total += int(response.get("Count", 0))
        last_key = response.get("LastEvaluatedKey")
        if not last_key:
            return total
        kwargs["ExclusiveStartKey"] = last_key


def get_table_counts(client=None) -> dict[str, int]:
    """Return health counts for issues, comments, history and labels."""
    client = client if client is not None else get_client()
    counts = get_counts(client)
    labels_by_name = counts.get("labels", {})
    return {
        "issues": int(counts.get("total", 0)),
        "comments": count_app_items(COMMENT_APP, client),
        "history": count_app_items(HISTORY_APP, client),
        "labels": sum(int(value) for value in labels_by_name.values()),
    }
