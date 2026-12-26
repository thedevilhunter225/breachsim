from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Response, status
from sqlalchemy.orm import Session, selectinload

from app.api.deps import LAUNCH_ROLES, has_any_role, require_operator, require_roles
from app.core.config import is_production_environment, settings
from app.db.session import get_db
from app.models.entities import (
    Campaign,
    CampaignRun,
    CampaignScenario,
    CampaignTarget,
    DeliveryAttempt,
    EmailConnection,
    Employee,
    LandingToken,
    Scenario,
)
from app.models.enums import CampaignRunStatus, CampaignStatus, Channel, EmailProviderKind, UserRole
from app.schemas.campaigns import (
    CampaignContentPreviewRead,
    CampaignCreate,
    CampaignRead,
    CampaignUpdate,
    DeliveryAttemptRead,
)
from app.schemas.enterprise import CampaignRunCreate, CampaignRunRead
from app.schemas.integrations import CampaignEmailTestPreview, CampaignEmailTestRead, CampaignEmailTestResult
from app.services.audit import audit_log
from app.services.campaign_email_test import (
    latest_inbox_test_result,
    preview_campaign_email_test,
    send_campaign_email_test,
)
from app.services.campaign_preview import preview_campaign_content
from app.services.campaign_runs import (
    create_campaign_run,
    dispatch_outbox,
    retry_failed_attempts,
    update_run_state,
)
from app.services.deletion import delete_campaign
from app.services.delivery import (
    deliver_campaign,
    deliver_campaign_email,
    launch_campaign_sandbox,
    without_exercise_links,
)

router = APIRouter()


def serialize_attempt(attempt: DeliveryAttempt, link_expires_at=None, *, include_links: bool = True) -> DeliveryAttemptRead:
    return DeliveryAttemptRead(
        id=str(attempt.id),
        campaign_id=str(attempt.campaign_id),
        employee_id=str(attempt.employee_id),
        channel=attempt.channel,
        status=attempt.status,
        sandbox_mode=attempt.sandbox_mode,
        preview_payload=attempt.preview_payload if include_links else without_exercise_links(attempt.preview_payload),
        delivered_at=attempt.delivered_at,
        campaign_run_id=str(attempt.campaign_run_id) if attempt.campaign_run_id else None,
        provider_message_id=attempt.provider_message_id,
        retry_count=attempt.retry_count,
        next_attempt_at=attempt.next_attempt_at,
        last_error_code=attempt.last_error_code,
        link_expires_at=link_expires_at,
    )


def serialize_attempts(
    db: Session, attempts: list[DeliveryAttempt], *, include_links: bool = True
) -> list[DeliveryAttemptRead]:
    """Serialize attempts with their link expiry, loaded in one query.

    ``include_links`` is false for read-only roles: an exercise link lets its holder
    answer, or opt out, as that employee, so only the roles that launch campaigns get it.
    """
    ids = [attempt.id for attempt in attempts]
    expiry = (
        dict(
            db.query(LandingToken.delivery_attempt_id, LandingToken.expires_at)
            .filter(LandingToken.delivery_attempt_id.in_(ids))
            .all()
        )
        if ids
        else {}
    )
    return [serialize_attempt(attempt, expiry.get(attempt.id), include_links=include_links) for attempt in attempts]


def serialize_campaign(campaign: Campaign) -> CampaignRead:
    return CampaignRead(
        id=str(campaign.id),
        name=campaign.name,
        description=campaign.description,
        channel=campaign.channel,
        campaign_type=campaign.campaign_type,
        status=campaign.status,
        schedule_at=campaign.schedule_at,
        throttling_per_hour=campaign.throttling_per_hour,
        requires_second_approval=campaign.requires_second_approval,
        sandbox_mode=campaign.sandbox_mode,
        learning_objective=campaign.learning_objective,
        target_filters=campaign.target_filters,
        target_count=len(campaign.targets),
        scenario_count=len(campaign.scenario_links),
        landing_domain_id=campaign.landing_domain_id,
        email_connection_id=campaign.email_connection_id,
        approved_by_user_id=campaign.approved_by_user_id,
        second_approved_by_user_id=campaign.second_approved_by_user_id,
    )


@router.get("/campaigns", response_model=list[CampaignRead])
def list_campaigns(db: Annotated[Session, Depends(get_db)], user=Depends(require_operator)):
    campaigns = (
        db.query(Campaign)
        .options(selectinload(Campaign.targets), selectinload(Campaign.scenario_links))
        .filter(Campaign.organization_id == user.organization_id)
        .order_by(Campaign.created_at.desc())
        .all()
    )
    return [serialize_campaign(campaign) for campaign in campaigns]


