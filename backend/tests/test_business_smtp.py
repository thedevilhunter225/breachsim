from __future__ import annotations

import re
import smtplib
import ssl
import uuid
from datetime import datetime, timedelta, timezone
from io import BytesIO
from unittest.mock import MagicMock, Mock
from urllib.parse import urlsplit

import pytest
import zxingcpp
from PIL import Image
from sqlalchemy import String, cast, select

from app.core.config import settings
from app.db.session import SessionLocal
from app.models.entities import (
    AuditLog,
    Campaign,
    DeliveryAttempt,
    EmailConnection,
    Employee,
    EventLog,
    Organization,
    OrganizationDomain,
    OutboxEvent,
    Policy,
)
from app.models.enums import (
    ConsentStatus,
    DeliveryStatus,
    DomainPurpose,
    EmailProviderKind,
    EventType,
    VerificationStatus,
)
from app.services.campaign_runs import process_delivery_attempt
from app.services.email_providers import EmailEnvelope, ProviderError, provider_for_connection
from app.services.scoring import WEIGHTS
from tests.test_enterprise_email_qr import _approved_campaign, _fresh_tracking_pair, _verify_domain


def _config():
    return {
        "provider": "business_smtp",
        "display_name": "Hostinger business email",
        "sender_name": "Test sender",
        "sender_email": f"training-{uuid.uuid4().hex[:8]}@example.org",
        "smtp_host": "smtp.hostinger.com",
        "smtp_password": "test-mailbox-secret",
    }


@pytest.fixture
def smtp_transport(monkeypatch):
    session = MagicMock(spec=smtplib.SMTP)
    session.__enter__.return_value = session
    session.send_message.return_value = {}
    factory = Mock(return_value=session)
    monkeypatch.setattr(smtplib, "SMTP", factory)
    monkeypatch.setattr("app.api.routes.enterprise._dns_txt", lambda name: [])
    return factory, session


def _create(client, headers, config):
    response = client.post("/api/v1/email-connections", headers=headers, json=config)
    assert response.status_code == 201, response.text
    assert config["smtp_password"] not in response.text
    assert "smtp_password" not in response.json()
    return response.json()


def test_connection_lifecycle_and_tenant_isolation(client, admin_headers, manager_headers, smtp_transport):
    config = _config()
    endpoint = "/api/v1/email-connections"
    assert client.post(endpoint, headers=manager_headers, json=config).status_code == 403
    disallowed = client.post(endpoint, headers=admin_headers, json={**config, "smtp_host": "localhost"})
    assert disallowed.status_code == 422
    assert config["smtp_password"] not in disallowed.text
    _, session = smtp_transport
    session.login.assert_not_called()

    connection = _create(client, admin_headers, config)
    assert connection["smtp_host"] == config["smtp_host"]
    assert connection["status"] == "pending"
    connection_id = uuid.UUID(connection["id"])
    url = f"{endpoint}/{connection_id}"
    with SessionLocal() as db:
        stored = db.scalar(select(cast(EmailConnection.smtp_password, String)).where(EmailConnection.id == connection_id))
        assert stored and config["smtp_password"] not in stored
        audits = db.query(AuditLog).filter_by(resource_id=str(connection_id)).all()
        assert audits and all(config["smtp_password"] not in str(row.details) for row in audits)
        other_org = Organization(name="Another SMTP tenant", slug=f"another-{uuid.uuid4().hex}", timezone="UTC")
        db.add(other_org)
        db.flush()
        other_connection = EmailConnection(
            organization_id=other_org.id, provider=EmailProviderKind.BUSINESS_SMTP,
            display_name="Isolated", sender_name="Isolated", sender_email="isolated@example.org",
            smtp_host=config["smtp_host"], smtp_password="other-test-secret",
        )
        db.add(other_connection)
        db.commit()
        foreign_id = str(other_connection.id)
    listed = client.get(endpoint, headers=admin_headers)
    assert "smtp_password" not in listed.text and config["smtp_password"] not in listed.text
    assert foreign_id not in listed.text
    for action in ("health", "test", "revoke"):
        assert client.post(f"{endpoint}/{foreign_id}/{action}", headers=admin_headers).status_code == 404
    assert session.login.call_count == 0

    _verify_domain(client, admin_headers, hostname="example.org", purpose="sender")
    health = client.post(f"{url}/health", headers=admin_headers)
    assert health.status_code == 200, health.text
    assert health.json()["provider_authorized"]
    assert health.json()["connection"]["status"] == "healthy"
    assert session.starttls.call_args.kwargs["context"].verify_mode == ssl.CERT_REQUIRED
    assert session.starttls.call_args.kwargs["context"].check_hostname
    session.login.assert_called_once_with(config["sender_email"], config["smtp_password"])
    session.send_message.assert_not_called()

    test_send = client.post(f"{url}/test", headers=admin_headers)
    assert test_send.status_code == 200, test_send.text
    message = session.send_message.call_args.args[0]
    assert str(message["To"]) == config["sender_email"]
    assert "BreachSim" in str(message["Subject"])
    assert client.post(f"{url}/revoke", headers=admin_headers).json()["status"] == "revoked"
    with SessionLocal() as db:
        assert not db.get(EmailConnection, connection_id).smtp_password
    calls = session.login.call_count
    for action in ("health", "test"):
        assert client.post(f"{url}/{action}", headers=admin_headers).status_code >= 400
    assert session.login.call_count == calls
    renewed = _create(client, admin_headers, {**config, "smtp_password": "rotated-test-mailbox-secret"})
    assert renewed["status"] == "pending"


