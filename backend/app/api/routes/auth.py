from __future__ import annotations

from datetime import datetime, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy import or_, update
from sqlalchemy.orm import Session

from app.api.deps import AuthenticatedSession, get_authenticated_session, get_current_user
from app.core.config import privileged_mfa_required
from app.core.security import verify_password
from app.db.session import get_db
from app.models.entities import AuthSession, User
from app.models.enums import UserRole
from app.schemas.auth import LoginRequest, MfaEnrollRequest, MfaEnrollResponse, MfaSetupRequest, TokenResponse
from app.services.audit import audit_log
from app.services.auth import authenticate_user, create_user_session, serialize_user
from app.services.mfa import issue_mfa_material, provisioning_qr_data_url, verify_mfa_code, verify_totp_code
from app.services.session_cookies import clear_session_cookies, set_session_cookies

router = APIRouter()

#: Roles whose sign-in must use MFA wherever ``privileged_mfa_required()`` holds.
PRIVILEGED_ROLES = frozenset({UserRole.ADMIN, UserRole.PLATFORM_OPERATOR})
#: Sent with the 403 when such an account has not finished MFA setup. The console reads
#: the code and offers the setup step instead of leaving the operator at a dead end.
MFA_SETUP_REQUIRED = {"code": "mfa_setup_required", "message": "MFA enrollment is required for this account"}


def _must_enroll_mfa(user: User) -> bool:
    """A privileged account without MFA, on an instance that requires it."""
    if user.mfa_enabled or not privileged_mfa_required():
        return False
    return bool({link.role.name for link in user.roles} & PRIVILEGED_ROLES)


def _requests_bearer(request: Request) -> bool:
    return request.headers.get("X-BreachSim-API-Client") == "bearer"


def _session_response(user: User, *, expires_at: datetime, access_token: str | None = None) -> TokenResponse:
    return TokenResponse(
        access_token=access_token,
        access_token_expires_in_seconds=max(0, int((expires_at - datetime.now(timezone.utc)).total_seconds())),
        user=serialize_user(user),
    )


@router.post("/login", response_model=TokenResponse)
def login(
    payload: LoginRequest,
    request: Request,
    response: Response,
    db: Annotated[Session, Depends(get_db)],
) -> TokenResponse:
    user = authenticate_user(db, payload.email, payload.password)
    if not user:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid credentials")
    if _must_enroll_mfa(user):
        # A secret issued by /auth/mfa/setup stays pending until the authenticator proves
        # it works here, so an abandoned or mistyped setup can never lock the account out.
        confirmed = bool(
            user.mfa_secret and payload.mfa_code and verify_totp_code(user.mfa_secret, payload.mfa_code)
        )
        if not confirmed:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=MFA_SETUP_REQUIRED)
        user.mfa_enabled = True
        audit_log(
            db,
            organization_id=user.organization_id,
            user_id=user.id,
            action="user.mfa_enabled",
            resource_type="user",
            resource_id=str(user.id),
        )
    elif user.mfa_enabled and (not payload.mfa_code or not verify_mfa_code(user, payload.mfa_code)):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="A valid MFA code is required")
    api_bearer = _requests_bearer(request)
    session = create_user_session(db, user, api_bearer=api_bearer)
    set_session_cookies(response, session)
    return _session_response(
        user,
        expires_at=session.access_token_expires_at,
        access_token=session.access_token if api_bearer else None,
    )


