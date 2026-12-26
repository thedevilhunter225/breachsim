from __future__ import annotations

import uuid

import pytest

from app.db.session import SessionLocal
from app.models.entities import (
    AuditLog,
    Campaign,
    CampaignRun,
    DeliveryAttempt,
    EmailConnection,
    Employee,
    EventLog,
    LandingToken,
    Organization,
    OutboxEvent,
    Policy,
    PolicyVersion,
    QrAssetToken,
    Scenario,
    ScenarioVersion,
    User,
)
from app.models.enums import (
    CampaignStatus,
    ConnectionStatus,
    ConsentStatus,
    DifficultyLevel,
    EmailProviderKind,
    EmployeeStatus,
    ScenarioStatus,
)
from tests.test_campaign_draft_delivery import _draft_payload
from tests.test_enterprise_email_qr import _fresh_tracking_pair

_RECORD_TYPES = (
    Campaign, Scenario, ScenarioVersion, Policy, PolicyVersion, CampaignRun, DeliveryAttempt,
    LandingToken, QrAssetToken, EventLog, OutboxEvent, AuditLog,
)


def _campaign_preview_fixture(client, headers, channel="email"):
    employees = _fresh_tracking_pair(client, headers)
    payload = _draft_payload(client, headers, channel, sandbox_mode=False)
    payload["target_employee_ids"] = [employee["id"] for employee in employees]
    with SessionLocal() as db:
        actor = db.query(User).filter_by(email="admin@breachsim-lab.com").one()
        for employee_data, name in zip(employees, ("Ali", "Arun"), strict=True):
            db.get(Employee, uuid.UUID(employee_data["id"])).full_name = name
        scenario = db.get(Scenario, uuid.UUID(payload["scenario_ids"][0]))
        version = db.get(ScenarioVersion, scenario.current_version_id)
        version.subject = "Team update for {{first_name}}"
        version.body_copy = "Hi {{first_name}},\n\nYour team update is ready.\n\n{{company_name}}"
        version.cta_text = "Read update"
        version.landing_page_copy = "Information for {{first_name}}."
        if channel in {"email", "qr"}:
            connection = EmailConnection(
                organization_id=actor.organization_id, provider=EmailProviderKind.BUSINESS_SMTP,
                display_name="Read-only preview sender", sender_name="Example Communications",
                sender_email=f"notices-{uuid.uuid4().hex[:8]}@example.test", status=ConnectionStatus.HEALTHY,
            )
            db.add(connection)
            db.flush()
            payload["email_connection_id"] = str(connection.id)
        db.commit()
    created = client.post("/api/v1/campaigns", headers=headers, json=payload)
    assert created.status_code == 201, created.text
    return created.json()["id"], employees, payload


def _snapshot(campaign_id):
    with SessionLocal() as db:
        campaign = db.get(Campaign, uuid.UUID(campaign_id))
        scenario = campaign.scenario_links[0].scenario
        version = db.get(ScenarioVersion, scenario.current_version_id)
        return {
            "counts": {model.__tablename__: db.query(model).count() for model in _RECORD_TYPES},
            "status": campaign.status,
            "approver": campaign.approved_by_user_id,
            "second_approver": campaign.second_approved_by_user_id,
            "body": version.body_copy,
            "subject": version.subject,
        }


