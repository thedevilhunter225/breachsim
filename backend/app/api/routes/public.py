from __future__ import annotations

import hmac
import json
import logging
from datetime import datetime, timedelta, timezone
from io import BytesIO
from typing import Annotated, Any
from urllib.parse import urlparse

import qrcode
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response, status
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator
from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.core.config import is_production_environment, settings
from app.db.session import get_db
from app.models.entities import Campaign, DeliveryAttempt, Employee, EventLog, LandingToken, Organization, QrAssetToken
from app.models.enums import Channel, ConsentStatus, DeliveryStatus, EmailProviderKind, EmployeeStatus, EventType
from app.schemas.integrations import InboxTestConfirmation
from app.services.campaign_email_test import confirm_inbox_test
from app.services.domains import public_origin
from app.services.events import classify_failure_reasons, create_event, resolve_scenario_for_token
from app.services.public_tokens import parse_public_token, token_secret_matches
from app.services.scoring import recalculate_employee_risk
from app.services.simulation import complete_simulation, load_simulation, record_response
from app.services.training import assign_micro_training
from app.services.training_email import TRAINING_EMAIL_EVENT_TYPE, queue_training_email

router = APIRouter()
MAX_CAMPAIGN_LINK_AGE = timedelta(days=15)
logger = logging.getLogger(__name__)

#: Events a public landing page may report about itself. Delivery, opens and training
#: completion come only from trusted server-side sources.
LANDING_ENTRY_EVENT_TYPES = frozenset({EventType.VISITED_LANDING_PAGE, EventType.CLICKED_LINK, EventType.SCANNED_QR})
#: The employee's answer on a landing page. Only the first answer counts, so a later
#: click cannot overwrite or offset it (for example reporting after choosing to hand
#: over details, or replaying "report" to lower a risk score).
LANDING_DECISION_EVENT_TYPES = frozenset(
    {
        EventType.SUBMITTED_FORM_BOOLEAN,
        EventType.CLICKED_REPORT,
        EventType.MARKED_SPAM,
        EventType.VERIFIED_OUT_OF_BAND,
    }
)


class InboxTestConfirmationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    token: SecretStr


@router.post("/inbox-test/confirm", response_model=InboxTestConfirmation)
def record_inbox_test_confirmation(
    payload: InboxTestConfirmationRequest,
    db: Annotated[Session, Depends(get_db)],
    response: Response,
):
    response.headers["Cache-Control"] = "no-store"
    return InboxTestConfirmation(points=confirm_inbox_test(db, payload.token.get_secret_value()))


class SimulationResponseRequest(BaseModel):
    step_key: str = Field(min_length=1, max_length=64)
    response_key: str = Field(min_length=1, max_length=64)
    elapsed_ms: int = 0


class TrainingEventRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_type: EventType
    metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("metadata")
    @classmethod
    def metadata_must_be_bounded(cls, value: dict[str, Any]) -> dict[str, Any]:
        if len(json.dumps(value, default=str).encode("utf-8")) > 4096:
            raise ValueError("metadata must be 4 KB or smaller")
        # Only a categorical answer can come from a public browser. Ignore legacy
        # source/channel hints and reject all other fields before event persistence.
        # The server resolves the channel and recipient from the opaque token.
        unsupported = set(value) - {"source", "channel", "simulation_choice"}
        if unsupported:
            raise ValueError("metadata contains unsupported fields")
        choice = value.get("simulation_choice")
        if choice is not None and (
            not isinstance(choice, str)
            or choice not in {"would_provide_details", "verify_independently"}
        ):
            raise ValueError("simulation_choice is not supported")
        return {"simulation_choice": choice} if choice is not None else {}


class TrackEventRequest(TrainingEventRequest):
    token: str = Field(min_length=20, max_length=255)


def _as_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _campaign_link_expired(*, created_at: datetime | None, expires_at: datetime | None) -> bool:
    # The persisted expiry of older links may be 30 days. Always enforce the
    # current maximum from issuance, even before those rows are migrated.
    issued_at = _as_utc(created_at)
    if issued_at is None:
        return True
    deadline = issued_at + MAX_CAMPAIGN_LINK_AGE
    configured_expiry = _as_utc(expires_at)
    if configured_expiry is not None:
        deadline = min(deadline, configured_expiry)
    return deadline <= datetime.now(timezone.utc)