@router.post("/mfa/setup", response_model=MfaEnrollResponse)
def begin_required_mfa_setup(
    payload: MfaSetupRequest,
    db: Annotated[Session, Depends(get_db)],
) -> MfaEnrollResponse:
    """Issue MFA material to an account that must use MFA but has not enrolled yet.

    There is no session at this point, so the password is the proof of identity, exactly
    as it is for sign-in, and the route shares the sign-in rate limit. Nothing is switched
    on here: the secret stays pending until /auth/login receives a valid code from it.
    Calling it again replaces a pending secret, which is how an interrupted setup restarts.
    """
    user = authenticate_user(db, payload.email, payload.password)
    if not user:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid credentials")
    if not _must_enroll_mfa(user):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="MFA setup is not available for this account")
    secret, provisioning_uri, recovery_codes, recovery_hashes = issue_mfa_material(user.email)
    user.mfa_secret = secret
    user.mfa_recovery_hashes = recovery_hashes
    db.commit()
    return MfaEnrollResponse(
        secret=secret,
        provisioning_uri=provisioning_uri,
        recovery_codes=recovery_codes,
        qr_image_data_url=provisioning_qr_data_url(provisioning_uri),
    )


@router.post("/mfa/enroll", response_model=MfaEnrollResponse)
def enroll_mfa(
    payload: MfaEnrollRequest,
    db: Annotated[Session, Depends(get_db)],
    user=Depends(get_current_user),
):
    if not verify_password(payload.password, user.password_hash):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Current password is incorrect")
    secret, provisioning_uri, recovery_codes, recovery_hashes = issue_mfa_material(user.email)
    user.mfa_secret = secret
    user.mfa_recovery_hashes = recovery_hashes
    user.mfa_enabled = True
    db.commit()
    return MfaEnrollResponse(
        secret=secret,
        provisioning_uri=provisioning_uri,
        recovery_codes=recovery_codes,
        qr_image_data_url=provisioning_qr_data_url(provisioning_uri),
    )


@router.get("/me", response_model=TokenResponse)
def me(
    request: Request,
    auth: Annotated[AuthenticatedSession, Depends(get_authenticated_session)],
) -> TokenResponse:
    return _session_response(
        auth.user,
        expires_at=auth.token_expires_at,
        access_token=auth.token if auth.api_bearer and auth.via_bearer and _requests_bearer(request) else None,
    )


@router.post("/activity", status_code=status.HTTP_204_NO_CONTENT)
def record_activity(_user=Depends(get_current_user)) -> Response:
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/refresh", response_model=TokenResponse)
def refresh_session(
    request: Request,
    response: Response,
    db: Annotated[Session, Depends(get_db)],
    auth: Annotated[AuthenticatedSession, Depends(get_authenticated_session)],
) -> TokenResponse:
    # Atomically claim only the session this token authenticated. Returning the
    # updated row also preserves the latest genuine activity if requests overlapped.
    now = datetime.now(timezone.utc)
    previous = db.execute(
        update(AuthSession)
        .where(
            AuthSession.id == auth.session.id,
            AuthSession.revoked_at.is_(None),
            AuthSession.expires_at > now,
            or_(AuthSession.idle_expires_at.is_(None), AuthSession.idle_expires_at > now),
        )
        .values(revoked_at=now)
        .returning(AuthSession)
        .execution_options(populate_existing=True, synchronize_session=False)
    ).scalar_one_or_none()
    if previous is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Session is no longer active")
    session = create_user_session(
        db,
        auth.user,
        auth_method=previous.auth_method,
        api_bearer=auth.api_bearer,
        previous_session=previous,
        # Browser mutations already proved this token; avoid changing it while
        # another tab may be submitting a CSRF-protected request.
        csrf_token=None if auth.via_bearer else request.headers.get("X-CSRF-Token"),
    )
    set_session_cookies(response, session)
    return _session_response(
        auth.user,
        expires_at=session.access_token_expires_at,
        access_token=session.access_token if auth.api_bearer and auth.via_bearer and _requests_bearer(request) else None,
    )


@router.post("/logout")
def logout(
    response: Response,
    db: Annotated[Session, Depends(get_db)],
    auth: Annotated[AuthenticatedSession, Depends(get_authenticated_session)],
) -> dict[str, str]:
    if auth.session.revoked_at is None:
        auth.session.revoked_at = datetime.now(timezone.utc)
        db.commit()
    clear_session_cookies(response)
    return {"status": "ok"}
