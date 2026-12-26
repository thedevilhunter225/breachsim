from __future__ import annotations

import hashlib
import hmac
import json
import os
import time
import uuid
from datetime import datetime, timedelta, timezone
from io import BytesIO
from urllib.parse import urlsplit

import pytest
import zxingcpp
from fastapi import HTTPException
from PIL import Image
from starlette.requests import Request

from app.api.routes import enterprise as enterprise_routes
from app.api.routes import public as public_routes
from app.db.session import SessionLocal
from app.models.entities import (
    Campaign,
    DeliveryAttempt,
    DeliverySuppression,
    EmailConnection,
    Employee,
    EventLog,
    LandingToken,
    Policy,
    QrAssetToken,
    Scenario,
    ScenarioVersion,
)
from app.models.enums import ConnectionStatus, DeliveryStatus, EventType
from app.services.campaign_approvals import require_campaign_delivery_scope
from app.services.scoring import WEIGHTS
from tests.conftest import login


def _approved_campaign(
    client,
    admin_headers,
    *,
    channel: str,
    sandbox_mode: bool,
    landing_domain_id: str | None = None,
    email_connection_id: str | None = None,
    employees: list[dict] | None = None,
):
    if employees is None:
        employees = client.get("/api/v1/employees", headers=admin_headers).json()[:1]
    employee = employees[0]
    scenario_response = client.post(
        "/api/v1/scenarios/generate",
        headers=admin_headers,
        json={
            "employee_id": employee["id"],
            "channel": channel,
            "theme": "qr verification" if channel == "qr" else "document review",
            "difficulty_level": "medium",
        },
    )
    assert scenario_response.status_code == 201, scenario_response.text
    scenario_id = scenario_response.json()["id"]
    reviewer = login(client, "reviewer@breachsim-lab.com", "Reviewer123!")
    assert client.post(f"/api/v1/scenarios/{scenario_id}/approve", headers=reviewer).status_code == 200

    response = client.post(
        "/api/v1/campaigns",
        headers=admin_headers,
        json={
            "name": f"Enterprise {channel} {uuid.uuid4().hex[:8]}",
            "channel": channel,
            "campaign_type": "one_time",
            "throttling_per_hour": 100,
            "target_employee_ids": [target["id"] for target in employees],
            "scenario_ids": [scenario_id],
            "requires_second_approval": False,
            "sandbox_mode": sandbox_mode,
            "learning_objective": "Verify the destination before continuing.",
            "landing_domain_id": landing_domain_id,
            "email_connection_id": email_connection_id,
        },
    )
    assert response.status_code == 201, response.text
    campaign_id = response.json()["id"]
    assert client.post(f"/api/v1/campaigns/{campaign_id}/request-approval", headers=admin_headers).status_code == 200
    approved = client.post(f"/api/v1/campaigns/{campaign_id}/approve", headers=admin_headers)
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "approved"
    return employee, campaign_id


def _verify_domain(client, admin_headers, *, hostname: str, purpose: str) -> dict:
    created = client.post(
        "/api/v1/orgs/current/domains",
        headers=admin_headers,
        json={"hostname": hostname, "purpose": purpose},
    )
    if created.status_code == 409:
        return next(
            domain
            for domain in client.get("/api/v1/orgs/current/domains", headers=admin_headers).json()
            if domain["hostname"] == hostname and domain["purpose"] == purpose
        )
    assert created.status_code == 201, created.text
    domain = created.json()
    verified = client.post(
        f"/api/v1/orgs/current/domains/{domain['id']}/verify",
        headers=admin_headers,
        json={"proof": domain["verification_value"]},
    )
    assert verified.status_code == 200, verified.text
    return verified.json()


