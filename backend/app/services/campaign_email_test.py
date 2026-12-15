"""Send a labeled inbox test with the workspace's dedicated training mailbox."""

from __future__ import annotations

import logging
import secrets
import unicodedata
from datetime import datetime, timedelta, timezone
from html import escape
from urllib.parse import urlsplit
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import text, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.config import is_production_environment, settings
from app.core.crypto import blind_index
from app.models.entities import (
    AuditLog,
    Campaign,
    CampaignInboxTestReceipt,
    CampaignRun,
    CampaignScenario,
    CampaignTarget,
    ContextProfile,
    DeliverySuppression,
    Employee,
    Organization,
    Scenario,
    ScenarioVersion,
)
from app.models.enums import CampaignStatus, Channel, ConsentStatus, EmployeeStatus, EventType, ScenarioStatus
from app.schemas.integrations import CampaignEmailTestPreview, CampaignEmailTestResult
from app.services.audit import audit_log
from app.services.delivery import _qr_html_table
from app.services.email_integration import (
    ensure_recipient_allowed,
    fixed_lab_recipients,
    lab_email_transport_available,
    send_lab_email,
)
from app.services.email_rendering import personalize_locally
from app.services.public_tokens import hash_token_secret
from app.services.scoring import WEIGHTS
from app.services.training_ai import (
    LEGACY_GLM_MODEL,
    render_training_lesson,
    valid_awareness_copy,
    verified_inbox_copy_matches,
)

_TEST_REQUESTED = "campaign.email_test.requested"
_TESTS_PER_HOUR = 4
_TEST_VALIDITY = timedelta(days=1)
_APPROVED_STATES = {CampaignStatus.APPROVED, CampaignStatus.SCHEDULED, CampaignStatus.ACTIVE}
#: The built-in realistic template writer. Its copy is checked against the
#: scenario it was written for instead of the retired lesson digest.
_RULE_BASED_COPY = ("rule-based", "deterministic-template-v1")
logger = logging.getLogger(__name__)


def _test_destination(org: Organization | None) -> tuple[str, str] | None:
    recipients = fixed_lab_recipients()
    sender = settings.lab_campaign_test_sender.strip().casefold()
    org_slug = settings.lab_campaign_test_organization_slug.strip()
    if (
        is_production_environment(settings.environment)
        or not lab_email_transport_available()
        or len(recipients) != 1
        or not org_slug
        or not org
        or org.slug != org_slug
        or org.suspended_at is not None
        or not org.email_provider_enabled
        or org.email_provider_mode != "lab"
        or not org.smtp_password
        or org.smtp_host != "smtp.hostinger.com"
        or org.smtp_port != 587
        or not sender
        or (org.smtp_username or "").casefold() != sender
        or (org.smtp_from_email or "").casefold() != sender
    ):
        return None
    recipient = next(iter(recipients))
    try:
        ensure_recipient_allowed(org, recipient)
        site = urlsplit(settings.frontend_base_url)
    except (HTTPException, ValueError):
        return None
    if (
        site.scheme != "https"
        or site.netloc != sender.rpartition("@")[2]
        or site.path not in ("", "/")
        or site.query
        or site.fragment
    ):
        return None
    return recipient, f"https://{site.netloc}/test/confirmation"


def campaign_email_test_available(db: Session, organization_id) -> bool:
    return _test_destination(db.get(Organization, organization_id)) is not None


def _approved_test_version(db: Session, campaign: Campaign) -> tuple[ScenarioVersion, Scenario]:
    versions = (
        db.query(ScenarioVersion, Scenario)
        .join(Scenario, Scenario.id == ScenarioVersion.scenario_id)
        .join(CampaignScenario, CampaignScenario.scenario_id == Scenario.id)
        .filter(
            CampaignScenario.campaign_id == campaign.id,
            Scenario.organization_id == campaign.organization_id,
            Scenario.channel == campaign.channel,
            Scenario.status == ScenarioStatus.APPROVED,
            Scenario.approved_by_user_id.is_not(None),
        )
    )
    # Runs pin a version. Campaigns without a run use their approved current version.
    latest_run = (
        db.query(CampaignRun.scenario_snapshot)
        .filter_by(organization_id=campaign.organization_id, campaign_id=campaign.id)
        .order_by(CampaignRun.created_at.desc(), CampaignRun.id.desc())
        .first()
    )
    if latest_run is None:
        versions = versions.filter(ScenarioVersion.id == Scenario.current_version_id)
    else:
        snapshot = latest_run.scenario_snapshot or {}
        try:
            pinned_version = UUID(str(snapshot.get("scenario_version_id")))
        except ValueError:
            raise HTTPException(status_code=409, detail="This run has no reviewable scenario version.") from None
        versions = versions.filter(ScenarioVersion.id == pinned_version)
    matches = versions.limit(2).all()
    if len(matches) != 1:
        raise HTTPException(status_code=409, detail="Choose one approved Email or QR scenario for this inbox test.")
    version, scenario = matches[0]
    if not _test_copy_is_valid(version, scenario):
        raise HTTPException(status_code=409, detail="Generate and approve a labeled awareness draft before sending this inbox test.")
    return version, scenario


