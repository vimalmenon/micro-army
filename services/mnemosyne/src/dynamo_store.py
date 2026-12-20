"""DynamoDB persistence for Mnemosyne issue documents and their read models."""

import re
from datetime import datetime, timedelta, timezone
from time import sleep
from uuid import uuid4

import boto3
from boto3.dynamodb.types import TypeDeserializer, TypeSerializer

from config import settings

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


def _issue_attrs(item: dict) -> dict:
    attrs = _attrs(item)
    attrs["identifier"] = _unpad(attrs["identifier"])
    return attrs


def _key(app: str, record_id: str) -> dict:
    return {"app": {"S": app}, "id": {"S": record_id}}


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
        # Full-document puts must also detect concurrent edits in the same state.
        names["#updated_at"] = "updated_at"
        if "updated_at" in old_issue:
            condition += " AND #updated_at = :previous_update"
            values[":previous_update"] = old_issue["updated_at"]
        else:
            condition += " AND attribute_not_exists(#updated_at)"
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
    if parent:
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
    labels = sorted(set(labels or ()))
    created_at = created_at or _now()
    issue = dict(
        identifier=identifier,
        title=title,
        description=description,
        state="Backlog",
        priority=priority,
        parent=parent,
        url=url,
        created_at=created_at,
        updated_at=created_at,
        created_by=actor,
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
        labels=labels,
    )
    _issue_put_transaction(
        client,
        issue=issue,
        added_labels=labels,
        counter_deltas={
            "total": 1,
            "state#Backlog": 1,
            **{f"label#{label}": 1 for label in labels},
        },
        history_entries=[
            _history(identifier, 0, "created", None, title, actor, created_at)
        ],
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
    client, old: dict, issue: dict, fields: list[str], actor: str, *, now: str, **kwargs
) -> dict:
    issue["updated_at"] = now
    identifier = issue["identifier"]
    counter_id = _history_counter(identifier)
    seq = get_counter(counter_id, client)
    reserve = _add(COUNTER_APP, counter_id, len(fields))
    # Reserve the history sequence inside the edit so rejected writes leave it unchanged.
    reserve["ConditionExpression"] = (
        "#value = :previous"
        if seq
        else "attribute_not_exists(#value) OR #value = :previous"
    )
    reserve["ExpressionAttributeValues"][":previous"] = _SERIALIZER.serialize(seq)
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
        extra_items=[{"Update": reserve}],
        **kwargs,
    )
    return issue


def update_issue(
    identifier: str,
    *,
    title: str | None = None,
    description: str | None = None,
    parent=UNSET,
    priority=UNSET,
    url=UNSET,
    actor: str = "elara",
    client=None,
) -> dict:
    client = client if client is not None else get_client()
    old = _require_issue(client, identifier)
    changes = {
        field: value
        for field, value in dict(
            title=UNSET if title is None else title,
            description=UNSET if description is None else description,
            parent=UNSET if parent is UNSET else _parent_for(old["identifier"], parent),
            priority=priority,
            url=url,
        ).items()
        if value is not UNSET and value != old[field]
    }
    if not changes:
        return old
    return _commit_edit(
        client,
        old,
        {**old, **changes},
        list(changes),
        actor,
        now=_edit_time(old),
        expected_state=old["state"],
    )


def update_state(
    identifier: str,
    new_state: str,
    *,
    expected_state: str | None = None,
    actor: str = "elara",
    client=None,
) -> dict:
    client = client if client is not None else get_client()
    old = _require_issue(client, identifier)
    previous = old["state"]
    expected_state = previous if expected_state is None else expected_state
    if new_state == previous:
        if expected_state != previous:
            _issue_put_transaction(
                client, issue=old, old_issue=old, expected_state=expected_state
            )
        return old
    now = _edit_time(old)
    issue = {**old, "state": new_state}
    if new_state == "Done" and not old["completed_at"]:
        issue["completed_at"] = now
    if new_state == "Grooming" and not old["grooming_started_at"]:
        issue["grooming_started_at"] = now
    return _commit_edit(
        client,
        old,
        issue,
        ["state"],
        actor,
        now=now,
        expected_state=expected_state,
        counter_deltas={f"state#{previous}": -1, f"state#{new_state}": 1},
    )


def _change_label(
    identifier: str, label: str, *, add: bool, actor: str, client
) -> dict:
    client = client if client is not None else get_client()
    old = _require_issue(client, identifier)
    labels = set(old["labels"])
    if (label in labels) == add:
        return old
    if add:
        labels.add(label)
        actions = {"added_labels": [label]}
    else:
        labels.remove(label)
        actions = {"removed_labels": [label]}
    return _commit_edit(
        client,
        old,
        {**old, "labels": sorted(labels)},
        ["labels"],
        actor,
        now=_edit_time(old),
        expected_state=old["state"],
        counter_deltas={f"label#{label}": 1 if add else -1},
        **actions,
    )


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
    author: str,
    body: str,
    *,
    created_at: str | None = None,
    ulid: str | None = None,
    client=None,
) -> dict:
    client = client if client is not None else get_client()
    identifier = _require_issue(client, identifier)["identifier"]
    created_at = created_at or _now()
    ulid = ulid or uuid4().hex[:26]
    comment = dict(issue_id=identifier, author=author, body=body, created_at=created_at)
    _transact(
        client,
        [
            _issue_check(identifier),
            _put(
                COMMENT_APP,
                comment_key(identifier, created_at, ulid),
                comment,
                **_condition(_ABSENT),
            ),
        ],
    )
    return comment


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


def _query_page(client, app: str, prefix: str, consistent: bool, **kwargs) -> dict:
    return client.query(
        TableName=settings.dynamo_table_name,
        KeyConditionExpression="#app = :app AND begins_with(#id, :prefix)",
        ExpressionAttributeNames=_KEY_NAMES,
        ExpressionAttributeValues=_serialize({":app": app, ":prefix": prefix}),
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


def list_comments(
    identifier: str, *, client=None, consistent: bool = True
) -> list[dict]:
    client = client if client is not None else get_client()
    return [
        _attrs(item)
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
    identifiers = list_issue_ids_by_label(label, client)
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