def test_campaign_run_is_idempotent_and_preview_contains_no_recipient_pii(client, admin_headers):
    employee, campaign_id = _approved_campaign(
        client,
        admin_headers,
        channel="email",
        sandbox_mode=True,
    )
    headers = {**admin_headers, "Idempotency-Key": f"test-{uuid.uuid4()}"}
    first = client.post(f"/api/v1/campaigns/{campaign_id}/runs", headers=headers, json={})
    second = client.post(f"/api/v1/campaigns/{campaign_id}/runs", headers=headers, json={})
    assert first.status_code == 202, first.text
    assert second.status_code == 202, second.text
    assert first.json()["id"] == second.json()["id"]
    assert first.json()["target_count"] == 1

    with SessionLocal() as db:
        attempt = db.query(DeliveryAttempt).filter(
            DeliveryAttempt.campaign_run_id == uuid.UUID(first.json()["id"])
        ).one()
        serialized = str(attempt.preview_payload)
        assert employee["email"] not in serialized
        assert employee["full_name"] not in serialized
        assert "token" not in serialized.casefold()
        assert "http://" not in serialized and "https://" not in serialized


@pytest.mark.parametrize("channel", ["email", "qr"])
def test_inbox_test_copy_keeps_its_delivery_scope(client, admin_headers, monkeypatch, channel):
    _, campaign_id = _approved_campaign(client, admin_headers, channel=channel, sandbox_mode=True)
    with SessionLocal() as db:
        campaign = db.get(Campaign, uuid.UUID(campaign_id))
        scenario = db.get(Scenario, campaign.scenario_links[0].scenario_id)
        version = db.get(ScenarioVersion, scenario.current_version_id)
        version.rationale_metadata = {**version.rationale_metadata, "delivery_scope": "inbox_test"}
        campaign.sandbox_mode = False
        db.commit()

    monkeypatch.setattr("app.services.delivery._outbound_available", lambda *args: True)
    headers = {**admin_headers, "Idempotency-Key": f"inbox-{uuid.uuid4()}"}
    scheduled = client.post(f"/api/v1/campaigns/{campaign_id}/runs", headers=headers, json={})
    # The run path needs a worker connection, but no longer the inbox scope.
    assert scheduled.status_code == 409 and "healthy email connection" in scheduled.json()["detail"]
    delivered = client.post(f"/api/v1/campaigns/{campaign_id}/deliver", headers=headers, json={})
    assert delivered.status_code == 200, delivered.text
    with SessionLocal() as db:
        campaign = db.get(Campaign, uuid.UUID(campaign_id))
        scenario = db.get(Scenario, campaign.scenario_links[0].scenario_id)
        expected = db.get(ScenarioVersion, scenario.current_version_id).body_copy
    assert delivered.json()[0]["preview_payload"]["body_copy"] == expected


def test_inbox_test_scope_no_longer_blocks_launch():
    version = ScenarioVersion(
        body_copy="Hi {{first_name}},\n\nSample copy.", rationale_metadata={"delivery_scope": "inbox_test"},
    )
    require_campaign_delivery_scope(version)
    version.body_copy = "   "
    with pytest.raises(HTTPException):
        require_campaign_delivery_scope(version)


def _fresh_tracking_pair(client, admin_headers):
    employees = []
    for index in range(2):
        identifier = f"tracking-{uuid.uuid4().hex[:12]}"
        response = client.post("/api/v1/employees", headers=admin_headers, json={
            "employee_id": identifier, "full_name": f"Tracking Test {index + 1}",
            "email": f"{identifier}@example.org", "role_title": "Test operator", "consent_status": "consented",
        })
        assert response.status_code == 201, response.text
        employees.append(response.json())
    return employees


def _tracking_pair_tokens(db, run_id, employees):
    rows = db.query(DeliveryAttempt, LandingToken).join(
        LandingToken, LandingToken.delivery_attempt_id == DeliveryAttempt.id,
    ).filter(DeliveryAttempt.campaign_run_id == uuid.UUID(run_id)).all()
    assert len(rows) == 2
    for attempt, token in rows:
        assert attempt.employee_id == token.employee_id
        assert attempt.campaign_id == token.campaign_id
    by_employee = {token.employee_id: token for _, token in rows}
    first, second = [by_employee[uuid.UUID(employee["id"])] for employee in employees]
    assert first.token_public_id != second.token_public_id
    assert first.token_secret_ciphertext != second.token_secret_ciphertext
    return first, second