@router.post("/campaigns", response_model=CampaignRead, status_code=status.HTTP_201_CREATED)
def create_campaign(
    payload: CampaignCreate,
    db: Annotated[Session, Depends(get_db)],
    user=Depends(require_roles(UserRole.ADMIN, UserRole.CAMPAIGN_MANAGER)),
):
    campaign = Campaign(
        organization_id=user.organization_id,
        created_by_user_id=user.id,
        name=payload.name,
        description=payload.description,
        channel=payload.channel,
        campaign_type=payload.campaign_type,
        schedule_at=payload.schedule_at,
        throttling_per_hour=payload.throttling_per_hour,
        requires_second_approval=False,
        sandbox_mode=payload.sandbox_mode,
        learning_objective=payload.learning_objective,
        target_filters=payload.target_filters,
        landing_domain_id=payload.landing_domain_id,
        email_connection_id=payload.email_connection_id,
        status=CampaignStatus.DRAFT,
    )
    db.add(campaign)
    db.flush()

    for employee_id in payload.target_employee_ids:
        employee = db.query(Employee).filter(Employee.id == employee_id, Employee.organization_id == user.organization_id).first()
        if employee:
            db.add(CampaignTarget(campaign_id=campaign.id, employee_id=employee.id, target_group_label="manual"))

    for scenario_id in payload.scenario_ids:
        scenario = db.query(Scenario).filter(Scenario.id == scenario_id, Scenario.organization_id == user.organization_id).first()
        if scenario:
            db.add(CampaignScenario(campaign_id=campaign.id, scenario_id=scenario.id))

    audit_log(db, organization_id=user.organization_id, user_id=user.id, action="campaign.create", resource_type="campaign", resource_id=str(campaign.id), details=payload.model_dump(mode="json"))
    db.commit()
    db.refresh(campaign)
    campaign = db.query(Campaign).options(selectinload(Campaign.targets), selectinload(Campaign.scenario_links)).filter(Campaign.id == campaign.id).first()
    return serialize_campaign(campaign)


@router.get("/campaigns/{campaign_id}", response_model=CampaignRead)
def get_campaign(campaign_id: uuid.UUID, db: Annotated[Session, Depends(get_db)], user=Depends(require_operator)):
    campaign = db.query(Campaign).options(selectinload(Campaign.targets), selectinload(Campaign.scenario_links)).filter(Campaign.id == campaign_id, Campaign.organization_id == user.organization_id).first()
    if not campaign:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Campaign not found")
    return serialize_campaign(campaign)


@router.patch("/campaigns/{campaign_id}", response_model=CampaignRead)
def update_campaign(
    campaign_id: uuid.UUID,
    payload: CampaignUpdate,
    db: Annotated[Session, Depends(get_db)],
    user=Depends(require_roles(UserRole.ADMIN, UserRole.CAMPAIGN_MANAGER)),
):
    campaign = db.query(Campaign).options(selectinload(Campaign.targets), selectinload(Campaign.scenario_links)).filter(Campaign.id == campaign_id, Campaign.organization_id == user.organization_id).first()
    if not campaign:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Campaign not found")
    becoming_live = campaign.sandbox_mode and payload.sandbox_mode is False
    changing_live_delivery = not campaign.sandbox_mode and payload.sandbox_mode is not True and (
        (payload.email_connection_id is not None and payload.email_connection_id != campaign.email_connection_id)
        or (payload.landing_domain_id is not None and payload.landing_domain_id != campaign.landing_domain_id)
    )
    needs_approval = becoming_live or changing_live_delivery
    if needs_approval and campaign.status in {CampaignStatus.ACTIVE, CampaignStatus.COMPLETED}:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="An active campaign cannot change delivery settings")
    for key, value in payload.model_dump(exclude_none=True).items():
        setattr(campaign, key, value)
    if needs_approval:
        # The selected sender determines which message the employee will receive.
        campaign.approved_by_user_id = None
        campaign.second_approved_by_user_id = None
        if campaign.status in {CampaignStatus.APPROVED, CampaignStatus.SCHEDULED}:
            campaign.status = CampaignStatus.PENDING_APPROVAL
    audit_log(db, organization_id=user.organization_id, user_id=user.id, action="campaign.update", resource_type="campaign", resource_id=str(campaign.id), details=payload.model_dump(exclude_none=True, mode="json"))
    db.commit()
    db.refresh(campaign)
    return serialize_campaign(campaign)


