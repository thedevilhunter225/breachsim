"""Queue one educational follow-up for each live simulation link.

The outbox owns scheduling. The source interaction stores the delivery claim so
an uncertain SMTP handoff never causes an automatic duplicate email.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from html import escape
from uuid import UUID

from sqlalchemy.orm import Session

from app.core.crypto import blind_index
from app.db.session import SessionLocal
from app.models.entities import (
    Campaign,
    DeliveryAttempt,
    DeliverySuppression,
    EmailConnection,
    Employee,
    EventLog,
    LandingToken,
    Organization,
    OutboxEvent,
)
from app.models.enums import (
    Channel,
    ConnectionStatus,
    ConsentStatus,
    DeliveryStatus,
    EmailProviderKind,
    EmployeeStatus,
    EventType,
    OutboxStatus,
)
from app.services.email_providers import EmailEnvelope, ProviderError, provider_for_connection

TRAINING_EMAIL_EVENT_TYPE = "training.email"
_CHANNELS = {Channel.EMAIL, Channel.SMS, Channel.QR}
_PROVIDERS = {
    EmailProviderKind.BUSINESS_SMTP, EmailProviderKind.GOOGLE_WORKSPACE,
    EmailProviderKind.MICROSOFT_GRAPH,
}
_TERMINAL = {"accepted", "failed", "unknown", "suppressed"}


def _metadata(event: EventLog, **changes) -> None:
    event.event_metadata = {**(event.event_metadata or {}), **changes}


def _context(db: Session, event: EventLog):
    """Resolve every relationship in the interaction's own organization."""
    if event.event_type not in {EventType.CLICKED_LINK, EventType.SCANNED_QR} or event.channel not in _CHANNELS:
        return None
    expected_event = EventType.SCANNED_QR if event.channel == Channel.QR else EventType.CLICKED_LINK
    if event.event_type != expected_event:
        return None
    token = db.get(LandingToken, event.landing_token_id) if event.landing_token_id else None
    attempt = db.get(DeliveryAttempt, event.delivery_attempt_id) if event.delivery_attempt_id else None
    campaign = db.get(Campaign, event.campaign_id) if event.campaign_id else None
    employee = db.get(Employee, event.employee_id) if event.employee_id else None
    org = db.get(Organization, event.organization_id)
    if not all((token, attempt, campaign, employee, org)):
        return None
    if (
        campaign.organization_id != org.id or employee.organization_id != org.id
        or token.delivery_attempt_id != attempt.id or token.employee_id != employee.id
        or token.campaign_id != campaign.id or attempt.campaign_id != campaign.id
        or attempt.employee_id != employee.id or attempt.channel != event.channel
        or campaign.channel != event.channel or attempt.sandbox_mode
        or attempt.status == DeliveryStatus.SANDBOXED
    ):
        return None
    return token, attempt, campaign, employee, org


def _eligible(db: Session, employee: Employee, org: Organization) -> bool:
    if (
        employee.status != EmployeeStatus.ACTIVE
        or employee.consent_status != ConsentStatus.CONSENTED
        or org.suspended_at is not None or not (employee.email or "").strip()
    ):
        return False
    return db.query(DeliverySuppression.id).filter_by(
        organization_id=org.id,
        email_hash=blind_index(employee.email, namespace="employee-email"),
        active=True,
    ).first() is None


def queue_training_email(db: Session, *, source_event: EventLog) -> OutboxEvent | None:
    """Add a transactional follow-up while the caller holds the token row lock."""
    context = _context(db, source_event)
    if context is None:
        return None
    token, _, _, employee, org = context
    if not _eligible(db, employee, org):
        return None
    existing = db.query(OutboxEvent.id).filter_by(
        organization_id=org.id, aggregate_type="training_email", aggregate_id=token.id,
        event_type=TRAINING_EMAIL_EVENT_TYPE,
    ).first()
    if existing is not None:
        return None
    db.flush()
    event = OutboxEvent(
        organization_id=org.id, aggregate_type="training_email", aggregate_id=token.id,
        event_type=TRAINING_EMAIL_EVENT_TYPE,
        payload={"source_event_id": str(source_event.id)}, status=OutboxStatus.PENDING,
    )
    db.add(event)
    _metadata(source_event, training_email_status="queued")
    db.flush()
    return event


def _sender(db: Session, campaign: Campaign, org: Organization) -> EmailConnection | None:
    connections = db.query(EmailConnection).filter(
        EmailConnection.organization_id == org.id,
        EmailConnection.status == ConnectionStatus.HEALTHY,
        EmailConnection.revoked_at.is_(None),
        EmailConnection.provider.in_(_PROVIDERS),
    ).order_by(EmailConnection.created_at.asc(), EmailConnection.id.asc()).all()
    if campaign.channel in {Channel.EMAIL, Channel.QR} and campaign.email_connection_id:
        selected = next((row for row in connections if row.id == campaign.email_connection_id), None)
        if selected is not None:
            return selected
    sender_domain = (org.smtp_from_email or "").rpartition("@")[2].casefold()
    preferred = f"training@{sender_domain}" if sender_domain else None
    return next(
        (row for row in connections if preferred and row.sender_email.casefold() == preferred),
        next((row for row in connections if row.sender_email.partition("@")[0].casefold() == "training"), None),
    ) or next(iter(connections), None)


