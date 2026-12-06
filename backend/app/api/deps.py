from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import or_, update
from sqlalchemy.orm import Session, selectinload

from app.core.config import settings
from app.core.security import decode_access_token
from app.db.session import get_db
from app.models.entities import AuthSession, Organization, User, UserRoleLink
from app.models.enums import UserRole
from app.services.public_tokens import token_secret_matches

bearer_scheme = HTTPBearer(auto_error=False)


def as_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


@dataclass(frozen=True)
class AuthenticatedSession:
    user: User
    session: AuthSession
    token: str
    token_expires_at: datetime
    via_bearer: bool
    api_bearer: bool


def get_authenticated_session(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
    db: Annotated[Session, Depends(get_db)],
) -> AuthenticatedSession:
    bearer_token = credentials.credentials if credentials else None
    cookie_token = request.cookies.get(settings.session_cookie_name)
    token = bearer_token or cookie_token
    if not token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentication required")

    try:
        payload = decode_access_token(token)
        user_id = uuid.UUID(payload["sub"])
        token_expires_at = datetime.fromtimestamp(payload["exp"], timezone.utc)
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token") from exc

    transport = payload.get("session_transport")
    if bearer_token and transport == "cookie":
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="This session requires its browser cookie")
    session = db.query(AuthSession).filter(AuthSession.token_jti == payload["jti"]).first()
    if not session or session.user_id != user_id or session.revoked_at is not None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Session is no longer active")
    now = datetime.now(timezone.utc)
    if as_utc(session.expires_at) <= now:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Session has expired")
    idle_expires_at = session.idle_expires_at
    if idle_expires_at is not None and as_utc(idle_expires_at) <= now:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Session has been idle too long")

    if cookie_token and not bearer_token and request.method.upper() not in {"GET", "HEAD", "OPTIONS"}:
        csrf_token = request.headers.get("X-CSRF-Token")
        if not csrf_token or not token_secret_matches(csrf_token, session.csrf_token_hash):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="CSRF validation failed")

    user = (
        db.query(User)
        .options(selectinload(User.roles).selectinload(UserRoleLink.role))
        .filter(User.id == user_id, User.is_active.is_(True))
        .first()
    )
    if not user:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid user")
    organization = db.query(Organization).filter(Organization.id == user.organization_id).first()
    if not organization or organization.suspended_at is not None:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Organization is suspended")
    return AuthenticatedSession(
        user=user,
        session=session,
        token=token,
        token_expires_at=token_expires_at,
        via_bearer=bool(bearer_token),
        api_bearer=transport == "bearer" or (transport is None and bool(bearer_token)),
    )


def get_current_user(
    auth: Annotated[AuthenticatedSession, Depends(get_authenticated_session)],
    db: Annotated[Session, Depends(get_db)],
) -> User:
    now = datetime.now(timezone.utc)
    idle_window = timedelta(minutes=settings.session_idle_minutes)
    threshold = now - min(timedelta(seconds=60), idle_window / 2)
    last_seen_at = auth.session.last_seen_at
    if last_seen_at is None or as_utc(last_seen_at) <= threshold:
        # Most reads never commit their request session. Commit only the activity
        # update in a separate transaction, keeping the caller's unit of work intact.
        with Session(bind=db.get_bind()) as activity_db:
            activity_db.execute(
                update(AuthSession)
                .where(
                    AuthSession.id == auth.session.id,
                    AuthSession.revoked_at.is_(None),
                    AuthSession.expires_at > now,
                    or_(AuthSession.idle_expires_at.is_(None), AuthSession.idle_expires_at > now),
                    or_(AuthSession.last_seen_at.is_(None), AuthSession.last_seen_at <= threshold),
                )
                .values(
                    last_seen_at=now,
                    idle_expires_at=min(now + idle_window, as_utc(auth.session.expires_at)),
                )
                .execution_options(synchronize_session=False)
            )
            activity_db.commit()
    return auth.user


def get_role_names(user: User) -> list[str]:
    return [link.role.name.value for link in user.roles]


def require_roles(*roles: UserRole) -> Callable[[User], User]:
    def dependency(user: Annotated[User, Depends(get_current_user)]) -> User:
        role_names = set(get_role_names(user))
        if not role_names.intersection({role.value for role in roles}):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Insufficient permissions")
        return user

    return dependency


#: Console roles that work with a tenant's campaign data. A signed-in employee, a
#: standalone named-report viewer or a platform operator also holds a session, but none
#: of them may read the directory, simulation content or other people's exercise links.
OPERATOR_ROLES = (UserRole.ADMIN, UserRole.CAMPAIGN_MANAGER, UserRole.AUDITOR)
#: Roles that launch campaigns and therefore handle the per-employee exercise links.
LAUNCH_ROLES = (UserRole.ADMIN, UserRole.CAMPAIGN_MANAGER)

require_operator = require_roles(*OPERATOR_ROLES)


def has_any_role(user: User, roles: tuple[UserRole, ...]) -> bool:
    return bool(set(get_role_names(user)).intersection({role.value for role in roles}))


def is_platform_operator(user: User) -> bool:
    return has_any_role(user, (UserRole.PLATFORM_OPERATOR,))
