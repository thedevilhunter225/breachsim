from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest

from app.api.routes import campaigns as campaign_routes
from app.db.session import SessionLocal
from app.models.entities import (
    CampaignRun,
    DeliveryAttempt,
    EmailConnection,
    Employee,
    EventLog,
    LandingToken,
    OrganizationDomain,
    OutboxEvent,
    Scenario,
    ScenarioVersion,
    User,
)
from app.models.enums import (
    ConnectionStatus,
    DifficultyLevel,
    DomainPurpose,
    EmailProviderKind,
    ScenarioStatus,
    VerificationStatus,
)


def _draft_payload(client, admin_headers, channel: str, *, sandbox_mode: bool) -> dict:
    employee = client.get("/api/v1/employees", headers=admin_headers).json()[0]
    with SessionLocal() as db:
        actor = db.query(User).filter_by(email="admin@breachsim-lab.com").one()
        scenario = Scenario(
            organization_id=actor.organization_id,
            created_by_user_id=actor.id,
            title="Draft lifecycle regression",
            channel=channel,
            theme="policy update",
            difficulty_level=DifficultyLevel.MEDIUM,
            status=ScenarioStatus.APPROVED,
            approved_by_user_id=actor.id,
        )
        db.add(scenario)
        db.flush()
        version = ScenarioVersion(
            scenario_id=scenario.id,
            created_by_user_id=actor.id,
            version_number=1,
            subject="Training reminder",
            body_copy="Please review your scheduled security training.",
            cta_text="View training",
            landing_page_copy="Security training information.",
            validation_result={"passed": True},
        )
        db.add(version)
        db.flush()
        scenario.current_version_id = version.id
        scenario_id = str(scenario.id)
        db.commit()
    return {
        "name": f"Draft only {channel} {uuid.uuid4().hex[:8]}",
        "channel": channel,
        "sandbox_mode": sandbox_mode,
        "target_employee_ids": [employee["id"]],
        "scenario_ids": [scenario_id],
    }


def _assert_no_delivery(campaign_id: str, *, outbox_count: int) -> None:
    campaign_uuid = uuid.UUID(campaign_id)
    with SessionLocal() as db:
        assert db.query(CampaignRun).filter_by(campaign_id=campaign_uuid).count() == 0
        assert db.query(DeliveryAttempt).filter_by(campaign_id=campaign_uuid).count() == 0
        assert db.query(LandingToken).filter_by(campaign_id=campaign_uuid).count() == 0
        assert db.query(EventLog).filter_by(campaign_id=campaign_uuid).count() == 0
        assert db.query(OutboxEvent).count() == outbox_count


@pytest.mark.parametrize(
    ("channel", "sandbox_mode"),
    [("email", False), ("qr", False), ("sms", False), ("vishing", True), ("deepfake", True)],
)
def test_create_and_approve_draft_never_starts_delivery(
    client, admin_headers, monkeypatch, channel, sandbox_mode,
):
    """Removing a composer toggle must not turn Save or Approve into a send action."""
    payload = _draft_payload(client, admin_headers, channel, sandbox_mode=sandbox_mode)
    with SessionLocal() as db:
        outbox_count = db.query(OutboxEvent).count()

    def unexpected_delivery(*_args, **_kwargs):
        pytest.fail("Draft creation or approval invoked a delivery operation")

    for operation in (
        "create_campaign_run", "dispatch_outbox", "deliver_campaign",
        "deliver_campaign_email", "launch_campaign_sandbox",
    ):
        monkeypatch.setattr(campaign_routes, operation, unexpected_delivery)

    created = client.post("/api/v1/campaigns", headers=admin_headers, json=payload)
    assert created.status_code == 201, created.text
    campaign_id = created.json()["id"]
    assert created.json()["status"] == "draft"
    assert created.json()["sandbox_mode"] is sandbox_mode
    assert created.json()["target_count"] == created.json()["scenario_count"] == 1
    _assert_no_delivery(campaign_id, outbox_count=outbox_count)

    requested = client.post(f"/api/v1/campaigns/{campaign_id}/request-approval", headers=admin_headers)
    assert requested.status_code == 200, requested.text
    assert requested.json()["status"] == "pending_approval"
    _assert_no_delivery(campaign_id, outbox_count=outbox_count)

    approved = client.post(f"/api/v1/campaigns/{campaign_id}/approve", headers=admin_headers)
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "approved"
    assert approved.json()["approved_by_user_id"] is not None
    _assert_no_delivery(campaign_id, outbox_count=outbox_count)