def test_disconnect_after_submission_is_ambiguous_and_secret_stays_private(smtp_transport):
    _, session = smtp_transport
    config = _config()
    connection = EmailConnection(
        provider=EmailProviderKind.BUSINESS_SMTP, sender_email=config["sender_email"],
        smtp_host=config["smtp_host"], smtp_password=config["smtp_password"], sender_name="Test",
    )
    provider = provider_for_connection(connection)
    custom = EmailEnvelope(recipient=config["sender_email"], sender_email=config["sender_email"],
                           sender_name="Test", subject="Calendar", text_body="Meeting", html_body="<p>Meeting</p>",
                           idempotency_key="unused")
    # A campaign draft is submitted as-is; only the connection health probe needs the notice.
    assert provider.send(custom).accepted
    with pytest.raises(ProviderError):
        provider.send_verification(config["sender_email"], landing_url="https://example.org/arbitrary")
    # The rejected destination is caught before a session is opened.
    assert session.login.call_count == 1
    session.send_message.side_effect = smtplib.SMTPServerDisconnected(config["smtp_password"])
    with pytest.raises(ProviderError) as error:
        provider.send_verification(config["sender_email"])
    assert error.value.outcome_unknown and not error.value.retryable
    assert config["smtp_password"] not in str(error.value)


def _smtp_campaign(client, admin_headers, monkeypatch, channel):
    employee, control = _fresh_tracking_pair(client, admin_headers)
    config = _config()
    connection = _create(client, admin_headers, config)
    for purpose in ("sender", "recipient"):
        _verify_domain(client, admin_headers, hostname="example.org", purpose=purpose)
    landing_domain = _verify_domain(client, admin_headers, hostname="training.example.org", purpose="landing")
    health = client.post(f"/api/v1/email-connections/{connection['id']}/health", headers=admin_headers)
    assert health.json()["provider_authorized"], health.text
    monkeypatch.setattr(settings, "public_dev_base_url", f"https://{landing_domain['hostname']}")
    counter = Mock()
    counter.eval.return_value = [1, 1, 1]
    monkeypatch.setattr("redis.Redis.from_url", lambda *args, **kwargs: counter)
    _, campaign = _approved_campaign(
        client, admin_headers, channel=channel, sandbox_mode=False, landing_domain_id=landing_domain["id"],
        email_connection_id=connection["id"], employees=[employee],
    )
    return campaign, config, landing_domain, employee, control