def _test_copy_is_valid(version: ScenarioVersion, scenario: Scenario) -> bool:
    """The version must still be the copy that was generated for this scenario.

    The built-in writer describes its own copy, so it is compared with the
    scenario it was written for. Older drafts keep their digest or lesson check.
    """
    metadata = version.rationale_metadata or {}
    if not isinstance(metadata, dict):
        return False
    if (metadata.get("provider"), metadata.get("model")) == _RULE_BASED_COPY:
        return (
            metadata.get("theme") == scenario.theme
            and metadata.get("channel") == scenario.channel.value
            and metadata.get("difficulty_level") == scenario.difficulty_level.value
            and all(value.strip() for value in (version.subject, version.body_copy, version.cta_text or ""))
        )
    if metadata.get("copy_version") == 3:
        # Recheck the exact validated text. The scenario editor carries generation
        # metadata forward when a user saves a new version.
        return verified_inbox_copy_matches(
            metadata=metadata, theme=scenario.theme, channel=scenario.channel,
            difficulty=scenario.difficulty_level, subject=version.subject,
            body=version.body_copy, cta_text=version.cta_text,
        )
    if metadata.get("copy_version") == 2:
        return (
            metadata.get("provider") == "opencode-go"
            and metadata.get("model") == LEGACY_GLM_MODEL
            and metadata.get("training_only") is True
            and valid_awareness_copy(
                theme=scenario.theme, channel=scenario.channel, difficulty=scenario.difficulty_level,
                subject=version.subject, body=version.body_copy, cta_text=version.cta_text,
            )
        )
    # Older versions used a fixed lesson. Edits inherit the model metadata,
    # so verify the actual content as well.
    try:
        lesson = render_training_lesson(theme=scenario.theme, lesson=metadata.get("lesson"))
    except (TypeError, ValueError):
        return False
    return all(metadata.get(k) == v for k, v in lesson["rationale_metadata"].items()) and all(
        getattr(version, k) == lesson[k] for k in ("subject", "body_copy", "cta_text")
    )


def _test_employee(db: Session, campaign: Campaign, scenario: Scenario, recipient: str) -> Employee:
    employee = (
        db.query(Employee)
        .join(ContextProfile, ContextProfile.employee_id == Employee.id)
        .join(CampaignTarget, CampaignTarget.employee_id == Employee.id)
        .filter(
            ContextProfile.id == scenario.profile_id, CampaignTarget.campaign_id == campaign.id,
            Employee.organization_id == campaign.organization_id, Employee.status == EmployeeStatus.ACTIVE,
            Employee.consent_status == ConsentStatus.CONSENTED,
        )
        .first()
    )
    if employee is None or employee.email.strip().casefold() != recipient:
        raise HTTPException(status_code=409, detail="Select an approved scenario and campaign target for the active, consenting owner of the test inbox.")
    suppression = db.query(DeliverySuppression.id).filter_by(
        organization_id=campaign.organization_id, email_hash=blind_index(recipient, namespace="employee-email"), active=True,
    ).first()
    if suppression:
        raise HTTPException(status_code=409, detail="The test inbox is on the delivery suppression list.")
    return employee


def _test_campaign(db: Session, *, campaign_id, actor) -> Campaign:
    campaign = db.query(Campaign).filter_by(id=campaign_id, organization_id=actor.organization_id).first()
    if campaign is None:
        raise HTTPException(status_code=404, detail="Campaign not found")
    if campaign.channel not in {Channel.EMAIL, Channel.QR}:
        raise HTTPException(status_code=409, detail="Inbox tests are available only for Email and QR campaigns")
    return campaign