def _assert_tracking_attribution(first, second, expected_type, *, second_opened=False):
    with SessionLocal() as db:
        participants = [first, second] if second_opened else [first]
        events = db.query(EventLog).filter_by(campaign_id=first.campaign_id).all()
        assert len(events) == len(participants)
        attributed = {
            (event.employee_id, event.delivery_attempt_id, event.landing_token_id, event.event_type)
            for event in events
        }
        assert attributed == {
            (token.employee_id, token.delivery_attempt_id, token.id, expected_type) for token in participants
        }
        for token in participants:
            assert db.get(Employee, token.employee_id).risk_score == WEIGHTS[expected_type]
        if not second_opened:
            assert db.get(Employee, second.employee_id).risk_score == 0


def test_email_link_tracking_records_one_click_without_claiming_an_open(client, admin_headers):
    employees = _fresh_tracking_pair(client, admin_headers)
    employee_domain = employees[0]["email"].rsplit("@", 1)[1]
    _verify_domain(client, admin_headers, hostname=employee_domain, purpose="recipient")
    _verify_domain(client, admin_headers, hostname=employee_domain, purpose="sender")
    landing_domain = next(
        domain
        for domain in client.get("/api/v1/orgs/current/domains", headers=admin_headers).json()
        if domain["purpose"] == "landing" and domain["status"] == "active"
    )
    sender = f"training@{employee_domain}"
    connection_response = client.post(
        "/api/v1/email-connections",
        headers=admin_headers,
        json={
            "provider": "google_workspace",
            "display_name": "Email tracking test",
            "sender_email": sender,
            "sender_name": "Security Awareness",
            "delegated_subject": sender,
            "rate_limit_per_minute": 120,
        },
    )
    assert connection_response.status_code == 201, connection_response.text
    connection_id = connection_response.json()["id"]
    with SessionLocal() as db:
        connection = db.query(EmailConnection).filter(EmailConnection.id == uuid.UUID(connection_id)).one()
        connection.status = ConnectionStatus.HEALTHY
        connection.authorized_at = datetime.now(timezone.utc)
        db.commit()

    _, campaign_id = _approved_campaign(
        client,
        admin_headers,
        channel="email",
        sandbox_mode=False,
        landing_domain_id=landing_domain["id"],
        email_connection_id=connection_id,
        employees=employees,
    )
    scheduled_for = (datetime.now(timezone.utc) + timedelta(hours=2)).isoformat()
    run_response = client.post(
        f"/api/v1/campaigns/{campaign_id}/runs",
        headers={**admin_headers, "Idempotency-Key": f"email-track-{uuid.uuid4()}"},
        json={"scheduled_for": scheduled_for},
    )
    assert run_response.status_code == 202, run_response.text

    with SessionLocal() as db:
        landing, other = _tracking_pair_tokens(db, run_response.json()["id"], employees)
        link = f"/api/v1/public/l/{landing.token_public_id}.{landing.token_secret_ciphertext}"

    page_click_before_redirect = client.post(
        f"/api/v1/public/training/{link.rsplit('/', 1)[-1]}/events", json={"event_type": "clicked_link"}
    )
    assert page_click_before_redirect.status_code == 422, "a browser cannot claim a click the server never saw"

    first = client.get(link, follow_redirects=False)
    second = client.get(link, follow_redirects=False)
    assert first.status_code == second.status_code == 302
    assert "/training/" in first.headers["location"]

    # The landing page's own "continue" click is accepted as a duplicate of the redirect.
    page_click = client.post(
        f"/api/v1/public/training/{link.rsplit('/', 1)[-1]}/events", json={"event_type": "clicked_link"}
    )
    assert page_click.status_code == 200, page_click.text
    assert page_click.json()["duplicate"] is True
    _assert_tracking_attribution(landing, other, EventType.CLICKED_LINK)
    other_link = f"/api/v1/public/l/{other.token_public_id}.{other.token_secret_ciphertext}"
    for _ in range(2):
        assert client.get(other_link, follow_redirects=False).status_code == 302
    _assert_tracking_attribution(landing, other, EventType.CLICKED_LINK, second_opened=True)