@pytest.mark.parametrize(("channel", "event"), [("email", EventType.CLICKED_LINK), ("qr", EventType.SCANNED_QR)])
def test_verified_campaign_delivery_and_tracking(client, admin_headers, monkeypatch, smtp_transport, channel, event):
    _, session = smtp_transport
    campaign, config, landing_domain, employee, control = _smtp_campaign(client, admin_headers, monkeypatch, channel)
    with SessionLocal() as db:
        version = db.get(Campaign, uuid.UUID(campaign)).scenario_links[0].scenario.versions[-1]
        original_subject = version.subject
    headers = {**admin_headers, "Idempotency-Key": f"verify-{uuid.uuid4()}"}
    run_path = f"/api/v1/campaigns/{campaign}/runs"
    run = client.post(run_path, headers=headers, json={})
    assert run.status_code == 202, run.text
    assert run.json()["accepted_count"] == 1, run.text
    assert run.json()["id"] == client.post(run_path, headers=headers, json={}).json()["id"]
    session.send_message.assert_called_once()
    message = session.send_message.call_args.args[0]
    assert str(message["To"]) == employee["email"]
    assert config["sender_email"] in str(message["From"])
    # The approved draft is what lands in the mailbox, not a fixed verification notice.
    assert str(message["Subject"]) == original_subject
    html = message.get_body(preferencelist=("html",)).get_content()
    greeting = f"Hi {employee['full_name'].split()[0]},"
    assert greeting in html
    plain = message.get_body(preferencelist=("plain",)).get_content()
    assert greeting in plain
    entry_url = re.search(r'href="([^"]+)"', html).group(1)
    assert urlsplit(entry_url).hostname == landing_domain["hostname"]
    if channel == "qr":
        asset_url = re.search(r'src="([^"]+)"', html).group(1)
        image = client.get("/api/v1/public" + urlsplit(asset_url).path)
        assert image.status_code == 200
        assert zxingcpp.read_barcode(Image.open(BytesIO(image.content)).convert("RGB")).text == entry_url
    assert urlsplit(entry_url).path.startswith("/q/" if channel == "qr" else "/l/")
    with SessionLocal() as db:
        preview = db.query(DeliveryAttempt).filter_by(campaign_id=uuid.UUID(campaign)).one().preview_payload
        assert preview["subject"] == str(message["Subject"])
        # A QR message carries the code instead of a button.
        assert ("Scan the QR code" if channel == "qr" else preview["cta_text"]) in html
        assert "Reference:" in html
        assert preview["body_text"].split("\n")[0] == "Hi {{first_name}},"
        assert entry_url not in str(preview) and employee["email"] not in str(preview)
        assert db.get(Employee, uuid.UUID(employee["id"])).risk_score == 0
    for _ in range(2):
        assert client.get("/api/v1/public" + urlsplit(entry_url).path, follow_redirects=False).status_code == 302
    token = urlsplit(entry_url).path.rsplit("/", 1)[1]
    landing = client.get(f"/api/v1/public/training/{token}").json()
    assert landing["assessment_only"] is True and "scenario" not in landing
    with SessionLocal() as db:
        tracked = db.query(EventLog).filter_by(campaign_id=uuid.UUID(campaign), event_type=event).one()
        assert str(tracked.employee_id) == employee["id"]
        assert db.get(Employee, tracked.employee_id).risk_score == WEIGHTS[event]
        assert db.get(Employee, uuid.UUID(control["id"])).risk_score == 0


def test_optout_after_smtp_submission_prevents_scoring(client, admin_headers, monkeypatch, smtp_transport):
    _, session = smtp_transport
    campaign, _, _, employee, _ = _smtp_campaign(client, admin_headers, monkeypatch, "email")
    response = client.post(
        f"/api/v1/campaigns/{campaign}/runs",
        headers={**admin_headers, "Idempotency-Key": f"optout-{uuid.uuid4()}"}, json={},
    )
    assert response.status_code == 202 and response.json()["accepted_count"] == 1
    with SessionLocal() as db:
        db.get(Employee, uuid.UUID(employee["id"])).consent_status = ConsentStatus.OPTED_OUT
        db.commit()
    html = session.send_message.call_args.args[0].get_body(preferencelist=("html",)).get_content()
    link = re.search(r'href="([^"]+)"', html).group(1)
    assert client.get("/api/v1/public" + urlsplit(link).path, follow_redirects=False).status_code == 302
    with SessionLocal() as db:
        assert db.get(Employee, uuid.UUID(employee["id"])).risk_score == 0
        assert db.query(EventLog).filter_by(campaign_id=uuid.UUID(campaign), event_type=EventType.CLICKED_LINK).count() == 0


