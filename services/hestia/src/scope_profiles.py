"""Named snapshots of the Business Oracle scope."""

import logging
from datetime import datetime, timezone

from clio_client import get_item, put_item
from oracle_scope import get_scope, set_scope
from scope_audit import record_allocation_change, record_profile_change

logger = logging.getLogger(__name__)

PROFILES_APP = "oracle-scope-profiles"
PROFILES_ID = "profiles"
DEFAULT_ALLOCATIONS = {"admin": 20, "vimalmenon": 30, "completeautomate": 50}
ALLOCATION_NAMES = tuple(DEFAULT_ALLOCATIONS)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _coerce(item: dict | None) -> dict:
    collection = {
        "profiles": {},
        "allocations": dict(DEFAULT_ALLOCATIONS),
        "allocations_stored": False,
        "active_profile": "default",
        "version": 0,
        "updated_at": None,
    }
    if not isinstance(item, dict):
        return collection

    stored_profiles = item.get("profiles")
    if isinstance(stored_profiles, dict):
        for key, value in stored_profiles.items():
            if not isinstance(value, dict) or not isinstance(value.get("name"), str):
                continue
            collection["profiles"][key] = {
                "name": value["name"],
                "label": (
                    value.get("label", "")
                    if isinstance(value.get("label", ""), str)
                    else ""
                ),
                "scope_text": (
                    value.get("scope_text", "")
                    if isinstance(value.get("scope_text", ""), str)
                    else ""
                ),
                "in_scope": (
                    [entry for entry in value["in_scope"] if isinstance(entry, str)]
                    if isinstance(value.get("in_scope"), list)
                    else []
                ),
                "out_of_scope": (
                    [entry for entry in value["out_of_scope"] if isinstance(entry, str)]
                    if isinstance(value.get("out_of_scope"), list)
                    else []
                ),
                "created_at": (
                    value.get("created_at", "")
                    if isinstance(value.get("created_at", ""), str)
                    else ""
                ),
                "updated_at": (
                    value.get("updated_at", "")
                    if isinstance(value.get("updated_at", ""), str)
                    else ""
                ),
                "source_profile_id": (
                    value.get("source_profile_id")
                    if isinstance(value.get("source_profile_id"), str)
                    else None
                ),
            }

    if isinstance(item.get("active_profile"), str) and item["active_profile"]:
        collection["active_profile"] = item["active_profile"]

    version = item.get("version")
    if isinstance(version, bool):
        version = None
    elif isinstance(version, str):
        try:
            version = int(version)
        except ValueError:
            version = None
    if isinstance(version, int) and version >= 0:
        collection["version"] = version

    if isinstance(item.get("updated_at"), str) or item.get("updated_at") is None:
        collection["updated_at"] = item.get("updated_at")

    stored_allocations = item.get("allocations")
    if isinstance(stored_allocations, dict):
        collection["allocations_stored"] = True
        for name in ALLOCATION_NAMES:
            value = stored_allocations.get(name)
            if isinstance(value, bool):
                continue
            if isinstance(value, str):
                try:
                    value = int(value)
                except ValueError:
                    continue
            if isinstance(value, int) and 0 <= value <= 100:
                collection["allocations"][name] = value

    return collection


class ProfileVersionConflict(ValueError):
    def __init__(self, expected: int, actual: int):
        self.expected = expected
        self.actual = actual
        super().__init__(
            f"profile version conflict: expected {expected}, current is {actual}"
        )


async def _load_collection() -> dict:
    collection = _coerce(await get_item(PROFILES_APP, PROFILES_ID))
    if not collection["profiles"]:
        scope = await get_scope()
        now = _now()
        collection["profiles"]["default"] = {
            "name": "default",
            "label": "Default scope",
            "scope_text": scope["scope_text"],
            "in_scope": list(scope["in_scope"]),
            "out_of_scope": list(scope["out_of_scope"]),
            "created_at": now,
            "updated_at": now,
        }
        collection["active_profile"] = "default"
        collection = await _save_collection(collection)
    return collection


async def _save_collection(
    collection: dict, expected_version: int | None = None
) -> dict:
    if expected_version is not None and int(expected_version) != int(
        collection["version"]
    ):
        raise ProfileVersionConflict(int(expected_version), int(collection["version"]))

    collection["version"] = int(collection["version"]) + 1
    collection["updated_at"] = _now()
    persisted = await put_item(
        PROFILES_APP,
        PROFILES_ID,
        profiles=collection["profiles"],
        allocations=collection["allocations"],
        active_profile=collection["active_profile"],
        version=collection["version"],
        updated_at=collection["updated_at"],
    )
    return _coerce(persisted)


async def list_profiles() -> list[dict]:
    return list((await _load_collection())["profiles"].values())


async def get_active_profile() -> str:
    return (await _load_collection())["active_profile"]


async def get_profile(name: str) -> dict | None:
    return (await _load_collection())["profiles"].get(name)