def test_remote_qr_asset_decodes_and_only_destination_open_records_scan(client, admin_headers):
    employees = _fresh_tracking_pair(client, admin_headers)
    employee_domain = employees[0]["email"].rsplit("@", 1)[1]
    _verify_domain(client, admin_headers, hostname=employee_domain, purpose="recipient")
    _verify_domain(client, admin_headers, hostname=employee_domain, purpose="sender")
    platform_domain = next(
        domain
        for domain in client.get("/api/v1/orgs/current/domains", headers=admin_headers).json()
        if domain["purpose"] == "landing" and domain["status"] == "active"
    )
    sender = f"security-awareness@{employee_domain}"
    connection_response = client.post(
        "/api/v1/email-connections",
        headers=admin_headers,
        json={
            "provider": "google_workspace",
            "display_name": "Enterprise QR test",
            "sender_email": sender,
            "sender_name": "Security Awareness",
            "delegated_subject": sender,
            "rate_limit_per_minute": 120,
        },
    )
    assert connection_response.status_code == 201, connection_response.text
    connection_id = connection_response.json()["id"]
    with SessionLocal() as db:
        connection = db.query(EmailConnection).filter(EmailConnection.id == uuid.UUID(connection_id)).one()
        connection.status = ConnectionStatus.HEALTHY
        connection.authorized_at = datetime.now(timezone.utc)
        db.commit()

    _, campaign_id = _approved_campaign(
        client,
        admin_headers,
        channel="qr",
        sandbox_mode=False,
        landing_domain_id=platform_domain["id"],
        email_connection_id=connection_id,
        employees=employees,
    )
    scheduled_for = (datetime.now(timezone.utc) + timedelta(hours=2)).isoformat()
    run_response = client.post(
        f"/api/v1/campaigns/{campaign_id}/runs",
        headers={**admin_headers, "Idempotency-Key": f"qr-{uuid.uuid4()}"},
        json={"scheduled_for": scheduled_for},
    )
    assert run_response.status_code == 202, run_response.text
    assert run_response.json()["status"] == "scheduled"

    with SessionLocal() as db:
        landing, other = _tracking_pair_tokens(db, run_response.json()["id"], employees)
        paths = []
        for token in (landing, other):
            asset = db.query(QrAssetToken).filter_by(landing_token_id=token.id).one()
            asset_path = f"/api/v1/public/qr-assets/{asset.public_id}.{asset.secret_ciphertext}.png"
            image_response = client.get(asset_path)
            assert image_response.status_code == 200
            assert image_response.headers["content-type"] == "image/png"
            image = Image.open(BytesIO(image_response.content)).convert("RGB")
            assert image.width >= 320 and image.height >= 320
            decoded = zxingcpp.read_barcode(image)
            assert decoded is not None
            path = urlsplit(decoded.text).path
            assert path.endswith(f"/q/{token.token_public_id}.{token.token_secret_ciphertext}")
            paths.append(path)
            assert client.get(asset_path).status_code == 200
    # Image proxy requests precede any scan and leave both risk scores untouched.
    with SessionLocal() as db:
        assert db.query(EventLog).filter_by(campaign_id=landing.campaign_id).count() == 0
        assert all(db.get(Employee, token.employee_id).risk_score == 0 for token in (landing, other))
    for index, path in enumerate(paths):
        for _ in range(2):
            assert client.get(path, follow_redirects=False).status_code == 302
        _assert_tracking_attribution(landing, other, EventType.SCANNED_QR, second_opened=index == 1)

    signing_secret = "enterprise-webhook-test-secret"
    os.environ["TEST_PROVIDER_WEBHOOK_SECRET"] = signing_secret
    with SessionLocal() as db:
        connection = db.query(EmailConnection).filter(EmailConnection.id == uuid.UUID(connection_id)).one()
        connection.reconciliation_secret_ref = "env://TEST_PROVIDER_WEBHOOK_SECRET"
        attempt = db.get(DeliveryAttempt, landing.delivery_attempt_id)
        attempt.status = DeliveryStatus.ACCEPTED
        db.commit()
        attempt_id = str(attempt.id)
    event = {
        "event_id": f"ndr-{uuid.uuid4()}",
        "attempt_id": attempt_id,
        "provider_message_id": "gmail-provider-message",
        "status": "bounced",
        "reason_code": "mailbox_not_found",
        "hard_bounce": True,
    }
    body = json.dumps(event, separators=(",", ":")).encode("utf-8")
    signed_at = int(time.time())
    signature = hmac.new(
        signing_secret.encode("utf-8"),
        str(signed_at).encode("ascii") + b"." + body,
        hashlib.sha256,
    ).hexdigest()
    webhook_url = f"/api/v1/provider-webhooks/google_workspace/{connection_id}"
    webhook_headers = {
        "Content-Type": "application/json",
        "X-BreachSim-Timestamp": str(signed_at),
        "X-BreachSim-Signature": f"sha256={signature}",
    }
    reconciled = client.post(webhook_url, content=body, headers=webhook_headers)
    duplicate = client.post(webhook_url, content=body, headers=webhook_headers)
    assert reconciled.status_code == 200, reconciled.text
    assert reconciled.json()["status"] == "bounced"
    assert duplicate.json()["duplicate"] is True
    with SessionLocal() as db:
        assert db.query(DeliverySuppression).filter(DeliverySuppression.active.is_(True)).count() >= 1