def _load_valid_landing_token(db: Session, token: str, *, for_update: bool = False) -> LandingToken:
    query = db.query(LandingToken)
    if for_update:
        # Serialize simultaneous event writes for one recipient link on PostgreSQL.
        query = query.with_for_update()
    parsed = parse_public_token(token)
    if parsed:
        public_id, secret = parsed
        landing_token = query.filter(LandingToken.token_public_id == public_id).first()
        if landing_token and not token_secret_matches(secret, landing_token.token_secret_hash):
            landing_token = None
    else:
        # Compatibility for links issued before the two-part token migration.
        landing_token = query.filter(LandingToken.token == token).first()
    if not landing_token:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Invalid token")
    if landing_token.revoked_at is not None:
        raise HTTPException(status_code=status.HTTP_410_GONE, detail="This training link has been revoked")
    if _campaign_link_expired(created_at=landing_token.created_at, expires_at=landing_token.expires_at):
        raise HTTPException(status_code=status.HTTP_410_GONE, detail="This training link has expired")
    return landing_token


def _validate_expected_host(request: Request, expected_hostname: str | None) -> None:
    if not is_production_environment(settings.environment) or not expected_hostname:
        return
    if not hmac.compare_digest(request.headers.get("X-Azure-FDID", ""), settings.front_door_id or ""):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Invalid token host")
    forwarded = request.headers.get("X-Forwarded-Host", "").split(",", 1)[0].strip()
    requested_host = (forwarded.partition(":")[0] or request.url.hostname or "").casefold().rstrip(".")
    if requested_host != expected_hostname.casefold().rstrip("."):
        # A token copied to the platform API hostname must not bypass a customer's
        # snapshotted custom-domain boundary.
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Invalid token host")


def _validate_landing_host(request: Request, landing_token: LandingToken) -> None:
    _validate_expected_host(request, landing_token.landing_hostname)


def _recorded_decision(db: Session, landing_token: LandingToken) -> EventLog | None:
    return (
        db.query(EventLog)
        .filter(
            EventLog.landing_token_id == landing_token.id,
            EventLog.event_type.in_(LANDING_DECISION_EVENT_TYPES),
        )
        .order_by(EventLog.occurred_at.asc())
        .first()
    )


def _training_redirect(landing_token: LandingToken, token: str, *, entry: str) -> str:
    if is_production_environment(settings.environment) and landing_token.landing_hostname:
        origin = public_origin(landing_token.landing_hostname)
    else:
        origin = settings.frontend_base_url.rstrip("/")
    return f"{origin}/training/{token}?entry={entry}"


def _assessment_attempt(db: Session, token: LandingToken) -> DeliveryAttempt | None:
    workspace = settings.email_qr_assessment_workspace
    if token.landing_type not in {"email", "qr"}:
        return None
    # SMTP verification uses a fixed landing page for every organization.
    verification = DeliveryAttempt.preview_payload["provider"].as_string() == EmailProviderKind.BUSINESS_SMTP.value
    assessment_scope = or_(verification, Organization.slug == workspace) if workspace else verification
    return (
        db.query(DeliveryAttempt)
        .join(Campaign, Campaign.id == DeliveryAttempt.campaign_id)
        .join(Organization, Organization.id == Campaign.organization_id)
        .filter(
            assessment_scope,
            DeliveryAttempt.id == token.delivery_attempt_id,
            Campaign.id == token.campaign_id,
            DeliveryAttempt.employee_id == token.employee_id,
        )
        .first()
    )


def _live_legacy_entry_attempt(db: Session, token: LandingToken, channel: Channel) -> DeliveryAttempt | None:
    if token.token_public_id is not None or token.landing_type != channel.value:
        return None
    return (
        db.query(DeliveryAttempt)
        .join(Campaign, Campaign.id == DeliveryAttempt.campaign_id)
        .join(Employee, Employee.id == DeliveryAttempt.employee_id)
        .filter(
            DeliveryAttempt.id == token.delivery_attempt_id,
            DeliveryAttempt.campaign_id == token.campaign_id,
            DeliveryAttempt.employee_id == token.employee_id,
            DeliveryAttempt.channel == channel,
            DeliveryAttempt.sandbox_mode.is_(False),
            DeliveryAttempt.status == DeliveryStatus.DELIVERED,
            Campaign.channel == channel,
            Campaign.organization_id == Employee.organization_id,
        )
        .first()
    )


def _live_sms_attempt(db: Session, token: LandingToken) -> DeliveryAttempt | None:
    return _live_legacy_entry_attempt(db, token, Channel.SMS)


def _dispatch_queued_training_emails() -> None:
    from app.services.campaign_runs import dispatch_outbox

    try:
        dispatch_outbox(limit=10, event_type=TRAINING_EMAIL_EVENT_TYPE)
    except Exception:
        logger.warning("Training email dispatch deferred to the outbox worker")