@pytest.mark.parametrize("channel", ["email", "qr", "sms"])
@pytest.mark.parametrize("campaign_status", ["draft", "pending_approval", "approved", "scheduled"])
def test_preapproval_content_preview_is_read_only_and_personalized(
    client, admin_headers, monkeypatch, channel, campaign_status,
):
    campaign_id, employees, _ = _campaign_preview_fixture(client, admin_headers, channel)
    with SessionLocal() as db:
        campaign = db.get(Campaign, uuid.UUID(campaign_id))
        campaign.status = CampaignStatus(campaign_status)
        db.commit()

    def unexpected_operation(*_args, **_kwargs):
        pytest.fail("Display-only preview invoked an outbound or delivery operation")

    for operation in ("create_campaign_run", "dispatch_outbox", "deliver_campaign", "launch_campaign_sandbox"):
        monkeypatch.setattr(f"app.api.routes.campaigns.{operation}", unexpected_operation)
    monkeypatch.setattr("app.services.delivery.send_lab_email", unexpected_operation)
    monkeypatch.setattr("app.services.delivery.send_sms", unexpected_operation)
    monkeypatch.setattr("app.services.campaign_runs.provider_for_connection", unexpected_operation)
    monkeypatch.setattr("app.services.scenario_service.generate_scenario", unexpected_operation)
    before = _snapshot(campaign_id)

    response = client.get(f"/api/v1/campaigns/{campaign_id}/preview", headers=admin_headers)

    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    assert _snapshot(campaign_id) == before
    preview = response.json()
    assert preview["campaign_id"] == campaign_id and preview["channel"] == channel
    by_employee = {row["employee_id"]: row["preview_payload"] for row in preview["recipients"]}
    assert set(by_employee) == {row["id"] for row in employees}
    for employee, name in zip(employees, ("Ali", "Arun"), strict=True):
        recipient = by_employee[employee["id"]]
        assert recipient["subject"] == f"Team update for {name}"
        assert recipient["body_copy"].startswith(f"Hi {name},")
        assert recipient["landing_page_copy"] == f"Information for {name}."
        assert recipient["body_text"] == recipient["body_copy"]
        assert recipient["cta_text"] == "Read update"
        assert "{{" not in str(recipient)
        assert not any("url" in key or "token" in key or "qr_image" in key for key in recipient)
        if channel == "qr":
            assert recipient["email_subject"] == recipient["poster_title"] == recipient["subject"]
            assert recipient["email_body"] == recipient["poster_body"] == recipient["body_copy"]
        if channel == "sms":
            assert recipient["message_text"] == recipient["body_copy"]
            assert "sender_email" not in recipient
        else:
            assert recipient["sender_name"] == "Example Communications"
            assert recipient["sender_email"].endswith("@example.test")
            assert recipient["provider"] == "business_smtp"


def test_content_preview_is_manager_only_and_tenant_scoped(client, admin_headers, manager_headers, auditor_headers):
    campaign_id, _, _ = _campaign_preview_fixture(client, admin_headers)
    endpoint = f"/api/v1/campaigns/{campaign_id}/preview"
    client.cookies.clear()
    assert client.get(endpoint).status_code == 401
    assert client.get(endpoint, headers=auditor_headers).status_code == 403
    assert client.get(endpoint, headers=manager_headers).status_code == 200
    with SessionLocal() as db:
        foreign = Organization(name="Unrelated organization", slug=f"foreign-preview-{uuid.uuid4().hex}")
        db.add(foreign)
        db.flush()
        db.get(Campaign, uuid.UUID(campaign_id)).organization_id = foreign.id
        db.commit()
    response = client.get(endpoint, headers=admin_headers)
    assert response.status_code == 404 and response.json()["detail"] == "Campaign not found"


@pytest.mark.parametrize("campaign_status", ["active", "paused", "cancelled", "completed"])
def test_content_preview_rejects_non_preview_states(client, admin_headers, campaign_status):
    campaign_id, _, _ = _campaign_preview_fixture(client, admin_headers)
    with SessionLocal() as db:
        db.get(Campaign, uuid.UUID(campaign_id)).status = CampaignStatus(campaign_status)
        db.commit()
    assert client.get(f"/api/v1/campaigns/{campaign_id}/preview", headers=admin_headers).status_code == 409


@pytest.mark.parametrize("channel", ["email", "qr", "sms"])
def test_content_preview_selects_the_same_current_version_as_delivery(client, admin_headers, channel):
    campaign_id, _, _ = _campaign_preview_fixture(client, admin_headers, channel)
    with SessionLocal() as db:
        campaign = db.get(Campaign, uuid.UUID(campaign_id))
        scenario = campaign.scenario_links[0].scenario
        db.add(ScenarioVersion(
            scenario_id=scenario.id, created_by_user_id=campaign.created_by_user_id, version_number=2,
            subject="Second version", body_copy="Hi {{first_name}},\n\nSecond version content.",
            cta_text="Read update", landing_page_copy="Information.", validation_result={"passed": True},
        ))
        db.commit()
    response = client.get(f"/api/v1/campaigns/{campaign_id}/preview", headers=admin_headers)
    assert response.status_code == 200, response.text
    for row in response.json()["recipients"]:
        subject = row["preview_payload"]["subject"]
        assert subject == "Second version" if channel == "sms" else subject.startswith("Team update for ")