def test_live_launch_ignores_retired_employee_frequency_cap(client, admin_headers):
    employee = client.get("/api/v1/employees", headers=admin_headers).json()[0]
    employee_domain = employee["email"].rsplit("@", 1)[1]
    _verify_domain(client, admin_headers, hostname=employee_domain, purpose="recipient")
    _verify_domain(client, admin_headers, hostname=employee_domain, purpose="sender")
    platform_domain = next(
        domain
        for domain in client.get("/api/v1/orgs/current/domains", headers=admin_headers).json()
        if domain["purpose"] == "landing" and domain["status"] == "active"
    )
    sender = f"frequency-cap@{employee_domain}"
    connection_response = client.post(
        "/api/v1/email-connections",
        headers=admin_headers,
        json={
            "provider": "google_workspace",
            "display_name": "Frequency-cap test",
            "sender_email": sender,
            "sender_name": "Security Awareness",
            "delegated_subject": sender,
            "rate_limit_per_minute": 120,
        },
    )
    connection_id = connection_response.json()["id"]
    with SessionLocal() as db:
        connection = db.query(EmailConnection).filter(EmailConnection.id == uuid.UUID(connection_id)).one()
        organization_id = connection.organization_id
        connection.status = ConnectionStatus.HEALTHY
        connection.authorized_at = datetime.now(timezone.utc)
        policy = db.query(Policy).filter(Policy.organization_id == connection.organization_id).one()
        policy.maximum_frequency_per_employee = 1
        db.query(DeliveryAttempt).filter(
            DeliveryAttempt.employee_id == uuid.UUID(employee["id"])
        ).update(
            {DeliveryAttempt.created_at: datetime.now(timezone.utc) - timedelta(days=31)},
            synchronize_session=False,
        )
        db.query(DeliverySuppression).filter(
            DeliverySuppression.organization_id == connection.organization_id
        ).update({DeliverySuppression.active: False}, synchronize_session=False)
        db.commit()

    scheduled_for = (datetime.now(timezone.utc) + timedelta(hours=2)).isoformat()
    first_employee, first_campaign_id = _approved_campaign(
        client,
        admin_headers,
        channel="email",
        sandbox_mode=False,
        landing_domain_id=platform_domain["id"],
        email_connection_id=connection_id,
    )
    first_run = client.post(
        f"/api/v1/campaigns/{first_campaign_id}/runs",
        headers={**admin_headers, "Idempotency-Key": f"frequency-first-{uuid.uuid4()}"},
        json={"scheduled_for": scheduled_for},
    )
    assert first_run.status_code == 202, first_run.text
    assert first_run.json()["queued_count"] == 1
    with SessionLocal() as db:
        first_attempt = db.query(DeliveryAttempt).filter(
            DeliveryAttempt.campaign_run_id == uuid.UUID(first_run.json()["id"])
        ).one()
        assert first_attempt.employee_id == uuid.UUID(first_employee["id"])
        assert first_attempt.sandbox_mode is False
        assert first_attempt.status == DeliveryStatus.QUEUED
        first_created_at = first_attempt.created_at.replace(tzinfo=timezone.utc)
        assert first_created_at >= datetime.now(timezone.utc) - timedelta(days=30)
        assert db.query(Policy).filter(Policy.organization_id == organization_id).one().maximum_frequency_per_employee == 1
        recent_attempt_count = db.query(DeliveryAttempt).filter(
            DeliveryAttempt.employee_id == uuid.UUID(first_employee["id"]),
            DeliveryAttempt.sandbox_mode.is_(False),
            DeliveryAttempt.created_at >= datetime.now(timezone.utc) - timedelta(days=30),
            DeliveryAttempt.status.in_(
                {
                    DeliveryStatus.QUEUED,
                    DeliveryStatus.PROCESSING,
                    DeliveryStatus.ACCEPTED,
                    DeliveryStatus.DELIVERED,
                    DeliveryStatus.UNKNOWN,
                }
            ),
        ).count()
        assert recent_attempt_count == 1

    _, second_campaign_id = _approved_campaign(
        client,
        admin_headers,
        channel="email",
        sandbox_mode=False,
        landing_domain_id=platform_domain["id"],
        email_connection_id=connection_id,
    )
    second_run = client.post(
        f"/api/v1/campaigns/{second_campaign_id}/runs",
        headers={**admin_headers, "Idempotency-Key": f"frequency-second-{uuid.uuid4()}"},
        json={"scheduled_for": scheduled_for},
    )
    assert second_run.status_code == 202, second_run.text
    with SessionLocal() as db:
        attempt = db.query(DeliveryAttempt).filter(
            DeliveryAttempt.campaign_run_id == uuid.UUID(second_run.json()["id"]),
            DeliveryAttempt.employee_id == uuid.UUID(first_employee["id"]),
        ).one()
        assert attempt.status == DeliveryStatus.QUEUED, attempt.preview_payload
        assert attempt.preview_payload["suppression_code"] is None
        assert "frequency_count" not in attempt.preview_payload
        assert "frequency_limit" not in attempt.preview_payload
        assert not {
            "maximum_frequency_per_employee", "frequency_window_days",
            "working_hours_start", "working_hours_end",
        }.intersection(attempt.campaign_run.policy_snapshot)
    assert second_run.json()["suppressed_count"] == 0
    assert second_run.json()["queued_count"] == 1