def _dispatch_training_in_background(background_tasks: BackgroundTasks | None, queued: bool) -> None:
    if background_tasks is not None and queued:
        background_tasks.add_task(_dispatch_queued_training_emails)


def _record_entry_event(db: Session, landing_token: LandingToken, event_type: EventType) -> bool:
    assessment = _assessment_attempt(db, landing_token)
    if assessment is not None and assessment.sandbox_mode:
        return False
    sms_link = landing_token.landing_type == Channel.SMS.value
    legacy_email_link = _live_legacy_entry_attempt(db, landing_token, Channel.EMAIL) is not None
    if sms_link and _live_sms_attempt(db, landing_token) is None:
        return False
    existing = db.query(EventLog).filter(
        EventLog.landing_token_id == landing_token.id,
        EventLog.event_type == event_type,
    ).first()
    if existing:
        return queue_training_email(db, source_event=existing) is not None
    employee = db.query(Employee).filter(Employee.id == landing_token.employee_id).with_for_update().first()
    if not employee:
        return False
    smtp_verification = assessment is not None and assessment.preview_payload.get("provider") == EmailProviderKind.BUSINESS_SMTP.value
    if smtp_verification or sms_link or legacy_email_link:
        organization = db.get(Organization, employee.organization_id)
        if (
            employee.status != EmployeeStatus.ACTIVE or employee.consent_status != ConsentStatus.CONSENTED
            or not organization or organization.suspended_at
        ):
            return False
    scenario = resolve_scenario_for_token(db, landing_token)
    event_metadata = {"source": "server_redirect"}
    if smtp_verification:
        event_metadata["exercise_type"] = "delivery_verification"
    elif sms_link or legacy_email_link:
        event_metadata["exercise_type"] = "link_assessment"
    event = create_event(
        db,
        organization_id=employee.organization_id,
        employee_id=employee.id,
        campaign_id=landing_token.campaign_id,
        delivery_attempt_id=landing_token.delivery_attempt_id,
        landing_token_id=landing_token.id,
        event_type=event_type,
        channel=scenario.channel if scenario else (
            Channel(landing_token.landing_type)
            if landing_token.landing_type in {Channel.EMAIL.value, Channel.SMS.value, Channel.QR.value} else None
        ),
        metadata=event_metadata,
    )
    reason_codes = classify_failure_reasons(event_type, scenario)
    if assessment is None and not (sms_link or legacy_email_link) and event_type in {EventType.CLICKED_LINK, EventType.SCANNED_QR}:
        assign_micro_training(
            db,
            employee=employee,
            campaign_id=landing_token.campaign_id,
            source_event=event,
            channel=scenario.channel.value if scenario else landing_token.landing_type,
            reason_codes=reason_codes,
        )
    if event_type == EventType.SCANNED_QR:
        landing_token.first_scanned_at = landing_token.first_scanned_at or datetime.now(timezone.utc)
    recalculate_employee_risk(db, employee)
    return queue_training_email(db, source_event=event) is not None