@router.get("/campaigns/{campaign_id}/preview", response_model=CampaignContentPreviewRead)
def get_campaign_content_preview(
    campaign_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    response: Response,
    user=Depends(require_roles(UserRole.ADMIN, UserRole.CAMPAIGN_MANAGER)),
):
    response.headers["Cache-Control"] = "no-store"
    return preview_campaign_content(db, campaign_id=campaign_id, actor=user)


@router.post("/campaigns/{campaign_id}/request-approval", response_model=CampaignRead)
def request_approval(campaign_id: uuid.UUID, db: Annotated[Session, Depends(get_db)], user=Depends(require_roles(UserRole.ADMIN, UserRole.CAMPAIGN_MANAGER))):
    campaign = db.query(Campaign).options(selectinload(Campaign.targets), selectinload(Campaign.scenario_links)).filter(Campaign.id == campaign_id, Campaign.organization_id == user.organization_id).first()
    if not campaign:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Campaign not found")
    if not campaign.targets or not campaign.scenario_links:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Campaign requires at least one target and one scenario")
    if campaign.status in {CampaignStatus.ACTIVE, CampaignStatus.COMPLETED}:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="An active campaign cannot request approval again")
    campaign.status = CampaignStatus.PENDING_APPROVAL
    audit_log(db, organization_id=user.organization_id, user_id=user.id, action="campaign.request_approval", resource_type="campaign", resource_id=str(campaign.id))
    db.commit()
    return serialize_campaign(campaign)


@router.post("/campaigns/{campaign_id}/approve", response_model=CampaignRead)
def approve_campaign(campaign_id: uuid.UUID, db: Annotated[Session, Depends(get_db)], user=Depends(require_roles(UserRole.ADMIN))):
    campaign = db.query(Campaign).options(selectinload(Campaign.targets), selectinload(Campaign.scenario_links)).filter(Campaign.id == campaign_id, Campaign.organization_id == user.organization_id).first()
    if not campaign:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Campaign not found")
    if any(link.scenario.status.value != "approved" for link in campaign.scenario_links if link.scenario):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="All linked scenarios must be approved")
    # One administrator's approval is enough, for sandbox and live campaigns alike.
    campaign.approved_by_user_id = user.id
    campaign.second_approved_by_user_id = None
    campaign.requires_second_approval = False
    campaign.status = CampaignStatus.APPROVED
    audit_log(db, organization_id=user.organization_id, user_id=user.id, action="campaign.approve", resource_type="campaign", resource_id=str(campaign.id))
    db.commit()
    db.refresh(campaign)
    return serialize_campaign(campaign)


@router.post("/campaigns/{campaign_id}/launch-sandbox", response_model=list[DeliveryAttemptRead])
def launch_sandbox(campaign_id: uuid.UUID, db: Annotated[Session, Depends(get_db)], user=Depends(require_roles(UserRole.ADMIN, UserRole.CAMPAIGN_MANAGER))):
    attempts = launch_campaign_sandbox(db, campaign_id=campaign_id, actor=user)
    return serialize_attempts(db, attempts)


@router.get("/campaigns/{campaign_id}/test-email/preview", response_model=CampaignEmailTestPreview)
def get_campaign_email_test_preview(
    campaign_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    response: Response,
    user=Depends(require_roles(UserRole.ADMIN)),
):
    preview = preview_campaign_email_test(db, campaign_id=campaign_id, actor=user)
    response.headers["Cache-Control"] = "no-store"
    response.headers["ETag"] = f'"{preview.preview_id}"'
    return preview


@router.get("/campaigns/{campaign_id}/test-email/result", response_model=CampaignEmailTestResult)
def get_campaign_email_test_result(
    campaign_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    response: Response,
    user=Depends(require_roles(UserRole.ADMIN)),
):
    response.headers["Cache-Control"] = "no-store"
    return latest_inbox_test_result(db, campaign_id=campaign_id, actor=user)


@router.post("/campaigns/{campaign_id}/test-email", response_model=CampaignEmailTestRead)
def test_campaign_email(
    campaign_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    if_match: Annotated[str | None, Header(alias="If-Match")] = None,
    user=Depends(require_roles(UserRole.ADMIN)),
):
    send_campaign_email_test(db, campaign_id=campaign_id, actor=user, if_match=if_match)
    return CampaignEmailTestRead()