def test_cookie_authenticated_mutations_require_csrf(client):
    login = client.post(
        "/api/v1/auth/login",
        json={"email": "admin@breachsim-lab.com", "password": "Admin123!"},
    )
    assert login.status_code == 200
    assert "httponly" in login.headers.get("set-cookie", "").casefold()
    blocked = client.patch(
        "/api/v1/orgs/current",
        json={"privacy_notice": "This mutation must be CSRF protected."},
        headers={"X-CSRF-Token": "incorrect"},
    )
    assert blocked.status_code == 403

    csrf = client.cookies.get("breachsim_csrf")
    allowed = client.patch(
        "/api/v1/orgs/current",
        json={"privacy_notice": "Authorized, privacy-preserving simulations only."},
        headers={"X-CSRF-Token": csrf},
    )
    assert allowed.status_code == 200, allowed.text


def test_google_workspace_setup_exposes_only_non_secret_delegation_values(
    client,
    admin_headers,
    monkeypatch,
):
    sender = "workspace-setup@northwind.example.com"
    payload = {
        "provider": "google_workspace",
        "display_name": "Workspace setup test",
        "sender_email": sender,
        "sender_name": "Security Awareness",
        "delegated_subject": sender,
        "rate_limit_per_minute": 120,
    }
    created = client.post("/api/v1/email-connections", headers=admin_headers, json=payload)
    assert created.status_code == 201, created.text
    duplicate = client.post("/api/v1/email-connections", headers=admin_headers, json=payload)
    assert duplicate.status_code == 409

    monkeypatch.setattr(
        enterprise_routes.secret_store,
        "get",
        lambda _reference: json.dumps(
            {
                "client_id": "123456789012345678901",
                "private_key": "must-never-be-returned",
                "client_email": "delivery@project.iam.gserviceaccount.com",
            }
        ),
    )
    setup = client.get(
        f"/api/v1/email-connections/{created.json()['id']}/google-domain-wide-delegation",
        headers=admin_headers,
    )
    assert setup.status_code == 200, setup.text
    assert setup.json()["oauth_client_id"] == "123456789012345678901"
    assert setup.json()["oauth_scope"] == "https://www.googleapis.com/auth/gmail.send"
    assert setup.json()["delegated_subject"] == sender
    serialized = setup.text
    assert "private_key" not in serialized
    assert "must-never-be-returned" not in serialized