def _envelope(*, event: EventLog, campaign: Campaign, employee: Employee, org: Organization, sender: EmailConnection) -> EmailEnvelope:
    channel = event.channel
    greeting = " ".join(employee.full_name.split())
    campaign_name = " ".join(campaign.name.split())
    organization_name = " ".join(org.name.split())
    if channel == Channel.QR:
        action = "You scanned a QR code in a simulation."
        guidance = (
            "Preview the destination address before opening a QR-code link. Check the full domain for spelling changes and unexpected subdomains.",
            "Verify QR codes on posters, invoices, or messages through a known company contact. A sticker placed over an existing code can lead somewhere else.",
            "Open the organization's known website or app yourself when a QR code asks you to sign in, pay, or share sensitive information.",
        )
    elif channel == Channel.SMS:
        action = "You clicked an SMS simulation link."
        guidance = (
            "Treat urgent text messages about accounts, deliveries, payments, or workplace tasks with caution. A familiar sender name alone does not verify a message.",
            "Check requests through a known company contact or open the official website or app yourself before acting.",
            "Avoid sharing passwords, one-time codes, payment details, or personal information through links in unexpected text messages.",
        )
    else:
        action = "You clicked an Email simulation link."
        guidance = (
            "Check the sender's full email address and the destination domain before opening links. A display name or company logo alone does not verify a message.",
            "Pause when an email creates urgency, requests payment, or asks for a password or one-time code. Confirm the request through a known company contact.",
            "Open the official website or app yourself to review unexpected account or document requests, and report suspicious email through your company's reporting process.",
        )
    introduction = (
        f"{action} This message follows the {campaign_name} security-awareness exercise managed by {organization_name}. "
        "The exercise is an opportunity to practice. One interaction does not define your overall security awareness."
    )
    after_click = (
        "If you suspect a real message was unsafe, stop interacting with the page and report it to your IT or security team promptly. "
        "If you entered a password, change it through the official site and tell your security team. "
        "If you shared a one-time code, downloaded a file, or approved a payment, tell the team exactly what happened so they can help."
    )
    text_body = (
        f"Hi {greeting},\n\n{introduction}\n\nHow to protect yourself\n\n"
        + "\n\n".join(f"- {item}" for item in guidance)
        + f"\n\nWhat to do after a suspicious click\n\n{after_click}\n\n"
        "You do not need to reply or sign in from this email. Your security team can help if you have questions."
    )
    html_body = (
        '<!doctype html><html><body style="font-family:Arial,Helvetica,sans-serif;line-height:1.6;color:#172b4d">'
        f"<p>Hi {escape(greeting)},</p><p>{escape(introduction)}</p>"
        "<h2>How to protect yourself</h2><ul>"
        + "".join(f"<li>{escape(item)}</li>" for item in guidance)
        + f"</ul><h2>What to do after a suspicious click</h2><p>{escape(after_click)}</p>"
        "<p>You do not need to reply or sign in from this email. Your security team can help if you have questions.</p>"
        "</body></html>"
    )
    headers = {"X-BreachSim-Training": "post-click"}
    if sender.provider != EmailProviderKind.MICROSOFT_GRAPH:
        headers["Auto-Submitted"] = "auto-generated"
    return EmailEnvelope(
        recipient=employee.email, sender_email=sender.sender_email, sender_name=sender.sender_name,
        subject=f"BreachSim security training after your {channel.value.upper()} simulation",
        text_body=text_body, html_body=html_body,
        idempotency_key=f"training-email:{event.landing_token_id}",
        headers=headers,
    )


def _error_code(value: str) -> str:
    return value if re.fullmatch(r"[a-zA-Z0-9_.-]{1,128}", value or "") else "provider_error"


def process_training_email(source_event_id: str | UUID) -> str:
    """Deliver through the tenant's current sender without accessing outbox rows."""
    with SessionLocal() as db:
        event = db.query(EventLog).filter_by(id=UUID(str(source_event_id))).with_for_update().first()
        if event is None:
            return "missing"
        status = (event.event_metadata or {}).get("training_email_status")
        if status in _TERMINAL:
            return status
        if status == "sending":
            _metadata(event, training_email_status="unknown", training_email_error_code="worker_handoff_unconfirmed")
            db.commit()
            return "unknown"
        context = _context(db, event)
        if context is None or not _eligible(db, context[3], context[4]):
            _metadata(event, training_email_status="suppressed", training_email_error_code="recipient_no_longer_eligible")
            db.commit()
            return "suppressed"
        _, _, campaign, employee, org = context
        sender = _sender(db, campaign, org)
        if sender is None:
            _metadata(event, training_email_status="unavailable", training_email_error_code="training_sender_unavailable")
            db.commit()
            raise ProviderError("Training email sender is unavailable", code="training_sender_unavailable", retryable=True)
        envelope = _envelope(event=event, campaign=campaign, employee=employee, org=org, sender=sender)
        provider = provider_for_connection(sender)
        _metadata(
            event, training_email_status="sending", training_email_started_at=datetime.now(timezone.utc).isoformat(),
            training_email_connection_id=str(sender.id), training_email_error_code=None,
        )
        db.commit()
        try:
            result = provider.send(envelope)
        except ProviderError as exc:
            new_status = "unknown" if exc.outcome_unknown else "queued" if exc.retryable else "failed"
            _metadata(event, training_email_status=new_status, training_email_error_code=_error_code(exc.code))
            db.commit()
            if exc.retryable and not exc.outcome_unknown:
                raise ProviderError("Training email submission will be retried", code=_error_code(exc.code), retryable=True,
                                    retry_after_seconds=exc.retry_after_seconds) from None
            return new_status
        except Exception:
            _metadata(event, training_email_status="unknown", training_email_error_code="provider_handoff_unconfirmed")
            db.commit()
            return "unknown"
        final_status = "accepted" if result.accepted else "failed"
        _metadata(
            event, training_email_status=final_status,
            training_email_accepted_at=datetime.now(timezone.utc).isoformat() if result.accepted else None,
            training_email_provider_message_id=result.provider_message_id,
            training_email_error_code=None if result.accepted else "provider_not_accepted",
        )
        db.commit()
        return final_status