def _prepare_inbox_test(db: Session, *, campaign_id, actor) -> tuple[Campaign, Organization, CampaignEmailTestPreview]:
    campaign = _test_campaign(db, campaign_id=campaign_id, actor=actor)
    if not campaign.approved_by_user_id or campaign.status not in _APPROVED_STATES:
        raise HTTPException(status_code=409, detail="Approve this campaign before sending an inbox test")

    org = db.get(Organization, actor.organization_id)
    destination = _test_destination(org)
    if destination is None:
        raise HTTPException(status_code=409, detail="The dedicated SMTP inbox test is unavailable")
    recipient, url = destination
    version, scenario = _approved_test_version(db, campaign)
    employee = _test_employee(db, campaign, scenario, recipient)
    is_qr = campaign.channel == Channel.QR
    subject, body, cta = version.subject, version.body_copy, version.cta_text
    if "{{first_name}}" in body:
        # A directory field should provide only a salutation, never additional message copy or a URL.
        first_name = next(iter(employee.full_name.split()), "")
        if not first_name or any(unicodedata.category(c)[0] not in {"L", "M"} and c not in "'’-" for c in first_name):
            raise HTTPException(status_code=409, detail="Check the recipient's first name before personalizing the greeting.")
        body = personalize_locally(body, employee=employee, organization=org)
    return campaign, org, CampaignEmailTestPreview(
        sender_name="BreachSim Training", sender_email=org.smtp_from_email, recipient=recipient,
        subject=subject, body_text=body, cta_text=cta, cta_url=url,
        html_body=_test_html(subject, body, cta, url, is_qr), content_source="training_lesson",
    )


def _test_html(subject: str, body: str, cta: str, url: str, is_qr: bool) -> str:
    qr = _qr_html_table(url) if is_qr else ""
    body_html = escape(body).replace("\n", "<br>")
    return (
        '<!doctype html><html><body style="margin:0;padding:0;background:#f4f6f8;'
        'font-family:Arial,Helvetica,sans-serif;color:#202124">'
        '<table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" style="background:#f4f6f8">'
        '<tr><td align="center" style="padding:32px 12px">'
        '<table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" '
        'style="max-width:680px;background:#fff;border:1px solid #dfe3e8;border-radius:8px">'
        '<tr><td style="padding:30px 38px 18px;border-bottom:1px solid #edf0f2">'
        '<div style="font-size:12px;letter-spacing:1.3px;text-transform:uppercase;color:#667085">BreachSim Training</div>'
        f'<h1 style="margin:10px 0 0;font-size:25px;line-height:34px;color:#173b73">{escape(subject)}</h1>'
        '</td></tr>'
        '<tr><td style="padding:30px 38px 36px;font-size:16px;line-height:25px">'
        f'<p style="margin:0 0 24px">{body_html}</p>{qr}'
        f'<p style="margin:26px 0"><a href="{escape(url, quote=True)}" target="_blank" rel="noopener noreferrer" '
        'style="display:inline-block;background:#175cd3;color:#fff;padding:12px 20px;border-radius:6px;'
        f'text-decoration:none;font-weight:700">{escape(cta)}</a></p>'
        '</td></tr>'
        '<tr><td style="padding:18px 38px;background:#f8fafc;border-top:1px solid #edf0f2;font-size:12px;color:#667085">'
        'BreachSim security awareness simulation.'
        '</td></tr></table></td></tr></table></body></html>'
    )


def preview_campaign_email_test(db: Session, *, campaign_id, actor) -> CampaignEmailTestPreview:
    _, _, preview = _prepare_inbox_test(db, campaign_id=campaign_id, actor=actor)
    return preview