def test_smtp_legacy_routes_share_run_and_worker_rechecks_sender_domain(client, admin_headers, monkeypatch, smtp_transport):
    _, session = smtp_transport
    campaign, config, *_ = _smtp_campaign(client, admin_headers, monkeypatch, "email")
    monkeypatch.setattr("app.api.routes.campaigns.dispatch_outbox", lambda: 0)
    headers = {**admin_headers, "Idempotency-Key": f"legacy-{uuid.uuid4()}"}
    path = f"/api/v1/campaigns/{campaign}/deliver"
    assert client.post(path, headers=admin_headers).status_code == 422
    first = client.post(path, headers=headers)
    repeated = client.post(f"{path}-email", headers=headers)
    assert first.status_code == repeated.status_code == 200
    assert first.json()[0]["id"] == repeated.json()[0]["id"]
    with SessionLocal() as db:
        attempt = db.get(DeliveryAttempt, uuid.UUID(first.json()[0]["id"]))
        sender = db.query(OrganizationDomain).filter_by(
            hostname=config["sender_email"].split("@")[1], purpose=DomainPurpose.SENDER,
            organization_id=attempt.campaign_run.organization_id,
        ).one()
        sender.status = VerificationStatus.PENDING
        db.flush()
        process_delivery_attempt(db, attempt.id)
        assert attempt.status == DeliveryStatus.FAILED and attempt.last_error_code == "verification_configuration_unavailable"
        sender.status = VerificationStatus.ACTIVE
        db.commit()
    session.send_message.assert_not_called()


def test_switching_live_sender_requires_approval_of_new_delivery_settings(client, admin_headers, monkeypatch, smtp_transport):
    campaign, *_ = _smtp_campaign(client, admin_headers, monkeypatch, "email")
    path = f"/api/v1/campaigns/{campaign}"
    sender = client.get(path, headers=admin_headers).json()["email_connection_id"]
    same = client.patch(path, headers=admin_headers, json={"email_connection_id": sender})
    assert same.status_code == 200 and same.json()["status"] == "approved"
    other = client.post("/api/v1/email-connections", headers=admin_headers, json=_config())
    assert other.status_code == 201
    changed = client.patch(path, headers=admin_headers, json={"email_connection_id": other.json()["id"]})
    assert changed.status_code == 200 and changed.json()["status"] == "pending_approval"


def test_worker_loss_after_handoff_never_resends(client, admin_headers, monkeypatch, smtp_transport):
    _, session = smtp_transport
    campaign, *_ = _smtp_campaign(client, admin_headers, monkeypatch, "email")
    # A non-SMTP exception interrupts the worker before it can persist the result.
    session.send_message.side_effect = RuntimeError("worker terminated")
    headers = {**admin_headers, "Idempotency-Key": f"verify-{uuid.uuid4()}"}
    run = client.post(f"/api/v1/campaigns/{campaign}/runs", headers=headers, json={})
    assert run.status_code == 202, run.text
    with SessionLocal() as db:
        attempt = db.query(DeliveryAttempt).filter_by(campaign_id=uuid.UUID(campaign)).one()
        assert attempt.status == DeliveryStatus.PROCESSING
        assert attempt.last_error_code == "smtp_submitting"
        watchdog = db.query(OutboxEvent).filter_by(aggregate_id=attempt.id, aggregate_type="delivery_attempt").one()
        assert watchdog.available_at == attempt.next_attempt_at
        assert process_delivery_attempt(db, attempt.id).status == DeliveryStatus.PROCESSING
        attempt.next_attempt_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        db.commit()
        assert process_delivery_attempt(db, attempt.id).status == DeliveryStatus.UNKNOWN
        db.commit()
        assert attempt.campaign_run.unknown_count == 1
        assert process_delivery_attempt(db, attempt.id).status == DeliveryStatus.UNKNOWN
    session.send_message.assert_called_once()


