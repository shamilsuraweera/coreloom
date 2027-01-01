"""Reusable FastAPI authentication and RBAC dependencies shared by core and modules."""

from __future__ import annotations

from collections.abc import Callable
from typing import Annotated

from fastapi import Depends, HTTPException, Request, status

from core.auth import AuthenticatedUser, AuthService, to_authenticated_user, verify_session_token
from core.database import get_postgres_manager
from core.rbac import has_permission

SESSION_COOKIE_NAME = "coreloom_session"


async def get_current_api_user(request: Request) -> AuthenticatedUser:
    """Validate the signed session cookie or Bearer token and return the active user."""
    token = request.cookies.get(SESSION_COOKIE_NAME)
    if not token:
        auth_header = request.headers.get("Authorization", "")
        if auth_header.startswith("Bearer "):
            token = auth_header.removeprefix("Bearer ").strip()
    if not token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Not authenticated")

    verified = verify_session_token(token)
    if verified is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid session")

    user_id, _tenant_id = verified
    pg = get_postgres_manager()
    async with pg.session() as session:
        user = await AuthService(session).get_user_by_id(user_id)
        if user is None or not user.is_active:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Inactive user")
        return to_authenticated_user(user)


CurrentUser = Annotated[AuthenticatedUser, Depends(get_current_api_user)]


def require_api_permission(permission_code: str) -> Callable[..., AuthenticatedUser]:
    """Return a FastAPI dependency enforcing a `module:resource:action` permission."""

    async def _dependency(user: CurrentUser) -> AuthenticatedUser:
        if not has_permission(
            user.permissions,
            permission_code,
            is_superuser=user.is_superuser,
        ):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Missing permission: {permission_code}",
            )
        return user

    return _dependency
