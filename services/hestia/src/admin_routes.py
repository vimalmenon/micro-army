"""Admin user and role management routes backed by Cognito."""

import logging
from typing import Any

from auth.cognito import (
    CognitoClaims,
    add_user_to_group,
    create_user,
    delete_user,
    list_groups,
    list_users,
    remove_user_from_group,
)
from auth.dependencies import require_admin, require_admin_strict
from config import settings
from fastapi import APIRouter, Depends, HTTPException
from sophia_models import (
    CreateUserRequest,
    DeleteUserResponse,
    GroupListItem,
    GroupListResponse,
    UserListItem,
    UserListResponse,
)

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/admin", tags=["admin"])

KNOWN_ADMIN_ROLES = frozenset({"Admin", "operators"})


def _validate_role(role: str) -> None:
    known = set(KNOWN_ADMIN_ROLES)
    admin_group = str(getattr(settings, "cognito_admin_group_name", "") or "").strip()
    if admin_group:
        known.add(admin_group)
    if role not in known:
        raise HTTPException(status_code=400, detail=f"Unknown role '{role}'")


def _to_iso(value: Any) -> str | None:
    if value is None:
        return None
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return str(value)


def _user_item(raw: dict[str, Any], groups: list[str] | None = None) -> UserListItem:
    attrs = {attr["Name"]: attr["Value"] for attr in raw.get("Attributes", [])}
    return UserListItem(
        username=str(raw.get("Username") or raw.get("username") or ""),
        email=attrs.get("email") or raw.get("email"),
        status=str(raw.get("UserStatus") or raw.get("status") or "CONFIRMED"),
        enabled=bool(raw.get("Enabled", raw.get("enabled", True))),
        groups=list(groups if groups is not None else raw.get("Groups") or []),
        created_at=_to_iso(raw.get("UserCreateDate") or raw.get("created_at")),
        last_modified_at=_to_iso(
            raw.get("UserLastModifiedDate") or raw.get("last_modified_at")
        ),
    )


def _group_item(raw: dict[str, Any]) -> GroupListItem:
    return GroupListItem(
        group_name=str(raw.get("GroupName") or raw.get("group_name") or ""),
        description=str(raw.get("Description") or ""),
        precedence=int(raw.get("Precedence", 0) or 0),
        created_at=_to_iso(raw.get("CreationDate") or raw.get("created_at")),
        last_modified_at=_to_iso(
            raw.get("LastModifiedDate") or raw.get("last_modified_at")
        ),
    )


def _upstream_error(exc: Exception, action: str) -> HTTPException:
    logger.error("Cognito admin %s failed: %s", action, exc)
    return HTTPException(
        status_code=502, detail=f"Cognito admin operation failed: {exc}"
    )


@router.get(
    "/users", response_model=UserListResponse, dependencies=[Depends(require_admin)]
)
async def get_users() -> UserListResponse:
    try:
        raw = await list_users()
        users = raw.get("Users", []) if isinstance(raw, dict) else list(raw)
        items = [_user_item(user) for user in users]
        return UserListResponse(items=items, total=len(items))
    except Exception as exc:
        raise _upstream_error(exc, "list users") from exc


@router.post(
    "/users",
    response_model=UserListItem,
    status_code=201,
    dependencies=[Depends(require_admin)],
)
async def post_user(body: CreateUserRequest) -> UserListItem:
    try:
        raw = await create_user(
            body.email, body.temporary_password, body.message_action
        )
        user = raw.get("User", raw) if isinstance(raw, dict) else raw
        username = user.get("Username") or user.get("username") or body.email
        for group in body.groups:
            await add_user_to_group(username, group)
        return _user_item(user, groups=body.groups)
    except Exception as exc:
        raise _upstream_error(exc, "create user") from exc


def _is_user_not_found(exc: Exception) -> bool:
    """Return True when Cognito reports that the target user does not exist."""
    response = getattr(exc, "response", None)
    if isinstance(response, dict):
        code = str(response.get("Error", {}).get("Code", ""))
        if code in {"UserNotFoundException", "ResourceNotFoundException"}:
            return True
    if type(exc).__name__ == "UserNotFoundException":
        return True
    message = str(exc).lower()
    return any(
        token in message
        for token in ("usernotfoundexception", "user not found", "user does not exist")
    )


@router.delete(
    "/users/{username}",
    response_model=DeleteUserResponse,
)
async def remove_user(
    username: str,
    claims: CognitoClaims | None = Depends(require_admin_strict),
) -> DeleteUserResponse:
    if isinstance(claims, CognitoClaims):
        self_identifiers = {
            str(value).strip().lower()
            for value in (claims.email, claims.username, claims.sub)
            if value
        }
        if username.strip().lower() in self_identifiers:
            raise HTTPException(
                status_code=400,
                detail="Cannot delete your own admin account",
            )
    try:
        await delete_user(username)
        return DeleteUserResponse(username=username, deleted=True)
    except Exception as exc:
        if _is_user_not_found(exc):
            logger.warning("Cognito admin delete user not found: %s", exc)
            raise HTTPException(
                status_code=404, detail=f"User '{username}' not found"
            ) from exc
        raise _upstream_error(exc, "delete user") from exc


async def build_roles_response() -> GroupListResponse:
    """Call the Cognito ListGroups wrapper and map groups to the admin role list."""
    try:
        raw = await list_groups()
        groups = raw.get("Groups", []) if isinstance(raw, dict) else list(raw)
        items = [_group_item(group) for group in groups]
        return GroupListResponse(items=items, total=len(items))
    except Exception as exc:
        raise _upstream_error(exc, "list roles") from exc


@router.get(
    "/roles", response_model=GroupListResponse, dependencies=[Depends(require_admin)]
)
async def get_roles() -> GroupListResponse:
    """Return Cognito groups mapped to the admin role list response."""
    return await build_roles_response()


async def add_role(username: str, role: str) -> dict[str, str]:
    _validate_role(role)
    try:
        await add_user_to_group(username, role)
        return {"username": username, "role": role, "action": "add"}
    except Exception as exc:
        raise _upstream_error(exc, "add role") from exc


@router.delete(
    "/users/{username}/roles/{role}", dependencies=[Depends(require_admin_strict)]
)
async def remove_role(
    username: str,
    role: str,
    claims: CognitoClaims | None = Depends(require_admin_strict),
) -> dict[str, str]:
    _validate_role(role)
    if role.lower() in {"admin", "administrator"} and isinstance(claims, CognitoClaims):
        self_identifiers = {
            value for value in (claims.email, claims.username, claims.sub) if value
        }
        if username in self_identifiers:
            raise HTTPException(
                status_code=400,
                detail="Cannot remove the Admin role from your own account",
            )
    try:
        await remove_user_from_group(username, role)
        return {"username": username, "role": role, "action": "remove"}
    except Exception as exc:
        raise _upstream_error(exc, "remove role") from exc