@pytest.mark.parametrize("channel", ["email", "qr"])
def test_only_explicit_launch_queues_approved_live_email_or_qr(
    client, admin_headers, monkeypatch, channel,
):
    payload = _draft_payload(client, admin_headers, channel, sandbox_mode=False)
    with SessionLocal() as db:
        actor = db.query(User).filter_by(email="admin@breachsim-lab.com").one()
        employee_id = uuid.UUID(payload["target_employee_ids"][0])
        employee = db.get(Employee, employee_id)
        domain_name = employee.email.rsplit("@", 1)[1]
        for purpose in (DomainPurpose.SENDER, DomainPurpose.RECIPIENT):
            domain = db.query(OrganizationDomain).filter_by(hostname=domain_name, purpose=purpose).first()
            if domain is None:
                domain = OrganizationDomain(
                    organization_id=actor.organization_id,
                    hostname=domain_name,
                    purpose=purpose,
                )
                db.add(domain)
            domain.status = VerificationStatus.ACTIVE
        connection = EmailConnection(
            organization_id=actor.organization_id,
            provider=EmailProviderKind.GOOGLE_WORKSPACE,
            display_name="Draft lifecycle isolated transport",
            sender_email=f"draft-{uuid.uuid4().hex[:8]}@{domain_name}",
            sender_name="Security Training",
            status=ConnectionStatus.HEALTHY,
            authorized_at=datetime.now(timezone.utc),
        )
        db.add(connection)
        db.commit()
        payload["email_connection_id"] = str(connection.id)
        outbox_count = db.query(OutboxEvent).count()

    dispatches = []
    monkeypatch.setattr(campaign_routes, "dispatch_outbox", lambda: dispatches.append("launch"))
    created = client.post("/api/v1/campaigns", headers=admin_headers, json=payload)
    assert created.status_code == 201, created.text
    campaign_id = created.json()["id"]
    approved = client.post(f"/api/v1/campaigns/{campaign_id}/approve", headers=admin_headers)
    assert approved.status_code == 200, approved.text
    _assert_no_delivery(campaign_id, outbox_count=outbox_count)
    assert dispatches == []

    launched = client.post(
        f"/api/v1/campaigns/{campaign_id}/runs",
        headers={**admin_headers, "Idempotency-Key": f"explicit-launch-{uuid.uuid4()}"},
        json={"scheduled_for": (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()},
    )
    assert launched.status_code == 202, launched.text
    assert launched.json()["status"] == "scheduled"
    assert launched.json()["queued_count"] == 1
    assert dispatches == ["launch"]
    with SessionLocal() as db:
        run_id = uuid.UUID(launched.json()["id"])
        attempt = db.query(DeliveryAttempt).filter_by(campaign_run_id=run_id).one()
        assert attempt.status.value == "queued"
        assert attempt.sandbox_mode is False
        assert db.query(LandingToken).filter_by(delivery_attempt_id=attempt.id).count() == 1
        assert db.query(OutboxEvent).filter_by(aggregate_id=run_id).count() == 1


@pytest.mark.parametrize(
    ("channel", "sandbox_mode"),
    [("email", False), ("qr", False), ("sms", False), ("vishing", True), ("deepfake", True)],
)
def test_live_preview_preserves_approval_and_uses_only_sandbox_attempts(
    client, admin_headers, monkeypatch, channel, sandbox_mode,
):
    payload = _draft_payload(client, admin_headers, channel, sandbox_mode=sandbox_mode)
    with SessionLocal() as db:
        outbox_count = db.query(OutboxEvent).count()

    def unexpected_send(*_args, **_kwargs):
        pytest.fail("Preview invoked an outbound transport")

    monkeypatch.setattr("app.services.delivery.send_lab_email", unexpected_send)
    monkeypatch.setattr("app.services.delivery.send_sms", unexpected_send)
    monkeypatch.setattr("app.services.campaign_runs.provider_for_connection", unexpected_send)
    monkeypatch.setattr(campaign_routes, "dispatch_outbox", unexpected_send)

    created = client.post("/api/v1/campaigns", headers=admin_headers, json=payload)
    assert created.status_code == 201, created.text
    campaign_id = created.json()["id"]
    approved = client.post(f"/api/v1/campaigns/{campaign_id}/approve", headers=admin_headers)
    assert approved.status_code == 200, approved.text

    previewed = client.post(f"/api/v1/campaigns/{campaign_id}/launch-sandbox", headers=admin_headers)
    assert previewed.status_code == 200, previewed.text
    assert len(previewed.json()) == 1
    assert previewed.json()[0]["sandbox_mode"] is True
    assert previewed.json()[0]["status"] == "sandboxed"

    current = client.get(f"/api/v1/campaigns/{campaign_id}", headers=admin_headers)
    assert current.status_code == 200, current.text
    assert current.json()["status"] == ("active" if sandbox_mode else "approved")
    assert current.json()["approved_by_user_id"] == approved.json()["approved_by_user_id"]
    with SessionLocal() as db:
        campaign_uuid = uuid.UUID(campaign_id)
        assert db.query(CampaignRun).filter_by(campaign_id=campaign_uuid).count() == 0
        assert db.query(OutboxEvent).count() == outbox_count
        attempt = db.query(DeliveryAttempt).filter_by(campaign_id=campaign_uuid).one()
        assert attempt.sandbox_mode is True
