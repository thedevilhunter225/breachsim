from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.core.config import settings
from app.db.session import SessionLocal
from app.models.entities import (
    Campaign,
    EmailConnection,
    Employee,
    EventLog,
    LandingToken,
    Organization,
    OutboxEvent,
    QrAssetToken,
    User,
)
from app.models.enums import (
    Channel,
    ConnectionStatus,
    ConsentStatus,
    EmailProviderKind,
    EventType,
    OutboxStatus,
)
from app.services import training_email
from app.services.campaign_runs import dispatch_outbox
from app.services.email_providers import ProviderError, SendResult
from app.services.events import create_event
from app.services.public_tokens import hash_token_secret, issue_public_token
from app.services.scoring import recalculate_employee_risk
from tests.test_public_link_expiry_and_sms import _issued_link


@pytest.fixture()
def training_sender(client, monkeypatch):
    """Exercise the real HTTP, transaction, and outbox path with no network."""
    sender_email = "training@training-route-tests.example.org"
    with SessionLocal() as db:
        admin = db.query(User).filter_by(email="admin@breachsim-lab.com").one()
        org = db.get(Organization, admin.organization_id)
        original_from = org.smtp_from_email
        org.smtp_from_email = sender_email
        connection = db.query(EmailConnection).filter_by(
            organization_id=org.id,
            provider=EmailProviderKind.BUSINESS_SMTP,
            sender_email=sender_email,
        ).first()
        if connection is None:
            connection = EmailConnection(
                organization_id=org.id,
                provider=EmailProviderKind.BUSINESS_SMTP,
                display_name="Training route test sender",
                sender_email=sender_email,
                sender_name="BreachSim Training",
            )
            db.add(connection)
        connection.status = ConnectionStatus.HEALTHY
        connection.revoked_at = None
        db.commit()
        connection_id, organization_id = connection.id, org.id

    state = SimpleNamespace(messages=[], error=None, connection_id=connection_id)

    class Provider:
        def send(self, envelope):
            state.messages.append(envelope)
            if state.error is not None:
                raise state.error
            return SendResult(accepted=True, provider_message_id="test-training-message")

    monkeypatch.setattr(training_email, "provider_for_connection", lambda connection: Provider())
    monkeypatch.setattr(settings, "email_delivery_backend", "database")
    yield state
    with SessionLocal() as db:
        db.get(Organization, organization_id).smtp_from_email = original_from
        db.get(EmailConnection, connection_id).status = ConnectionStatus.REVOKED
        db.commit()


def _messages_for(sender, employee_id):
    with SessionLocal() as db:
        email = db.get(Employee, employee_id).email
    return [message for message in sender.messages if message.recipient == email]


def _outbox_for(db, landing_id):
    return db.query(OutboxEvent).filter_by(
        aggregate_type="training_email", aggregate_id=landing_id,
        event_type=training_email.TRAINING_EMAIL_EVENT_TYPE,
    )


@pytest.mark.parametrize(
    "channel,entry,event_type,score,guidance",
    [
        (Channel.EMAIL, "l", EventType.CLICKED_LINK, 20, "sender's full email address"),
        (Channel.SMS, "s", EventType.CLICKED_LINK, 20, "urgent text messages"),
        (Channel.QR, "q", EventType.SCANNED_QR, 15, "Preview the destination address"),
    ],
)
def test_live_entry_sends_one_channel_specific_training_email(
    client, training_sender, channel, entry, event_type, score, guidance,
):
    token, employee_id, campaign_id, landing_id = _issued_link(channel=channel)
    with SessionLocal() as db:
        db.get(Campaign, campaign_id).email_connection_id = training_sender.connection_id
        db.commit()

    for _ in range(2):
        response = client.get(f"/{entry}/{token}", follow_redirects=False)
        assert response.status_code == 302
        assert response.headers["location"].endswith(f"/training/{token}?entry={channel.value}")

    messages = _messages_for(training_sender, employee_id)
    assert len(messages) == 1
    message = messages[0]
    assert message.sender_email == "training@training-route-tests.example.org"
    assert "Link Test Employee" in message.text_body
    assert guidance in message.text_body
    assert "How to protect yourself" in message.text_body
    assert "What to do after a suspicious click" in message.text_body
    assert "How to protect yourself" in message.html_body
    assert message.headers["Auto-Submitted"] == "auto-generated"
    assert message.idempotency_key == f"training-email:{landing_id}"
    with SessionLocal() as db:
        events = db.query(EventLog).filter_by(landing_token_id=landing_id, event_type=event_type).all()
        assert len(events) == 1
        assert events[0].channel == channel
        assert events[0].event_metadata["training_email_status"] == "accepted"
        assert db.get(Employee, employee_id).risk_score == score
        assert _outbox_for(db, landing_id).count() == 1
        assert _outbox_for(db, landing_id).one().status == OutboxStatus.PUBLISHED


