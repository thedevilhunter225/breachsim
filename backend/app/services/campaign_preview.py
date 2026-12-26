"""Read-only recipient copy previews: never create a delivery or an exercise link."""

from __future__ import annotations

from fastapi import HTTPException, status
from sqlalchemy.orm import Session, selectinload

from app.models.entities import (
    Campaign,
    CampaignTarget,
    EmailConnection,
    Employee,
    Organization,
    Policy,
    ScenarioVersion,
)
from app.models.enums import CampaignStatus, Channel, ConsentStatus, EmailProviderKind, EmployeeStatus
from app.schemas.campaigns import CampaignContentPreviewRead, CampaignRecipientPreviewRead
from app.services.email_rendering import display_cta_text, personalize_locally

_PREVIEW_STATES = {
    CampaignStatus.DRAFT,
    CampaignStatus.PENDING_APPROVAL,
    CampaignStatus.APPROVED,
    CampaignStatus.SCHEDULED,
}
_PREVIEW_CHANNELS = {Channel.EMAIL, Channel.QR, Channel.SMS}


def preview_campaign_content(db: Session, *, campaign_id, actor) -> CampaignContentPreviewRead:
    """Render the saved template for eligible targets without changing saved state."""
    campaign = (
        db.query(Campaign)
        .options(
            selectinload(Campaign.scenario_links),
            selectinload(Campaign.targets).joinedload(CampaignTarget.employee).joinedload(Employee.department),
        )
        .filter(Campaign.id == campaign_id, Campaign.organization_id == actor.organization_id)
        .first()
    )
    if campaign is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Campaign not found")
    if campaign.status not in _PREVIEW_STATES or campaign.channel not in _PREVIEW_CHANNELS:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Content preview is unavailable for this campaign")
    if not campaign.targets or not campaign.scenario_links:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Campaign requires targets and a scenario")

    scenario = campaign.scenario_links[0].scenario
    if (
        scenario is None
        or scenario.organization_id != actor.organization_id
        or scenario.channel != campaign.channel
    ):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Campaign scenario is unavailable")
    # Durable Email/QR delivery pins the selected current version. The legacy SMS
    # adapter uses the newest version, so its content-only preview does the same.
    version = None
    if campaign.channel != Channel.SMS and scenario.current_version_id:
        version = (
            db.query(ScenarioVersion)
            .filter(ScenarioVersion.id == scenario.current_version_id, ScenarioVersion.scenario_id == scenario.id)
            .first()
        )
    if version is None:
        version = (
            db.query(ScenarioVersion)
            .filter(ScenarioVersion.scenario_id == scenario.id)
            .order_by(ScenarioVersion.version_number.desc())
            .first()
        )
    if version is None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Campaign scenario version is unavailable")
    organization = db.get(Organization, actor.organization_id)
    if organization is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Organization not found")
    connection = None
    if campaign.email_connection_id:
        connection = (
            db.query(EmailConnection)
            .filter(
                EmailConnection.id == campaign.email_connection_id,
                EmailConnection.organization_id == actor.organization_id,
            )
            .first()
        )
        if connection is None:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Campaign sender is unavailable")

    policy = db.query(Policy).filter(Policy.organization_id == actor.organization_id).first()
    respect_opt_out = policy is None or policy.opt_out_respected
    require_smtp_consent = connection is not None and connection.provider == EmailProviderKind.BUSINESS_SMTP
    recipients = []
    for target in campaign.targets:
        employee = target.employee
        if employee is None or employee.organization_id != actor.organization_id:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Campaign recipient is unavailable")
        if employee.status != EmployeeStatus.ACTIVE:
            continue
        if require_smtp_consent and employee.consent_status != ConsentStatus.CONSENTED:
            continue
        if respect_opt_out and employee.consent_status in {ConsentStatus.OPTED_OUT, ConsentStatus.REDACTION_REQUESTED}:
            continue

        def render(value: str) -> str:
            return personalize_locally(value, employee=employee, organization=organization)

        subject = render(version.subject)
        body = render(version.body_copy)
        payload = {
            "channel": campaign.channel.value,
            "subject": subject,
            "body_copy": body,
            "body_text": body,
            "cta_text": render(display_cta_text(version.cta_text)),
            "landing_page_copy": render(version.landing_page_copy),
            "recipient": employee.phone if campaign.channel == Channel.SMS else employee.email,
        }
        if campaign.channel in {Channel.EMAIL, Channel.QR} and connection is not None:
            payload.update(
                provider=connection.provider.value,
                sender_name=connection.sender_name,
                sender_email=connection.sender_email,
                from_email=connection.sender_email,
            )
        if campaign.channel == Channel.QR:
            payload.update(email_subject=subject, email_body=body, poster_title=subject, poster_body=body)
        elif campaign.channel == Channel.SMS:
            payload["message_text"] = body
        recipients.append(CampaignRecipientPreviewRead(employee_id=employee.id, preview_payload=payload))
    return CampaignContentPreviewRead(campaign_id=campaign.id, channel=campaign.channel, recipients=recipients)