@router.post("/campaigns/{campaign_id}/deliver", response_model=list[DeliveryAttemptRead])
def deliver(
    campaign_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
    user=Depends(require_roles(UserRole.ADMIN, UserRole.CAMPAIGN_MANAGER)),
):
    """Run a campaign for real on whichever channel it targets."""
    if is_production_environment(settings.environment) or _uses_business_smtp(db, campaign_id, user):
        if not idempotency_key:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Idempotency-Key is required")
        run = create_campaign_run(
            db,
            campaign_id=campaign_id,
            actor=user,
            idempotency_key=idempotency_key,
        )
        dispatch_outbox()
        attempts = db.query(DeliveryAttempt).filter(DeliveryAttempt.campaign_run_id == run.id).all()
        return serialize_attempts(db, attempts)
    attempts = deliver_campaign(db, campaign_id=campaign_id, actor=user)
    return serialize_attempts(db, attempts)


def _uses_business_smtp(db: Session, campaign_id: uuid.UUID, user) -> bool:
    return db.query(Campaign.id).join(EmailConnection, EmailConnection.id == Campaign.email_connection_id).filter(
        Campaign.id == campaign_id, Campaign.organization_id == user.organization_id,
        EmailConnection.organization_id == user.organization_id, EmailConnection.provider == EmailProviderKind.BUSINESS_SMTP,
    ).first() is not None


@router.post("/campaigns/{campaign_id}/runs", response_model=CampaignRunRead, status_code=status.HTTP_202_ACCEPTED)
def create_run(
    campaign_id: uuid.UUID,
    payload: CampaignRunCreate,
    db: Annotated[Session, Depends(get_db)],
    idempotency_key: Annotated[str, Header(alias="Idempotency-Key")],
    user=Depends(require_roles(UserRole.ADMIN, UserRole.CAMPAIGN_MANAGER)),
):
    run = create_campaign_run(
        db,
        campaign_id=campaign_id,
        actor=user,
        idempotency_key=idempotency_key,
        scheduled_for=payload.scheduled_for,
    )
    dispatch_outbox()
    db.expire_all()
    return db.query(CampaignRun).filter(CampaignRun.id == run.id).one()


@router.get("/campaigns/{campaign_id}/runs", response_model=list[CampaignRunRead])
def list_runs(
    campaign_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    user=Depends(require_operator),
):
    campaign = db.query(Campaign).filter(
        Campaign.id == campaign_id,
        Campaign.organization_id == user.organization_id,
    ).first()
    if not campaign:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Campaign not found")
    return (
        db.query(CampaignRun)
        .filter(CampaignRun.campaign_id == campaign.id, CampaignRun.organization_id == user.organization_id)
        .order_by(CampaignRun.created_at.desc())
        .all()
    )


def _tenant_run(db: Session, run_id: uuid.UUID, organization_id) -> CampaignRun:
    run = db.query(CampaignRun).filter(
        CampaignRun.id == run_id,
        CampaignRun.organization_id == organization_id,
    ).first()
    if not run:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Campaign run not found")
    return run


@router.get("/campaign-runs/{run_id}", response_model=CampaignRunRead)
def get_run(run_id: uuid.UUID, db: Annotated[Session, Depends(get_db)], user=Depends(require_operator)):
    return _tenant_run(db, run_id, user.organization_id)


@router.post("/campaign-runs/{run_id}/pause", response_model=CampaignRunRead)
def pause_run(
    run_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    user=Depends(require_roles(UserRole.ADMIN, UserRole.CAMPAIGN_MANAGER)),
):
    return update_run_state(db, run=_tenant_run(db, run_id, user.organization_id), action="pause", actor=user)


@router.post("/campaign-runs/{run_id}/resume", response_model=CampaignRunRead)
def resume_run(
    run_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    user=Depends(require_roles(UserRole.ADMIN, UserRole.CAMPAIGN_MANAGER)),
):
    run = update_run_state(db, run=_tenant_run(db, run_id, user.organization_id), action="resume", actor=user)
    dispatch_outbox()
    return run


@router.post("/campaign-runs/{run_id}/cancel", response_model=CampaignRunRead)
def cancel_run(
    run_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    user=Depends(require_roles(UserRole.ADMIN, UserRole.CAMPAIGN_MANAGER)),
):
    return update_run_state(db, run=_tenant_run(db, run_id, user.organization_id), action="cancel", actor=user)


@router.post("/campaign-runs/{run_id}/retry-failed", response_model=CampaignRunRead)
def retry_run_failures(
    run_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    user=Depends(require_roles(UserRole.ADMIN, UserRole.CAMPAIGN_MANAGER)),
):
    run = retry_failed_attempts(db, run=_tenant_run(db, run_id, user.organization_id), actor=user)
    dispatch_outbox()
    return run