@router.get("/qr-assets/{token}.png", include_in_schema=False)
def get_qr_asset(token: str, request: Request, db: Annotated[Session, Depends(get_db)]) -> Response:
    parsed = parse_public_token(token)
    if not parsed:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Invalid QR asset")
    public_id, secret = parsed
    asset = db.query(QrAssetToken).filter(QrAssetToken.public_id == public_id).first()
    if not asset or not token_secret_matches(secret, asset.secret_hash):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Invalid QR asset")
    if asset.revoked_at is not None or _campaign_link_expired(created_at=asset.created_at, expires_at=asset.expires_at):
        raise HTTPException(status_code=status.HTTP_410_GONE, detail="QR asset has expired")
    _validate_expected_host(request, urlparse(asset.qr_payload_ciphertext).hostname)

    qr = qrcode.QRCode(
        version=None,
        error_correction=qrcode.constants.ERROR_CORRECT_Q,
        box_size=10,
        border=4,
    )
    qr.add_data(asset.qr_payload_ciphertext)
    qr.make(fit=True)
    image = qr.make_image(fill_color="black", back_color="white")
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    return Response(
        content=buffer.getvalue(),
        media_type="image/png",
        headers={
            "Cache-Control": "public, max-age=86400, immutable",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/q/{token}", include_in_schema=False)
def open_qr_link(token: str, request: Request, db: Annotated[Session, Depends(get_db)], background_tasks: BackgroundTasks = None):
    landing_token = _load_valid_landing_token(db, token, for_update=True)
    _validate_landing_host(request, landing_token)
    if landing_token.landing_type != "qr":
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Invalid QR link")
    queued = _record_entry_event(db, landing_token, EventType.SCANNED_QR)
    db.commit()
    _dispatch_training_in_background(background_tasks, queued)
    return RedirectResponse(_training_redirect(landing_token, token, entry="qr"), status_code=302)


@router.get("/l/{token}", include_in_schema=False)
def open_email_link(token: str, request: Request, db: Annotated[Session, Depends(get_db)], background_tasks: BackgroundTasks = None):
    landing_token = _load_valid_landing_token(db, token, for_update=True)
    _validate_landing_host(request, landing_token)
    if landing_token.landing_type != "email":
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Invalid email link")
    queued = _record_entry_event(db, landing_token, EventType.CLICKED_LINK)
    db.commit()
    _dispatch_training_in_background(background_tasks, queued)
    return RedirectResponse(_training_redirect(landing_token, token, entry="email"), status_code=302)


@router.get("/s/{token}", include_in_schema=False)
def open_sms_link(token: str, request: Request, db: Annotated[Session, Depends(get_db)], background_tasks: BackgroundTasks = None):
    landing_token = _load_valid_landing_token(db, token, for_update=True)
    _validate_landing_host(request, landing_token)
    if _live_sms_attempt(db, landing_token) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Invalid SMS link")
    queued = _record_entry_event(db, landing_token, EventType.CLICKED_LINK)
    db.commit()
    _dispatch_training_in_background(background_tasks, queued)
    return RedirectResponse(_training_redirect(landing_token, token, entry="sms"), status_code=302)


@router.get("/training/{token}")
def get_training_page(token: str, request: Request, db: Annotated[Session, Depends(get_db)]):
    landing_token = _load_valid_landing_token(db, token)
    _validate_landing_host(request, landing_token)
    assessment = _assessment_attempt(db, landing_token)
    if assessment is not None:
        # Older messages open the page directly. Reuse the validated entry
        # redirect without treating a read of this API as a recipient click.
        entry_path = None
        if not assessment.sandbox_mode and not landing_token.token_public_id:
            route = "q" if landing_token.landing_type == "qr" else "l"
            entry_path = f"/{route}/{token}"
        return {
            "assessment_only": True,
            "sandbox_preview": assessment.sandbox_mode,
            "landing_type": landing_token.landing_type,
            "assessment_entry_path": entry_path,
        }
    delivery_attempt = db.query(DeliveryAttempt).filter(DeliveryAttempt.id == landing_token.delivery_attempt_id).first()
    campaign = db.query(Campaign).filter(Campaign.id == landing_token.campaign_id).first()
    scenario = resolve_scenario_for_token(db, landing_token)
    latest_version = None
    if scenario and scenario.versions:
        latest_version = max(scenario.versions, key=lambda version: version.version_number)

    return {
        "token": token,
        "landing_type": landing_token.landing_type,
        "entry_redirect_path": (
            f"/s/{token}" if _live_sms_attempt(db, landing_token) is not None
            else f"/l/{token}" if _live_legacy_entry_attempt(db, landing_token, Channel.EMAIL) is not None
            else None
        ),
        "campaign_id": str(landing_token.campaign_id),
        "training_banner": "Training simulation. No real credentials are stored.",
        "campaign_name": campaign.name if campaign else None,
        "scenario": {
            "title": scenario.title if scenario else None,
            "channel": scenario.channel.value if scenario else landing_token.landing_type,
            "theme": scenario.theme if scenario else None,
            "difficulty_level": scenario.difficulty_level.value if scenario else None,
            "subject": latest_version.subject if latest_version else None,
            "body_copy": latest_version.body_copy if latest_version else None,
            "cta_text": latest_version.cta_text if latest_version else None,
            "landing_page_copy": latest_version.landing_page_copy if latest_version else None,
            "triggers": latest_version.detected_persuasion_triggers if latest_version else [],
        },
        "preview_payload": delivery_attempt.preview_payload if delivery_attempt else {},
        "recorded_decision": _decision_payload(_recorded_decision(db, landing_token)),
    }


def _decision_payload(event: EventLog | None) -> dict[str, str] | None:
    if event is None:
        return None
    occurred_at = event.occurred_at
    if occurred_at.tzinfo is None:
        # SQLite returns naive values; they are stored in UTC. Without an offset a browser
        # would read the time as local and show the wrong hour.
        occurred_at = occurred_at.replace(tzinfo=timezone.utc)
    return {"event_type": event.event_type.value, "occurred_at": occurred_at.isoformat()}


@router.post("/training/{token}/events")
def track_training_event(
    token: str,
    payload: TrainingEventRequest,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    background_tasks: BackgroundTasks = None,
):
    landing_token = _load_valid_landing_token(db, token, for_update=True)
    _validate_landing_host(request, landing_token)
    event_type = payload.event_type
    if event_type not in LANDING_ENTRY_EVENT_TYPES | LANDING_DECISION_EVENT_TYPES:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="This event is recorded only by a trusted server-side source",
        )
    if _assessment_attempt(db, landing_token) is not None:
        # Only the server entry redirect records an assessment. An old browser
        # tab or sandbox preview must never add a second risk signal or a lesson.
        return {"recorded": False, "assignment_id": None, "reason_codes": []}
    if event_type in LANDING_ENTRY_EVENT_TYPES:
        existing = (
            db.query(EventLog)
            .filter(EventLog.landing_token_id == landing_token.id, EventLog.event_type == event_type)
            .first()
        )
        if existing:
            # Reloading the page must not inflate visit, click or scan counts. For two-part
            # tokens the /l and /q redirects already recorded the click or scan.
            queued = queue_training_email(db, source_event=existing) is not None
            db.commit()
            _dispatch_training_in_background(background_tasks, queued)
            return {"event_id": str(existing.id), "assignment_id": None, "reason_codes": [], "duplicate": True}
        server_entry = (
            landing_token.token_public_id
            or _live_sms_attempt(db, landing_token) is not None
            or _live_legacy_entry_attempt(db, landing_token, Channel.EMAIL) is not None
        )
        if server_entry and event_type in {EventType.CLICKED_LINK, EventType.SCANNED_QR}:
            # Without the server-side record the browser's claim cannot be trusted.
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="This event is recorded only by a trusted server-side source",
            )
    else:
        recorded = _recorded_decision(db, landing_token)
        if recorded:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "message": "A response has already been recorded for this link.",
                    "recorded_decision": _decision_payload(recorded),
                },
            )
    employee = db.query(Employee).filter(Employee.id == landing_token.employee_id).with_for_update().first()
    scenario = resolve_scenario_for_token(db, landing_token)
    event = create_event(
        db,
        organization_id=employee.organization_id,
        employee_id=employee.id,
        campaign_id=landing_token.campaign_id,
        delivery_attempt_id=landing_token.delivery_attempt_id,
        landing_token_id=landing_token.id,
        event_type=event_type,
        channel=scenario.channel if scenario else None,
        metadata=payload.metadata,
    )
    reason_codes = classify_failure_reasons(event_type, scenario)
    assignment_id = None
    if event_type in {EventType.CLICKED_LINK, EventType.SCANNED_QR, EventType.SUBMITTED_FORM_BOOLEAN}:
        assignment = assign_micro_training(
            db,
            employee=employee,
            campaign_id=landing_token.campaign_id,
            source_event=event,
            channel=scenario.channel.value if scenario else landing_token.landing_type,
            reason_codes=reason_codes,
        )
        assignment_id = assignment.id
    recalculate_employee_risk(db, employee)
    queued = queue_training_email(db, source_event=event) is not None
    db.commit()
    _dispatch_training_in_background(background_tasks, queued)
    return {
        "event_id": str(event.id),
        "assignment_id": str(assignment_id) if assignment_id else None,
        "reason_codes": reason_codes,
        "risk_score": employee.risk_score,
    }


@router.post("/events/track")
def track_event(payload: TrackEventRequest, request: Request, db: Annotated[Session, Depends(get_db)], background_tasks: BackgroundTasks = None):
    return track_training_event(payload.token, payload, request, db, background_tasks)


@router.get("/simulation/{token}")
def get_simulation(token: str, request: Request, db: Annotated[Session, Depends(get_db)]):
    """Framing plus the single step the employee is currently on."""
    _validate_landing_host(request, _load_valid_landing_token(db, token))
    return load_simulation(db, token)


@router.post("/simulation/{token}/respond")
def post_simulation_response(
    token: str,
    payload: SimulationResponseRequest,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
):
    _validate_landing_host(request, _load_valid_landing_token(db, token))
    return record_response(
        db,
        token=token,
        step_key=payload.step_key,
        response_key=payload.response_key,
        elapsed_ms=payload.elapsed_ms,
    )


@router.post("/simulation/{token}/complete")
def post_simulation_complete(token: str, request: Request, db: Annotated[Session, Depends(get_db)]):
    _validate_landing_host(request, _load_valid_landing_token(db, token))
    return complete_simulation(db, token)