def send_campaign_email_test(db: Session, *, campaign_id, actor, if_match: str | None = None) -> None:
    # Use the audit chain's tenant lock to serialize the quota check and reservation.
    # Commit before SMTP so other requests do not wait on the mail server.
    if db.bind is not None and db.bind.dialect.name == "postgresql":
        db.execute(
            text("SELECT pg_advisory_xact_lock(hashtext(:organization_id))"),
            {"organization_id": str(actor.organization_id)},
        )
    campaign, org, preview = _prepare_inbox_test(db, campaign_id=campaign_id, actor=actor)
    if if_match is not None and if_match != f'"{preview.preview_id}"':
        raise HTTPException(status_code=412, detail="The inbox test changed. Review the updated preview before sending.")
    recent = db.query(AuditLog).filter(
        AuditLog.organization_id == org.id,
        AuditLog.action == _TEST_REQUESTED,
        AuditLog.occurred_at >= datetime.now(timezone.utc) - timedelta(hours=1),
    ).count()
    if recent >= _TESTS_PER_HOUR:
        raise HTTPException(status_code=429, detail="Inbox tests are limited to four per hour")

    # Keep the validated SMTP configuration stable across the commit, and fix the
    # display identity for this test. The transient object is never stored.
    sender = Organization(
        email_provider_enabled=True,
        email_provider_mode="lab",
        smtp_host=org.smtp_host,
        smtp_port=org.smtp_port,
        smtp_username=org.smtp_username,
        smtp_password=org.smtp_password,
        smtp_from_email=preview.sender_email,
        smtp_sender_name=preview.sender_name,
        smtp_recipient_allowlist=[preview.recipient],
    )
    audit = {
        "organization_id": org.id,
        "user_id": actor.id,
        "resource_type": "campaign",
        "resource_id": str(campaign.id),
        "details": {"channel": campaign.channel.value},
    }
    proof = secrets.token_urlsafe(16)
    url = f"{preview.cta_url}#test={proof}"
    html = _test_html(preview.subject, preview.body_text, preview.cta_text, url, campaign.channel == Channel.QR)
    receipt = CampaignInboxTestReceipt(
        token_hash=hash_token_secret(proof), campaign_id=campaign.id, channel=campaign.channel.value,
        expires_at=datetime.now(timezone.utc) + _TEST_VALIDITY,
    )
    db.add(receipt)
    audit_log(db, action=_TEST_REQUESTED, **audit)
    db.commit()

    try:
        send_lab_email(
            org=sender,
            recipient=preview.recipient,
            subject=preview.subject,
            body_text=preview.body_text,
            cta_url=url,
            cta_text=preview.cta_text,
            html_body=html,
        )
    except OSError as exc:
        audit_log(db, action="campaign.email_test.unconfirmed", **audit)
        db.commit()
        raise HTTPException(status_code=502, detail="SMTP acceptance could not be confirmed") from exc
    receipt.sent_at = datetime.now(timezone.utc)
    try:
        db.commit()
    except SQLAlchemyError:
        db.rollback()
        logger.error("SMTP accepted inbox test for campaign %s but the receipt could not be activated", audit["resource_id"])
        raise HTTPException(status_code=503, detail="SMTP accepted the test. The practice score is unavailable. Do not resend.")
    try:
        audit_log(db, action="campaign.email_test.accepted", **audit)
        db.commit()
    except SQLAlchemyError:
        db.rollback()
        # The request is already audited and SMTP accepted the message. Preserve
        # that result so an audit write outage does not prompt a duplicate send.
        logger.error("Could not record SMTP acceptance for campaign inbox test %s", audit["resource_id"])


def _utc(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def latest_inbox_test_result(db: Session, *, campaign_id, actor) -> CampaignEmailTestResult:
    campaign = _test_campaign(db, campaign_id=campaign_id, actor=actor)
    receipt = (
        db.query(CampaignInboxTestReceipt)
        .filter_by(campaign_id=campaign.id)
        .filter(CampaignInboxTestReceipt.sent_at.is_not(None))
        .order_by(CampaignInboxTestReceipt.sent_at.desc(), CampaignInboxTestReceipt.token_hash.desc())
        .first()
    )
    if receipt is None:
        return CampaignEmailTestResult(status="not_sent", channel=campaign.channel.value)
    status = "pending"
    if receipt.confirmed_at is not None:
        status = "scored"
    elif _utc(receipt.expires_at) <= datetime.now(timezone.utc):
        status = "expired"
    return CampaignEmailTestResult(
        status=status, channel=receipt.channel, points=receipt.points, sent_at=_utc(receipt.sent_at),
        confirmed_at=_utc(receipt.confirmed_at) if receipt.confirmed_at else None,
        expires_at=_utc(receipt.expires_at),
    )


def confirm_inbox_test(db: Session, token: str) -> int:
    receipt = None
    if len(token) == 22 and token.isascii():
        receipt = db.get(CampaignInboxTestReceipt, hash_token_secret(token))
    if receipt is None or receipt.sent_at is None:
        raise HTTPException(status_code=404, detail="This inbox test link is invalid.")
    now = datetime.now(timezone.utc)
    if _utc(receipt.expires_at) <= now:
        raise HTTPException(status_code=410, detail="This inbox test link has expired.")
    if receipt.points is None:
        entry = EventType.SCANNED_QR if receipt.channel == Channel.QR.value else EventType.CLICKED_LINK
        # Only one concurrent confirmation can write this score. Every replay
        # reads the winning write; no employee event or risk row is created.
        db.execute(
            update(CampaignInboxTestReceipt)
            .where(
                CampaignInboxTestReceipt.token_hash == receipt.token_hash,
                CampaignInboxTestReceipt.confirmed_at.is_(None),
            )
            .values(confirmed_at=now, points=WEIGHTS[entry])
        )
        db.commit()
        db.refresh(receipt)
    return receipt.points