@pytest.mark.parametrize("channel", ["email", "qr"])
@pytest.mark.parametrize("saved_cap", [0, 1])
def test_retired_launch_controls_do_not_block_delivery_but_schedules_and_retries_do(
    client, admin_headers, monkeypatch, smtp_transport, channel, saved_cap,
):
    _, session = smtp_transport
    campaign, *_ = _smtp_campaign(client, admin_headers, monkeypatch, channel)
    monkeypatch.setattr("app.api.routes.campaigns.dispatch_outbox", lambda: 0)
    with SessionLocal() as db:
        organization_id = db.get(Campaign, uuid.UUID(campaign)).organization_id
        policy = db.query(Policy).filter_by(organization_id=organization_id).one()
        policy.maximum_frequency_per_employee = saved_cap
        # An empty legacy send window would have deferred every send.
        policy.working_hours_start = policy.working_hours_end = 0
        db.commit()
    scheduled_for = datetime.now(timezone.utc) + timedelta(hours=2)
    response = client.post(
        f"/api/v1/campaigns/{campaign}/runs",
        headers={**admin_headers, "Idempotency-Key": f"retired-controls-{uuid.uuid4()}"},
        json={"scheduled_for": scheduled_for.isoformat()},
    )
    assert response.status_code == 202, response.text
    assert response.json()["queued_count"] == 1
    assert response.json()["suppressed_count"] == 0
    with SessionLocal() as db:
        attempt = db.query(DeliveryAttempt).filter_by(campaign_id=uuid.UUID(campaign)).one()
        run = attempt.campaign_run
        assert not {
            "maximum_frequency_per_employee", "frequency_window_days",
            "working_hours_start", "working_hours_end",
        }.intersection(run.policy_snapshot)
        # An existing run can still carry the retired values in its audit snapshot.
        run.policy_snapshot = {
            **run.policy_snapshot,
            "maximum_frequency_per_employee": saved_cap,
            "working_hours_start": 0,
            "working_hours_end": 0,
        }
        process_delivery_attempt(db, attempt.id)
        assert attempt.status == DeliveryStatus.QUEUED
        assert attempt.next_attempt_at == run.scheduled_for
        session.send_message.assert_not_called()

        attempt.last_error_code = "outside_working_hours"
        attempt.next_attempt_at = datetime.now(timezone.utc) + timedelta(hours=3)
        process_delivery_attempt(db, attempt.id)
        assert attempt.next_attempt_at == run.scheduled_for
        session.send_message.assert_not_called()

        run.scheduled_for = datetime.now(timezone.utc) - timedelta(seconds=1)
        retry_at = datetime.now(timezone.utc) + timedelta(minutes=5)
        attempt.next_attempt_at = retry_at
        attempt.last_error_code = "provider_temporarily_unavailable"
        process_delivery_attempt(db, attempt.id)
        assert attempt.status == DeliveryStatus.QUEUED
        assert attempt.next_attempt_at == retry_at
        session.send_message.assert_not_called()

        attempt.last_error_code = "outside_working_hours"
        process_delivery_attempt(db, attempt.id)
        assert attempt.status == DeliveryStatus.ACCEPTED
        assert attempt.next_attempt_at is None
        assert attempt.last_error_code is None
        session.send_message.assert_called_once()


@pytest.mark.parametrize("channel", ["email", "qr"])
def test_retired_launch_controls_keep_worker_consent_enforcement(
    client, admin_headers, monkeypatch, smtp_transport, channel,
):
    _, session = smtp_transport
    campaign, _, _, employee, _ = _smtp_campaign(client, admin_headers, monkeypatch, channel)
    monkeypatch.setattr("app.api.routes.campaigns.dispatch_outbox", lambda: 0)
    response = client.post(
        f"/api/v1/campaigns/{campaign}/runs",
        headers={**admin_headers, "Idempotency-Key": f"retired-controls-consent-{uuid.uuid4()}"},
        json={},
    )
    assert response.status_code == 202 and response.json()["queued_count"] == 1, response.text
    with SessionLocal() as db:
        db.get(Employee, uuid.UUID(employee["id"])).consent_status = ConsentStatus.OPTED_OUT
        db.commit()
        attempt = db.query(DeliveryAttempt).filter_by(campaign_id=uuid.UUID(campaign)).one()
        process_delivery_attempt(db, attempt.id)
        assert attempt.status == DeliveryStatus.SUPPRESSED
        assert attempt.last_error_code == "recipient_no_longer_eligible"
    session.send_message.assert_not_called()