def test_manual_delivery_exclusion_is_opaque_and_enforced(client, admin_headers):
    employee = client.get("/api/v1/employees", headers=admin_headers).json()[0]
    created = client.post(
        "/api/v1/orgs/current/delivery-suppressions",
        headers=admin_headers,
        json={"email": employee["email"], "reason": "administrative", "note": "Approved exclusion"},
    )
    assert created.status_code == 201, created.text
    assert employee["email"] not in created.text
    assert created.json()["reference"].startswith("suppressed-")
    listed = client.get("/api/v1/orgs/current/delivery-suppressions", headers=admin_headers)
    assert listed.status_code == 200
    assert employee["email"] not in listed.text

    _, campaign_id = _approved_campaign(
        client,
        admin_headers,
        channel="email",
        sandbox_mode=True,
    )
    run_response = client.post(
        f"/api/v1/campaigns/{campaign_id}/runs",
        headers={**admin_headers, "Idempotency-Key": f"exclusion-{uuid.uuid4()}"},
        json={},
    )
    assert run_response.status_code == 202, run_response.text
    assert run_response.json()["suppressed_count"] == 1
    with SessionLocal() as db:
        attempt = db.query(DeliveryAttempt).filter(
            DeliveryAttempt.campaign_run_id == uuid.UUID(run_response.json()["id"])
        ).one()
        assert attempt.preview_payload["suppression_code"] == "recipient_suppressed"

    removed = client.delete(
        f"/api/v1/orgs/current/delivery-suppressions/{created.json()['id']}",
        headers=admin_headers,
    )
    assert removed.status_code == 200, removed.text
    assert removed.json()["active"] is False


def test_production_public_tokens_are_bound_to_front_door_and_landing_hostname(monkeypatch):
    monkeypatch.setattr(public_routes.settings, "environment", "production")
    monkeypatch.setattr(public_routes.settings, "front_door_id", "expected-front-door-id")

    def request_for(host: str, front_door_id: str = "expected-front-door-id") -> Request:
        return Request(
            {
                "type": "http",
                "http_version": "1.1",
                "method": "GET",
                "scheme": "https",
                "path": "/q/token",
                "raw_path": b"/q/token",
                "query_string": b"",
                "headers": [
                    (b"host", b"private-origin.example"),
                    (b"x-forwarded-host", host.encode("ascii")),
                    (b"x-azure-fdid", front_door_id.encode("ascii")),
                ],
                "server": ("private-origin.example", 443),
                "client": ("127.0.0.1", 12345),
            }
        )

    public_routes._validate_expected_host(request_for("customer.training.example"), "customer.training.example")
    with pytest.raises(HTTPException) as wrong_host:
        public_routes._validate_expected_host(request_for("other.training.example"), "customer.training.example")
    assert wrong_host.value.status_code == 404
    with pytest.raises(HTTPException) as wrong_edge:
        public_routes._validate_expected_host(
            request_for("customer.training.example", front_door_id="attacker-edge"),
            "customer.training.example",
        )
    assert wrong_edge.value.status_code == 404