async def create_profile(
    name: str,
    label: str = "",
    scope_text: str | None = None,
    in_scope: list[str] | None = None,
    out_of_scope: list[str] | None = None,
) -> dict:
    if not name or not name.strip():
        raise ValueError("profile name is required")

    collection = await _load_collection()
    if name in collection["profiles"]:
        raise ValueError(f"profile {name} already exists")

    if scope_text is None or in_scope is None or out_of_scope is None:
        scope = await get_scope()
        if scope_text is None:
            scope_text = scope["scope_text"]
        if in_scope is None:
            in_scope = list(scope["in_scope"])
        if out_of_scope is None:
            out_of_scope = list(scope["out_of_scope"])

    now = _now()
    profile = {
        "name": name,
        "label": label,
        "scope_text": scope_text,
        "in_scope": [] if in_scope is None else list(in_scope),
        "out_of_scope": [] if out_of_scope is None else list(out_of_scope),
        "created_at": now,
        "updated_at": now,
    }
    collection["profiles"][name] = profile
    await _save_collection(collection)
    return profile


async def clone_profile(
    source_name: str,
    new_name: str,
    label: str = "",
    actor: str = "admin",
) -> dict:
    """Deep-copy an existing profile into a new one under a unique name.

    Guardrails: never mutates the source profile or active_profile; the new
    profile's scope inputs are independent copies. Audits the clone with the
    source profile ID (fail-soft).
    """
    if not new_name or not new_name.strip():
        raise ValueError("profile name is required")

    collection = await _load_collection()
    source = collection["profiles"].get(source_name)
    if source is None:
        raise ValueError(f"profile {source_name} not found")
    if new_name in collection["profiles"]:
        raise ValueError(f"profile {new_name} already exists")

    now = _now()
    profile = {
        "name": new_name,
        "label": label if label else source.get("label", ""),
        "scope_text": source.get("scope_text", ""),
        "in_scope": list(source.get("in_scope", [])),
        "out_of_scope": list(source.get("out_of_scope", [])),
        "created_at": now,
        "updated_at": now,
        "source_profile_id": source_name,
    }
    collection["profiles"][new_name] = profile
    await _save_collection(collection)
    try:
        await record_profile_change(
            actor=actor,
            action="clone",
            profile=new_name,
            source_profile_id=source_name,
        )
    except Exception as exc:  # audit is best-effort; the clone already persisted
        logger.error("profile clone audit write failed: %s", exc)
    return profile


async def update_profile(
    name: str,
    label: str | None = None,
    scope_text: str | None = None,
    in_scope: list[str] | None = None,
    out_of_scope: list[str] | None = None,
    expected_version: int | None = None,
) -> dict:
    collection = await _load_collection()
    profile = collection["profiles"].get(name)
    if profile is None:
        raise ValueError(f"profile {name} not found")

    if label is not None:
        profile["label"] = label
    if scope_text is not None:
        profile["scope_text"] = scope_text
    if in_scope is not None:
        profile["in_scope"] = list(in_scope)
    if out_of_scope is not None:
        profile["out_of_scope"] = list(out_of_scope)
    profile["updated_at"] = _now()
    await _save_collection(collection, expected_version=expected_version)
    if profile.get("source_profile_id"):
        try:
            await record_profile_change(
                actor="admin",
                action="edit",
                profile=name,
                source_profile_id=profile.get("source_profile_id"),
            )
        except Exception as exc:  # audit is best-effort; the edit already persisted
            logger.error("profile edit audit write failed: %s", exc)
    return profile


async def delete_profile(name: str) -> dict:
    collection = await _load_collection()
    if name not in collection["profiles"]:
        raise ValueError(f"profile {name} not found")
    if collection["active_profile"] == name:
        raise ValueError("cannot delete the active profile")
    if len(collection["profiles"]) <= 1:
        raise ValueError("cannot delete the last remaining profile")

    del collection["profiles"][name]
    await _save_collection(collection)
    return {"deleted": name}


async def activate_profile(name: str) -> dict:
    collection = await _load_collection()
    profile = collection["profiles"].get(name)
    if profile is None:
        raise ValueError(f"profile {name} not found")

    if not profile["scope_text"].strip():
        raise ValueError(f"cannot activate profile '{name}': scope_text is empty")
    if not profile["in_scope"]:
        raise ValueError(f"cannot activate profile '{name}': in_scope is empty")
    if collection["active_profile"] == name:
        scope = await get_scope()
        return {
            "active_profile": name,
            "profile": profile,
            "scope_version": scope["version"],
        }

    new_scope = await set_scope(
        profile["scope_text"],
        profile["in_scope"],
        profile["out_of_scope"],
        updated_by=f"activate:{name}",
        validate=False,
    )
    collection["active_profile"] = name
    await _save_collection(collection)
    return {
        "active_profile": name,
        "profile": profile,
        "scope_version": new_scope["version"],
    }


DEFAULT_PROFILE_NAME = "default"
ADMIN_PROFILE_NAME = "admin"