@router.post("/campaigns/{campaign_id}/deliver-email", response_model=list[DeliveryAttemptRead])
def deliver_email(
    campaign_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
    user=Depends(require_roles(UserRole.ADMIN, UserRole.CAMPAIGN_MANAGER)),
):
    """Retained for existing integrations; prefer the channel-agnostic /deliver endpoint."""
    if _uses_business_smtp(db, campaign_id, user):
        if db.get(Campaign, campaign_id).channel != Channel.EMAIL:
            raise HTTPException(status_code=400, detail="Use the generic deliver endpoint for non-email channels")
        return deliver(campaign_id, db, idempotency_key, user)
    attempts = deliver_campaign_email(db, campaign_id=campaign_id, actor=user)
    return serialize_attempts(db, attempts)


@router.post("/campaigns/{campaign_id}/pause", response_model=CampaignRead)
def pause_campaign(campaign_id: uuid.UUID, db: Annotated[Session, Depends(get_db)], user=Depends(require_roles(UserRole.ADMIN, UserRole.CAMPAIGN_MANAGER))):
    campaign = db.query(Campaign).options(selectinload(Campaign.targets), selectinload(Campaign.scenario_links)).filter(Campaign.id == campaign_id, Campaign.organization_id == user.organization_id).first()
    if not campaign:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Campaign not found")
    campaign.status = CampaignStatus.PAUSED
    audit_log(db, organization_id=user.organization_id, user_id=user.id, action="campaign.pause", resource_type="campaign", resource_id=str(campaign.id))
    db.commit()
    return serialize_campaign(campaign)


#: Run states that still deliver; a campaign cannot be closed underneath them.
_OPEN_RUN_STATUSES = {
    CampaignRunStatus.SCHEDULED,
    CampaignRunStatus.QUEUED,
    CampaignRunStatus.RUNNING,
    CampaignRunStatus.CANCELLING,
}


@router.post("/campaigns/{campaign_id}/complete", response_model=CampaignRead)
def complete_campaign(
    campaign_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    user=Depends(require_roles(UserRole.ADMIN, UserRole.CAMPAIGN_MANAGER)),
):
    """Close a campaign: no further launches, and reports show it as completed.

    Links already sent keep working until they expire so late responses are still recorded.
    """
    campaign = (
        db.query(Campaign)
        .options(selectinload(Campaign.targets), selectinload(Campaign.scenario_links))
        .filter(Campaign.id == campaign_id, Campaign.organization_id == user.organization_id)
        .first()
    )
    if not campaign:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Campaign not found")
    if campaign.status not in {CampaignStatus.ACTIVE, CampaignStatus.PAUSED}:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Only an active or paused campaign can be completed.",
        )
    open_run = (
        db.query(CampaignRun)
        .filter(CampaignRun.campaign_id == campaign.id, CampaignRun.status.in_(_OPEN_RUN_STATUSES))
        .first()
    )
    if open_run:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Pause or cancel the campaign's delivery run before completing it.",
        )
    campaign.status = CampaignStatus.COMPLETED
    audit_log(
        db,
        organization_id=user.organization_id,
        user_id=user.id,
        action="campaign.complete",
        resource_type="campaign",
        resource_id=str(campaign.id),
    )
    db.commit()
    return serialize_campaign(campaign)


@router.delete("/campaigns/{campaign_id}")
def delete(
    campaign_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    purge_evidence: bool = False,
    user=Depends(require_roles(UserRole.ADMIN)),
):
    """Delete a campaign. Active campaigns must be paused; recorded evidence needs purge_evidence."""
    result = delete_campaign(
        db,
        organization_id=user.organization_id,
        campaign_id=campaign_id,
        actor=user,
        purge_evidence=purge_evidence,
    )
    return result.as_dict()


@router.get("/delivery-attempts", response_model=list[DeliveryAttemptRead])
def list_delivery_attempts(db: Annotated[Session, Depends(get_db)], user=Depends(require_operator)):
    attempts = (
        db.query(DeliveryAttempt)
        .join(Campaign, DeliveryAttempt.campaign_id == Campaign.id)
        .filter(Campaign.organization_id == user.organization_id)
        .order_by(DeliveryAttempt.created_at.desc())
        .all()
    )
    return serialize_attempts(db, attempts, include_links=has_any_role(user, LAUNCH_ROLES))
