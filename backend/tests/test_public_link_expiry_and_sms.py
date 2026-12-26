from __future__ import annotations

import secrets
import uuid
from datetime import datetime, timedelta, timezone

from app.core.config import Settings, settings
from app.db.session import SessionLocal
from app.models.entities import (
    Campaign,
    DeliveryAttempt,
    Employee,
    EventLog,
    LandingToken,
    QrAssetToken,
    TrainingAssignment,
    User,
)
from app.models.enums import Channel, ConsentStatus, DeliveryStatus, EmployeeStatus, EventType
from app.services.delivery import entry_url
from app.services.public_tokens import hash_token_secret, issue_public_token


def _issued_link(*, channel: Channel, sandbox: bool = False, age_days: int = 0):
    issued_at = datetime.now(timezone.utc) - timedelta(days=age_days)
    with SessionLocal() as db:
        admin = db.query(User).filter_by(email="admin@breachsim-lab.com").one()
        employee = Employee(
            organization_id=admin.organization_id,
            employee_id=f"link-test-{uuid.uuid4().hex}",
            full_name="Link Test Employee",
            email=f"link-{uuid.uuid4().hex}@example.org",
            phone="+923001234567",
            role_title="Analyst",
            status=EmployeeStatus.ACTIVE,
            consent_status=ConsentStatus.CONSENTED,
        )
        campaign = Campaign(
            organization_id=admin.organization_id,
            created_by_user_id=admin.id,
            name=f"Link test {uuid.uuid4().hex}",
            channel=channel,
            sandbox_mode=sandbox,
        )
        db.add_all([employee, campaign])
        db.flush()
        attempt = DeliveryAttempt(
            campaign_id=campaign.id,
            employee_id=employee.id,
            channel=channel,
            status=DeliveryStatus.SANDBOXED if sandbox else DeliveryStatus.DELIVERED,
            sandbox_mode=sandbox,
            preview_payload={},
        )
        db.add(attempt)
        db.flush()
        token_value = secrets.token_urlsafe(32)
        token = LandingToken(
            delivery_attempt_id=attempt.id,
            employee_id=employee.id,
            campaign_id=campaign.id,
            token=token_value,
            landing_type=channel.value,
            created_at=issued_at,
            expires_at=issued_at + timedelta(days=30),
        )
        db.add(token)
        db.commit()
        return token_value, employee.id, campaign.id, token.id


def test_live_sms_entry_scores_once_without_assigning_a_lesson(client):
    token, employee_id, campaign_id, landing_id = _issued_link(channel=Channel.SMS)
    page = client.get(f"/api/v1/public/training/{token}")
    assert page.status_code == 200
    assert page.json()["entry_redirect_path"] == f"/s/{token}"

    # Browser claims cannot create the risky event before a server redirect.
    claim = client.post(f"/api/v1/public/training/{token}/events", json={"event_type": "clicked_link"})
    assert claim.status_code == 422
    for _ in range(2):
        opened = client.get(f"/s/{token}", follow_redirects=False)
        assert opened.status_code == 302
        assert opened.headers["location"].endswith(f"/training/{token}?entry=sms")

    duplicate = client.post(f"/api/v1/public/training/{token}/events", json={"event_type": "clicked_link"})
    assert duplicate.status_code == 200 and duplicate.json()["duplicate"] is True
    with SessionLocal() as db:
        clicks = db.query(EventLog).filter_by(landing_token_id=landing_id, event_type=EventType.CLICKED_LINK).all()
        assert len(clicks) == 1
        assert clicks[0].channel == Channel.SMS
        assert clicks[0].employee_id == employee_id and clicks[0].campaign_id == campaign_id
        assert db.get(Employee, employee_id).risk_score == 20
        assert db.query(TrainingAssignment).filter_by(employee_id=employee_id, campaign_id=campaign_id).count() == 0


def test_sms_sandbox_and_opted_out_employee_do_not_gain_risk(client):
    sandbox_token, sandbox_employee_id, _, _ = _issued_link(channel=Channel.SMS, sandbox=True)
    page = client.get(f"/api/v1/public/training/{sandbox_token}")
    assert page.status_code == 200 and page.json()["entry_redirect_path"] is None
    assert client.get(f"/s/{sandbox_token}", follow_redirects=False).status_code == 404
    with SessionLocal() as db:
        assert db.get(Employee, sandbox_employee_id).risk_score == 0

    token, employee_id, _, landing_id = _issued_link(channel=Channel.SMS)
    with SessionLocal() as db:
        db.get(Employee, employee_id).consent_status = ConsentStatus.OPTED_OUT
        db.commit()
    assert client.get(f"/s/{token}", follow_redirects=False).status_code == 302
    with SessionLocal() as db:
        assert db.get(Employee, employee_id).risk_score == 0
        assert db.query(EventLog).filter_by(landing_token_id=landing_id, event_type=EventType.CLICKED_LINK).count() == 0


def test_existing_live_email_link_redirects_to_server_entry_once(client):
    token, employee_id, _, landing_id = _issued_link(channel=Channel.EMAIL)
    page = client.get(f"/api/v1/public/training/{token}")
    assert page.status_code == 200 and page.json()["entry_redirect_path"] == f"/l/{token}"
    assert client.get(f"/l/{token}", follow_redirects=False).status_code == 302
    assert client.get(f"/l/{token}", follow_redirects=False).status_code == 302
    with SessionLocal() as db:
        assert db.query(EventLog).filter_by(landing_token_id=landing_id, event_type=EventType.CLICKED_LINK).count() == 1
        assert db.get(Employee, employee_id).risk_score == 20


def test_old_links_and_qr_assets_expire_at_fifteen_days(client):
    for channel in (Channel.EMAIL, Channel.SMS, Channel.QR):
        token, _, _, _ = _issued_link(channel=channel, age_days=16)
        assert client.get(f"/api/v1/public/training/{token}").status_code == 410
        entry = "l" if channel == Channel.EMAIL else "s" if channel == Channel.SMS else "q"
        assert client.get(f"/{entry}/{token}", follow_redirects=False).status_code == 410

    token, _, _, landing_id = _issued_link(channel=Channel.QR)
    asset_key = issue_public_token()
    old = datetime.now(timezone.utc) - timedelta(days=16)
    with SessionLocal() as db:
        db.add(QrAssetToken(
            landing_token_id=landing_id,
            public_id=asset_key.public_id,
            secret_hash=hash_token_secret(asset_key.secret),
            qr_payload_ciphertext=f"https://example.test/q/{token}",
            created_at=old,
            expires_at=old + timedelta(days=30),
        ))
        db.commit()
    assert client.get(f"/qr-assets/{asset_key.value}.png").status_code == 410


def test_new_link_ttl_is_capped_even_with_old_configuration(monkeypatch):
    assert Settings(campaign_token_ttl_days=30).campaign_token_ttl_days == 15
    monkeypatch.setattr(settings, "public_dev_base_url", "http://localhost:8000/api/v1/public")
    assert entry_url(Channel.SMS, "test-token") == "http://localhost:8000/api/v1/public/s/test-token"