SEED_PROFILES: list[dict] = [
    {
        "name": "completeautomate",
        "label": "Complete Automate",
        "scope_text": (
            "The Business Oracle covers maturing the completeautomate.com "
            "consultancy marketing site — content, positioning, service "
            "descriptions, and conversion paths. Out of scope: admin console, "
            "microservices, Kubernetes (Olympus k3s) cluster, personal matters, "
            "finance, HR."
        ),
        "in_scope": [
            "completeautomate.com consultancy marketing site",
            "content",
            "positioning",
            "service descriptions",
            "conversion paths",
        ],
        "out_of_scope": [
            "admin console",
            "microservices",
            "Kubernetes (Olympus k3s) cluster",
            "personal matters",
            "finance",
            "HR/hiring",
        ],
    },
    {
        "name": "vimalmenon",
        "label": "Vimal Menon",
        "scope_text": (
            "The Business Oracle covers maturing the vimalmenon.com personal "
            "portfolio site — content, project showcases, and professional "
            "presentation. Out of scope: admin console, microservices, "
            "Kubernetes (Olympus k3s) cluster, completeautomate.com site, "
            "personal matters, finance, HR."
        ),
        "in_scope": [
            "vimalmenon.com personal portfolio site",
            "content",
            "project showcases",
            "professional presentation",
        ],
        "out_of_scope": [
            "admin console",
            "microservices",
            "Kubernetes (Olympus k3s) cluster",
            "completeautomate.com site",
            "personal matters",
            "finance",
            "HR/hiring",
        ],
    },
]


async def rename_profile(old_name: str, new_name: str) -> str | None:
    """Rename a profile, preserving scope_text/in_scope/out_of_scope byte-identically.

    Idempotent: returns None when old_name is already absent.
    """
    collection = await _load_collection()
    profiles = collection["profiles"]
    if old_name not in profiles:
        return None
    if new_name in profiles:
        del profiles[old_name]
    else:
        profile = profiles.pop(old_name)
        profile["name"] = new_name
        profiles[new_name] = profile
    if collection["active_profile"] == old_name:
        collection["active_profile"] = new_name
    await _save_collection(collection)
    return new_name


async def seed_scope_profiles() -> dict:
    """Seed the three named Oracle scope profiles. Idempotent.

    Renames 'default' -> 'admin' (byte-identical scope), then creates
    'completeautomate' and 'vimalmenon' if missing. A second run renames
    nothing and creates zero profiles.
    """
    renamed = await rename_profile(DEFAULT_PROFILE_NAME, ADMIN_PROFILE_NAME)
    created: list[str] = []
    for seed in SEED_PROFILES:
        if await get_profile(seed["name"]) is not None:
            continue
        await create_profile(
            seed["name"],
            label=seed["label"],
            scope_text=seed["scope_text"],
            in_scope=seed["in_scope"],
            out_of_scope=seed["out_of_scope"],
        )
        created.append(seed["name"])
    return {"renamed": renamed, "created": created}


def _validate_allocations(allocations: dict, current: dict | None = None) -> dict:
    """Validate a full allocations map; raise ValueError on any violation."""
    if not isinstance(allocations, dict):
        raise ValueError("allocations must be a map")
    if set(allocations.keys()) != set(ALLOCATION_NAMES):
        raise ValueError(
            f"allocations must have exactly keys {', '.join(ALLOCATION_NAMES)}"
        )
    normalized: dict[str, int] = {}
    for name in ALLOCATION_NAMES:
        value = allocations[name]
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError(f"allocation for '{name}' must be an integer")
        if value < 10:
            raise ValueError(f"allocation for '{name}' must be at least 10")
        if value > 100:
            raise ValueError(f"allocation for '{name}' must be at most 100")
        normalized[name] = value
    total = sum(normalized.values())
    if total != 100:
        raise ValueError(f"allocations must sum to exactly 100 (got {total})")
    if current is not None:
        for name in ALLOCATION_NAMES:
            diff = abs(normalized[name] - current[name])
            if diff > 10:
                raise ValueError(
                    f"allocation for '{name}' may not change by more than "
                    f"10 points (change is {diff})"
                )
    return normalized


async def get_allocations() -> dict:
    """Return the current per-profile allocations (defaults when absent)."""
    return dict((await _load_collection())["allocations"])


async def set_allocations(allocations: dict, actor: str = "admin") -> dict:
    """Validate + persist per-profile allocations, auditing successful changes.

    Guardrails: does NOT call oracle_scope.set_scope and does NOT modify
    active_profile or any profile's scope_text/in_scope/out_of_scope.
    Rejected writes raise ValueError and emit no audit entry.
    """
    collection = await _load_collection()
    old = dict(collection["allocations"])
    current = old if collection.get("allocations_stored") else None
    normalized = _validate_allocations(allocations, current=current)
    if old == normalized:
        return dict(normalized)
    collection["allocations"] = normalized
    await _save_collection(collection)
    await record_allocation_change(
        actor=actor,
        old_allocations=old,
        new_allocations=dict(normalized),
    )
    return dict(normalized)
