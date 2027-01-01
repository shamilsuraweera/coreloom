"""Authentication model, Argon2 password hashing, signed sessions, and AuthService."""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from pwdlib import PasswordHash
from sqlalchemy import Boolean, ForeignKey, String, select
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column, relationship

from core.config import Settings, get_settings
from core.database.postgres import Base, TimestampMixin, UUID7PrimaryKeyMixin
from core.rbac import Role, user_roles

_password_hash = PasswordHash.recommended()


class User(UUID7PrimaryKeyMixin, TimestampMixin, Base):
    """Local Coreloom user account scoped to a tenant."""

    __tablename__ = "core_users"

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("core_tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    email: Mapped[str] = mapped_column(String(255), unique=True, nullable=False, index=True)
    full_name: Mapped[str] = mapped_column(String(160), nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    is_superuser: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    roles: Mapped[list[Role]] = relationship(secondary=user_roles, lazy="selectin")

    @property
    def permission_codes(self) -> frozenset[str]:
        """Flattened set of permission codes granted across all assigned roles."""
        return frozenset(perm.code for role in self.roles for perm in role.permissions)


@dataclass(frozen=True, slots=True)
class AuthenticatedUser:
    """Lightweight session snapshot stored in cookies / NiceGUI user storage."""

    user_id: uuid.UUID
    tenant_id: uuid.UUID
    email: str
    full_name: str
    is_superuser: bool
    permissions: frozenset[str]


def hash_password(plain_password: str) -> str:
    """Hash a plaintext password using Argon2id."""
    return _password_hash.hash(plain_password)


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """Verify a plaintext password against a stored Argon2id hash."""
    return _password_hash.verify(plain_password, hashed_password)


def _serializer(settings: Settings | None = None) -> URLSafeTimedSerializer:
    cfg = settings or get_settings()
    return URLSafeTimedSerializer(cfg.secret_key, salt="coreloom-session-v1")


def create_session_token(
    user_id: uuid.UUID,
    tenant_id: uuid.UUID,
    *,
    settings: Settings | None = None,
) -> str:
    """Create a cryptographically signed session token."""
    return _serializer(settings).dumps({"uid": str(user_id), "tid": str(tenant_id)})


def verify_session_token(
    token: str,
    *,
    settings: Settings | None = None,
) -> tuple[uuid.UUID, uuid.UUID] | None:
    """Validate a signed session token and return `(user_id, tenant_id)` or `None`."""
    cfg = settings or get_settings()
    try:
        data = _serializer(cfg).loads(token, max_age=cfg.session_max_age_seconds)
        return uuid.UUID(data["uid"]), uuid.UUID(data["tid"])
    except BadSignature, SignatureExpired, KeyError, ValueError, TypeError:
        return None


def to_authenticated_user(user: User) -> AuthenticatedUser:
    """Convert a loaded `User` ORM instance into an immutable session DTO."""
    return AuthenticatedUser(
        user_id=user.id,
        tenant_id=user.tenant_id,
        email=user.email,
        full_name=user.full_name,
        is_superuser=user.is_superuser,
        permissions=user.permission_codes,
    )


class AuthService:
    """Core authentication operations backed by PostgreSQL."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_user_by_id(self, user_id: uuid.UUID) -> User | None:
        result = await self._session.execute(select(User).where(User.id == user_id))
        return result.scalar_one_or_none()

    async def get_user_by_email(self, email: str) -> User | None:
        normalized = email.strip().lower()
        result = await self._session.execute(select(User).where(User.email == normalized))
        return result.scalar_one_or_none()

    async def authenticate(self, email: str, password: str) -> User | None:
        """Verify user credentials and active status."""
        user = await self.get_user_by_email(email)
        if user is None or not user.is_active:
            return None
        if not verify_password(password, user.password_hash):
            return None
        return user

    async def create_user(
        self,
        *,
        tenant_id: uuid.UUID,
        email: str,
        full_name: str,
        password: str,
        is_superuser: bool = False,
        roles: list[Role] | None = None,
    ) -> User:
        """Create and persist a new user with an Argon2-hashed password."""
        user = User(
            tenant_id=tenant_id,
            email=email.strip().lower(),
            full_name=full_name.strip(),
            password_hash=hash_password(password),
            is_active=True,
            is_superuser=is_superuser,
            roles=list(roles or []),
        )
        self._session.add(user)
        await self._session.flush()
        return user