@pytest.mark.parametrize("foreign_link", ["employee", "scenario", "sender", "version"])
def test_content_preview_rejects_cross_tenant_linked_records(client, admin_headers, foreign_link):
    campaign_id, _, _ = _campaign_preview_fixture(client, admin_headers)
    with SessionLocal() as db:
        campaign = db.get(Campaign, uuid.UUID(campaign_id))
        foreign = Organization(name="Unrelated organization", slug=f"foreign-link-{uuid.uuid4().hex}")
        db.add(foreign)
        db.flush()
        if foreign_link == "employee":
            db.get(Employee, campaign.targets[0].employee_id).organization_id = foreign.id
        elif foreign_link == "scenario":
            campaign.scenario_links[0].scenario.organization_id = foreign.id
        elif foreign_link == "sender":
            db.get(EmailConnection, campaign.email_connection_id).organization_id = foreign.id
        else:
            scenario = campaign.scenario_links[0].scenario
            other_scenario = Scenario(
                organization_id=foreign.id, created_by_user_id=campaign.created_by_user_id,
                title="Foreign private draft", channel="email", theme="policy update",
                difficulty_level=DifficultyLevel.LOW, status=ScenarioStatus.GENERATED,
            )
            db.add(other_scenario)
            db.flush()
            db.get(ScenarioVersion, scenario.current_version_id).scenario_id = other_scenario.id
        db.commit()
    response = client.get(f"/api/v1/campaigns/{campaign_id}/preview", headers=admin_headers)
    assert response.status_code == 409, response.text


def test_preview_respects_optout_without_creating_a_missing_policy(client, admin_headers):
    campaign_id, employees, _ = _campaign_preview_fixture(client, admin_headers, "sms")
    with SessionLocal() as db:
        campaign = db.get(Campaign, uuid.UUID(campaign_id))
        policies = db.query(Policy).filter_by(organization_id=campaign.organization_id).all()
        for policy in policies:
            db.delete(policy)
        db.get(Employee, uuid.UUID(employees[0]["id"])).consent_status = ConsentStatus.OPTED_OUT
        db.commit()
    before = _snapshot(campaign_id)
    response = client.get(f"/api/v1/campaigns/{campaign_id}/preview", headers=admin_headers)
    assert response.status_code == 200, response.text
    assert [row["employee_id"] for row in response.json()["recipients"]] == [employees[1]["id"]]
    assert _snapshot(campaign_id) == before


def test_preview_ignores_inactive_and_unconsented_smtp_recipients(client, admin_headers):
    campaign_id, employees, _ = _campaign_preview_fixture(client, admin_headers)
    with SessionLocal() as db:
        db.get(Employee, uuid.UUID(employees[0]["id"])).status = EmployeeStatus.INACTIVE
        db.get(Employee, uuid.UUID(employees[1]["id"])).consent_status = ConsentStatus.PENDING
        db.commit()
    response = client.get(f"/api/v1/campaigns/{campaign_id}/preview", headers=admin_headers)
    assert response.status_code == 200 and response.json()["recipients"] == []


def test_preview_preserves_literal_copy_without_dummy_sender_or_issued_links(client, admin_headers):
    campaign_id, _, _ = _campaign_preview_fixture(client, admin_headers)
    with SessionLocal() as db:
        campaign = db.get(Campaign, uuid.UUID(campaign_id))
        campaign.email_connection_id = None
        version = db.get(ScenarioVersion, campaign.scenario_links[0].scenario.current_version_id)
        version.body_copy += "\n\nhttps://example.test/l/existing-private-link"
        db.commit()
    response = client.get(f"/api/v1/campaigns/{campaign_id}/preview", headers=admin_headers)
    assert response.status_code == 200, response.text
    for row in response.json()["recipients"]:
        payload = row["preview_payload"]
        assert "sender_email" not in payload and "from_email" not in payload
        assert payload["body_copy"].endswith("https://example.test/l/existing-private-link")
        assert not any("url" in key or "token" in key or "qr_image" in key for key in payload)


@pytest.mark.parametrize("channel", ["email", "qr", "sms"])
def test_content_preview_does_not_let_an_unapproved_draft_launch(client, admin_headers, channel):
    campaign_id, _, _ = _campaign_preview_fixture(client, admin_headers, channel)
    assert client.get(f"/api/v1/campaigns/{campaign_id}/preview", headers=admin_headers).status_code == 200
    endpoint = "deliver" if channel == "sms" else "runs"
    response = client.post(
        f"/api/v1/campaigns/{campaign_id}/{endpoint}",
        headers={**admin_headers, "Idempotency-Key": f"draft-remains-blocked-{uuid.uuid4()}"}, json={},
    )
    assert response.status_code in {400, 409}, response.text
    with SessionLocal() as db:
        campaign = db.get(Campaign, uuid.UUID(campaign_id))
        assert campaign.status == CampaignStatus.DRAFT and campaign.approved_by_user_id is None
        assert db.query(DeliveryAttempt).filter_by(campaign_id=campaign.id).count() == 0