def test_existing_click_gets_one_followup_without_adding_risk(client, training_sender):
    token, employee_id, campaign_id, landing_id = _issued_link(channel=Channel.SMS)
    with SessionLocal() as db:
        employee = db.get(Employee, employee_id)
        landing = db.get(LandingToken, landing_id)
        create_event(
            db, organization_id=employee.organization_id, employee_id=employee_id,
            campaign_id=campaign_id, delivery_attempt_id=landing.delivery_attempt_id,
            landing_token_id=landing_id, event_type=EventType.CLICKED_LINK, channel=Channel.SMS,
        )
        recalculate_employee_risk(db, employee)
        db.commit()
        assert employee.risk_score == 20

    assert client.get(f"/s/{token}", follow_redirects=False).status_code == 302
    assert client.post(
        f"/api/v1/public/training/{token}/events", json={"event_type": "clicked_link"},
    ).json()["duplicate"] is True
    assert len(_messages_for(training_sender, employee_id)) == 1
    with SessionLocal() as db:
        assert db.get(Employee, employee_id).risk_score == 20
        assert _outbox_for(db, landing_id).count() == 1


@pytest.mark.parametrize("kind", ["expired", "sandbox", "opted_out"])
@pytest.mark.parametrize("channel,entry", [(Channel.EMAIL, "l"), (Channel.SMS, "s"), (Channel.QR, "q")])
def test_ineligible_entry_does_not_send_training(client, training_sender, kind, channel, entry):
    token, employee_id, _, landing_id = _issued_link(
        channel=channel, sandbox=kind == "sandbox", age_days=16 if kind == "expired" else 0,
    )
    if kind == "opted_out":
        with SessionLocal() as db:
            db.get(Employee, employee_id).consent_status = ConsentStatus.OPTED_OUT
            db.commit()
    response = client.get(f"/{entry}/{token}", follow_redirects=False)
    assert response.status_code == (410 if kind == "expired" else 404 if kind == "sandbox" and channel == Channel.SMS else 302)
    assert _messages_for(training_sender, employee_id) == []
    with SessionLocal() as db:
        assert _outbox_for(db, landing_id).count() == 0


def test_training_page_visit_and_qr_image_do_not_trigger_email(client, training_sender):
    token, employee_id, _, landing_id = _issued_link(channel=Channel.QR)
    asset_key = issue_public_token()
    now = datetime.now(timezone.utc)
    with SessionLocal() as db:
        db.add(QrAssetToken(
            landing_token_id=landing_id, public_id=asset_key.public_id,
            secret_hash=hash_token_secret(asset_key.secret),
            qr_payload_ciphertext=f"https://example.org/q/{token}",
            created_at=now, expires_at=now + timedelta(days=15),
        ))
        db.commit()
    assert client.get(f"/api/v1/public/training/{token}").status_code == 200
    assert client.post(
        f"/api/v1/public/training/{token}/events", json={"event_type": "visited_landing_page"},
    ).status_code == 200
    assert client.get(f"/qr-assets/{asset_key.value}.png").status_code == 200
    assert _messages_for(training_sender, employee_id) == []
    with SessionLocal() as db:
        assert _outbox_for(db, landing_id).count() == 0
        assert db.get(Employee, employee_id).risk_score == 0


@pytest.mark.parametrize("backend", ["database", "rq", "service_bus"])
def test_retryable_sender_failure_preserves_click_and_defers_retry(
    client, training_sender, monkeypatch, backend,
):
    token, employee_id, _, landing_id = _issued_link(channel=Channel.SMS)
    training_sender.error = ProviderError(
        "Temporary training sender outage", code="temporary_outage", retryable=True,
        retry_after_seconds=300,
    )
    response = client.get(f"/s/{token}", follow_redirects=False)
    assert response.status_code == 302
    assert len(_messages_for(training_sender, employee_id)) == 1
    with SessionLocal() as db:
        source = db.query(EventLog).filter_by(landing_token_id=landing_id, event_type=EventType.CLICKED_LINK).one()
        assert source.event_metadata["training_email_status"] == "queued"
        assert db.get(Employee, employee_id).risk_score == 20
        queued = _outbox_for(db, landing_id).one()
        assert queued.status == OutboxStatus.PENDING
        assert queued.publish_attempts == 1
        available_at = queued.available_at.replace(tzinfo=timezone.utc) if queued.available_at.tzinfo is None else queued.available_at
        assert available_at > datetime.now(timezone.utc) + timedelta(seconds=250)
    monkeypatch.setattr(settings, "email_delivery_backend", backend)
    assert dispatch_outbox(event_type=training_email.TRAINING_EMAIL_EVENT_TYPE) == 0
    assert len(_messages_for(training_sender, employee_id)) == 1
