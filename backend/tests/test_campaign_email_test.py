from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from threading import Barrier
from uuid import UUID, uuid4

import httpx
from pydantic import SecretStr

from app.db.session import SessionLocal
from app.models.entities import (
    AuditLog,
    Campaign,
    CampaignInboxTestReceipt,
    CampaignRun,
    CampaignScenario,
    CampaignTarget,
    Employee,
    EventLog,
    Organization,
    RiskScore,
    Scenario,
    ScenarioVersion,
    User,
)
from app.models.enums import CampaignStatus, Channel, ConsentStatus, DifficultyLevel, EventType, ScenarioStatus
from app.services import campaign_email_test, email_integration
from app.services.profiling import ensure_context_profile
from app.services.public_tokens import hash_token_secret
from app.services.scoring import WEIGHTS
from app.services.training_ai import generate_training_ai_scenario, render_training_lesson


def add_curated_version(db, scenario, user_id, *, number, lesson):
    content = render_training_lesson(theme=scenario.theme, lesson=lesson)
    version = ScenarioVersion(
        scenario_id=scenario.id,
        created_by_user_id=user_id,
        version_number=number,
        **{name: content[name] for name in ("subject", "body_copy", "cta_text", "landing_page_copy", "rationale_metadata")},
    )
    db.add(version)
    db.flush()
    scenario.current_version_id = version.id
    return version


def test_campaign_inbox_tests_use_fixed_sender_recipient_and_confirmation_link(client, admin_headers, manager_headers, monkeypatch):
    settings = campaign_email_test.settings
    sender = "training@example.com"
    recipient = "inbox@example.net"
    url = "https://example.com/test/confirmation"
    with SessionLocal() as db:
        admin = db.query(User).filter_by(email="admin@breachsim-lab.com").one()
        monkeypatch.setattr(settings, "lab_campaign_test_organization_slug", admin.organization.slug)
        campaign_ids = {}
        employee = Employee(
            employee_id=str(uuid4()), full_name="Sana Example", email=recipient, role_title="Student",
            organization_id=admin.organization_id, consent_status=ConsentStatus.CONSENTED,
        )
        db.add(employee)
        db.flush()
        employee_id = employee.id
        profile_id = ensure_context_profile(db, employee).id
        for channel in (Channel.EMAIL, Channel.QR):
            campaign = Campaign(
                name=f"Campaign {uuid4()}",
                channel=channel,
                organization_id=admin.organization_id,
                created_by_user_id=admin.id,
                approved_by_user_id=admin.id,
                status=CampaignStatus.APPROVED,
            )
            db.add(campaign)
            db.flush()
            campaign_ids[channel] = str(campaign.id)
            db.add(CampaignTarget(campaign_id=campaign.id, employee_id=employee_id))
        db.commit()

    for key, value in {
        "environment": "development",
        "frontend_base_url": "https://example.com",
        "lab_email_provider_enabled": True,
        "lab_email_fixed_recipients": recipient,
        "lab_campaign_test_sender": sender,
    }.items():
        monkeypatch.setattr(settings, key, value)
    assert client.put(
        "/api/v1/integrations/email",
        headers=admin_headers,
        json={
            "email_provider_enabled": True,
            "email_provider_mode": "lab",
            "smtp_host": "smtp.hostinger.com",
            "smtp_username": sender,
            "smtp_password": "sample-test-credential",
            "smtp_from_email": sender,
            "smtp_sender_name": "Ignored name",
            "smtp_recipient_allowlist": [recipient, "other@example.net"],
        },
    ).status_code == 200
    messages = []

    class CaptureSmtp:
        def __init__(self, host, port, timeout):
            assert (host, port) == ("smtp.hostinger.com", 587)

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        def starttls(self, *, context):
            assert context.check_hostname

        def login(self, username, _password):
            assert username == sender

        def send_message(self, message):
            messages.append(message)

    monkeypatch.setattr(email_integration.smtplib, "SMTP", CaptureSmtp)
    assert client.get(
        "/api/v1/integrations/email/campaign-test", headers=admin_headers
    ).json() == {"available": True}
    path = f"/api/v1/campaigns/{campaign_ids[Channel.EMAIL]}/test-email"
    confirm_path = "/api/v1/public/inbox-test/confirm"
    assert client.post(path, headers=manager_headers).status_code == 403
    assert client.get(f"{path}/result", headers=manager_headers).status_code == 403
    assert client.get(f"{path}/result", headers=admin_headers).json()["status"] == "not_sent"
    assert client.get(confirm_path).status_code == 405
    assert client.post(confirm_path, json={"token": "no-proof"}).status_code == 404
    assert client.get(f"{path}/preview", headers=manager_headers).status_code == 403
    assert client.get(f"/api/v1/campaigns/{uuid4()}/test-email/preview", headers=admin_headers).status_code == 404
    for attribute, value in (
        ("environment", "production"),
        ("lab_campaign_test_organization_slug", "different-workspace"),
        ("lab_campaign_test_sender", "different@example.com"),
        ("lab_email_fixed_recipients", f"{recipient},other@example.net"),
    ):
        with monkeypatch.context() as patch:
            patch.setattr(settings, attribute, value)
            assert client.post(path, headers=admin_headers).status_code == 409
            assert client.get(f"{path}/preview", headers=admin_headers).status_code == 409
    assert client.get(f"{path}/preview", headers=admin_headers).status_code == 409
    assert client.post(path, headers=admin_headers).status_code == 409

    with SessionLocal() as db:
        for channel, campaign_id in campaign_ids.items():
            campaign = db.get(Campaign, UUID(campaign_id))
            scenario = Scenario(
                title="Invoice training", theme="invoice/payment approval", channel=channel,
                difficulty_level=DifficultyLevel.MEDIUM, status=ScenarioStatus.APPROVED,
                profile_id=profile_id,
                organization_id=campaign.organization_id, created_by_user_id=campaign.created_by_user_id,
                approved_by_user_id=campaign.approved_by_user_id,
            )
            db.add(scenario)
            db.flush()
            db.add(CampaignScenario(campaign_id=campaign.id, scenario_id=scenario.id))
            version = add_curated_version(db, scenario, campaign.created_by_user_id, number=1, lesson="verify_sender")
            if channel == Channel.QR:
                # An immutable run still uses its own version after an edited version is approved.
                db.add(CampaignRun(
                    organization_id=campaign.organization_id, campaign_id=campaign.id,
                    created_by_user_id=campaign.created_by_user_id, idempotency_key=str(uuid4()),
                    scenario_snapshot={"scenario_version_id": str(version.id)},
                    policy_snapshot={}, delivery_snapshot={}, branding_snapshot={},
                ))
                edited = add_curated_version(db, scenario, campaign.created_by_user_id, number=2, lesson="report_suspicious")
                edited.body_copy = "Manually edited scenario"
        db.commit()
    before_change = client.get(f"{path}/preview", headers=admin_headers)
    assert before_change.status_code == 200
    stale = {**admin_headers, "If-Match": before_change.headers["ETag"]}
    composed_body = (
        "Hi {{first_name}},\n\nThis BreachSim awareness exercise looks at an invoice with changed payment details."
        "\n\nWhich independent source could confirm the request, and why?"
    )
    with SessionLocal() as db:
        campaign = db.get(Campaign, UUID(campaign_ids[Channel.EMAIL]))
        scenario = campaign.scenario_links[0].scenario
        revised = add_curated_version(db, scenario, campaign.created_by_user_id, number=2, lesson="report_suspicious")
        revised.rationale_metadata = {
            "provider": "opencode-go", "model": "glm-5.3-flash", "theme": scenario.theme,
            "training_only": True, "copy_version": 2,
        }
        revised.body_copy = composed_body
        revised.cta_text = "Open test page"
        db.commit()
    with SessionLocal() as db:
        initial_risk_rows = db.query(RiskScore).count()
        initial_events = db.query(EventLog).count()
    assert client.post(path, headers=stale).status_code == 412
    assert messages == []
    with SessionLocal() as db:
        employee = db.get(Employee, employee_id)
        employee.email = "another@example.net"
        db.commit()
    assert client.get(f"{path}/preview", headers=admin_headers).status_code == 409
    assert client.post(path, headers=admin_headers).status_code == 409
    with SessionLocal() as db:
        employee = db.get(Employee, employee_id)
        employee.email = recipient
        employee.consent_status = ConsentStatus.OPTED_OUT
        db.commit()
    assert client.post(path, headers=admin_headers).status_code == 409
    with SessionLocal() as db:
        db.get(Employee, employee_id).consent_status = ConsentStatus.CONSENTED
        db.commit()
    assert messages == []
    for channel, campaign_id in campaign_ids.items():
        test_path = f"/api/v1/campaigns/{campaign_id}/test-email"
        response = client.get(f"{test_path}/preview", headers=admin_headers)
        assert response.status_code == 200, response.text
        preview = response.json()
        assert response.headers["Cache-Control"] == "no-store"
        assert response.headers["ETag"] == f'"{preview["preview_id"]}"'
        assert preview["content_source"] == "training_lesson"
        assert preview["cta_url"] == url
        assert preview["subject"] == "[BreachSim Training] Invoice/payment approval"
        if channel == Channel.EMAIL:
            assert preview["cta_text"] == "Open test page"
            assert preview["body_text"] == composed_body.replace("{{first_name}}", "Sana")
            assert preview["body_text"].replace("\n", "<br>") in preview["html_body"]
            assert "{{first_name}}" not in str(preview)
            assert "simulation" not in preview["html_body"].casefold()
            assert "BreachSim Training" not in preview["html_body"]
        else:
            expected = render_training_lesson(theme="invoice/payment approval", lesson="verify_sender")
            assert preview["cta_text"] == expected["cta_text"]
            assert preview["body_text"] == expected["body_copy"]
            assert preview["body_text"] in preview["html_body"]
        response = client.post(test_path, headers={**admin_headers, "If-Match": response.headers["ETag"]})
        assert response.json() == {"status": "accepted"}, response.text
        message = messages[-1]
        assert str(message["To"]) == preview["recipient"] == recipient
        assert str(message["From"]) == f'{preview["sender_name"]} <{preview["sender_email"]}>' == f"BreachSim Training <{sender}>"
        assert str(message["Subject"]) == preview["subject"]
        plain = message.get_body(preferencelist=("plain",)).get_content()
        sent_url = plain.strip().rsplit(" ", 1)[-1]
        base, separator, token = sent_url.partition("#test=")
        assert base == preview["cta_url"] and separator and len(token) == 22
        assert plain.strip() == f'{preview["body_text"]}\n\n{preview["cta_text"]}: {sent_url}'
        assert not list(message.iter_attachments())
        html = message.get_body(preferencelist=("html",)).get_content()
        assert ('aria-label="QR code"' in html) == (channel == Channel.QR)
        assert html.rstrip("\n") == campaign_email_test._test_html(
            preview["subject"], preview["body_text"], preview["cta_text"], sent_url, channel == Channel.QR
        )
        assert sent_url in html and token not in str(preview)
        pending = client.get(f"{test_path}/result", headers=admin_headers)
        assert pending.headers["Cache-Control"] == "no-store"
        assert pending.json()["status"] == "pending" and pending.json()["points"] is None
        assert token not in pending.text and recipient not in pending.text
        barrier = Barrier(2)

        def confirm(_):
            barrier.wait(timeout=10)
            result = client.post(confirm_path, json={"token": token})
            assert result.status_code == 200, result.text
            return result.json()

        points = WEIGHTS[EventType.SCANNED_QR if channel == Channel.QR else EventType.CLICKED_LINK]
        with ThreadPoolExecutor(max_workers=2) as pool:
            assert list(pool.map(confirm, range(2))) == [{"status": "scored", "points": points}] * 2
        scored = client.get(f"{test_path}/result", headers=admin_headers).json()
        assert scored["status"] == "scored" and scored["points"] == points
        assert scored["confirmed_at"] and scored["sent_at"] and scored["expires_at"]
        assert client.post(confirm_path, json={"token": token}).json()["points"] == points
        assert client.get(f"{test_path}/result", headers=admin_headers).json() == scored
        with SessionLocal() as db:
            assert db.get(Campaign, UUID(campaign_id)).status == CampaignStatus.APPROVED
            assert db.query(AuditLog).filter_by(
                resource_id=campaign_id, action="campaign.email_test.accepted",
            ).count() == 1
            assert db.query(EventLog).count() == initial_events and db.query(RiskScore).count() == initial_risk_rows
            stored = db.get(CampaignInboxTestReceipt, hash_token_secret(token))
            assert stored and token not in str(stored.__dict__)
            stored.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
            db.commit()
        assert client.post(confirm_path, json={"token": token}).status_code == 410
        assert client.get(f"{test_path}/result", headers=admin_headers).json()["status"] == "scored"
    # A hand-edited version retains GLM metadata but cannot supply its own mail body.
    with SessionLocal() as db:
        campaign = db.get(Campaign, UUID(campaign_ids[Channel.EMAIL]))
        scenario = campaign.scenario_links[0].scenario
        current_version = db.get(ScenarioVersion, scenario.current_version_id)
        original_body = current_version.body_copy
        current_version.body_copy = "Custom edited body"
        db.commit()
    assert client.get(f"{path}/preview", headers=admin_headers).status_code == 409
    assert client.post(path, headers=admin_headers).status_code == 409
    assert len(messages) == 2
    archived_body = (
        "BreachSim simulation\n\nMock email\n\nHi {{first_name}},\n\n"
        "The fictional ledger and sample invoice show different totals.\n\n"
        "Amount in message: 480\nAmount on record: 840"
    )
    with SessionLocal() as db:
        campaign = db.get(Campaign, UUID(campaign_ids[Channel.EMAIL]))
        scenario = campaign.scenario_links[0].scenario
        db.get(ScenarioVersion, scenario.current_version_id).body_copy = original_body
        archived = add_curated_version(db, scenario, campaign.created_by_user_id, number=3, lesson="verify_sender")
        archived.body_copy = archived_body
        archived.cta_text = "Open test page"
        archived.rationale_metadata = {
            "provider": "openuncensored", "model": "inkling-2-mini-uncensored",
            "review_provider": "openuncensored", "review_model": "inkling-2-mini-uncensored",
            "copy_version": 3, "prompt_revision": "inbox-notice-1", "training_only": True,
            "delivery_scope": "inbox_test", "theme": scenario.theme,
            "reviewed_copy_sha256": "5f30091f4ff94098d42340a9a80898880e566e9fd8b666d4ae8ec37c31859cd3",
        }
        db.commit()
    archive_preview = client.get(f"{path}/preview", headers=admin_headers)
    assert archive_preview.is_success, archive_preview.text
    assert archive_preview.json()["body_text"] == archived_body.replace("{{first_name}}", "Sana")

    # Keep the model-written body unchanged until local name personalization.
    monkeypatch.setattr(settings, "ou_api_key", SecretStr("mock-key"))
    notice = (
        "Hi {{first_name}},\n\nThe sample invoice was reviewed in this fictional Finance exercise.\n\n"
        "The record now carries the reviewed status."
    )
    instructions = "Write a short fictional status update about a reviewed invoice."
    draft_calls = []

    def model_response(request):
        assert request.url.host == "api.openuncensored.com"
        call = json.loads(request.content)
        assert call["model"] == "glm-5.3-flash-uncensored"
        context = json.loads(call["messages"][1]["content"])
        draft_calls.append(context["writing_instructions"])
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps({"body": notice})}}]})

    with httpx.Client(transport=httpx.MockTransport(model_response)) as http:
        generated = generate_training_ai_scenario(
            channel=Channel.EMAIL, theme="invoice/payment approval", difficulty=DifficultyLevel.MEDIUM,
            department="Finance", instructions=instructions,
            employee_name="Sana Example", client=http,
        )
    assert draft_calls == [instructions]
    with SessionLocal() as db:
        campaign = db.get(Campaign, UUID(campaign_ids[Channel.EMAIL]))
        scenario = campaign.scenario_links[0].scenario
        generated_version = ScenarioVersion(
            scenario_id=scenario.id, created_by_user_id=campaign.created_by_user_id, version_number=4,
            **{key: generated[key] for key in ("subject", "body_copy", "cta_text", "landing_page_copy", "rationale_metadata")},
        )
        db.add(generated_version)
        db.flush()
        scenario.current_version_id = generated_version.id
        db.commit()
    response = client.get(f"{path}/preview", headers=admin_headers)
    assert response.status_code == 200, response.text
    preview = response.json()
    assert preview["subject"] == "Invoice INV-2291 waiting for your approval"
    assert preview["cta_text"] == "Review invoice"
    assert preview["body_text"] == notice.replace("{{first_name}}", "Sana")
    # A subsequent edit must not inherit the original content digest.
    with SessionLocal() as db:
        campaign = db.get(Campaign, UUID(campaign_ids[Channel.EMAIL]))
        scenario = campaign.scenario_links[0].scenario
        db.get(ScenarioVersion, scenario.current_version_id).body_copy = (
            "Hello {{first_name}}.\n\nThe sample register is on hold in this BreachSim training exercise."
        )
        db.commit()
    assert client.get(f"{path}/preview", headers=admin_headers).status_code == 409
    assert client.post(path, headers=admin_headers).status_code == 409
    assert len(messages) == 2
    with SessionLocal() as db:
        campaign = db.get(Campaign, UUID(campaign_ids[Channel.EMAIL]))
        scenario = campaign.scenario_links[0].scenario
        db.get(ScenarioVersion, scenario.current_version_id).body_copy = notice
        db.commit()
    tokens = []
    for _ in range(2):  # existing API clients may still omit If-Match
        assert client.post(path, headers=admin_headers).status_code == 200
        assert str(messages[-1]["Subject"]) == preview["subject"]
        html = messages[-1].get_body(preferencelist=("html",)).get_content().rstrip("\n")
        plain = messages[-1].get_body(preferencelist=("plain",)).get_content().strip()
        sent_url = plain.rsplit(" ", 1)[-1]
        assert plain == f'{preview["body_text"]}\n\n{preview["cta_text"]}: {sent_url}'
        assert html.replace(sent_url, url) == preview["html_body"]
        tokens.append(sent_url.partition("#test=")[2])
    assert client.post(path, headers=admin_headers).status_code == 429
    assert len(messages) == 4
    assert len(set(tokens)) == 2
    assert client.post(confirm_path, json={"token": tokens[0]}).status_code == 200
    assert client.get(f"{path}/result", headers=admin_headers).json()["status"] == "pending"
    with SessionLocal() as db:
        campaign = db.get(Campaign, UUID(campaign_ids[Channel.EMAIL]))
        campaign.status = CampaignStatus.COMPLETED
        latest = db.get(CampaignInboxTestReceipt, hash_token_secret(tokens[-1]))
        latest.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        other_org = Organization(name="Other inbox-test workspace", slug=f"other-{uuid4()}")
        db.add(other_org)
        db.flush()
        other_campaign = Campaign(name="Other campaign", organization_id=other_org.id, channel=Channel.EMAIL,
                                  created_by_user_id=campaign.created_by_user_id)
        db.add(other_campaign)
        db.commit()
        other_id = other_campaign.id
    assert client.get(f"/api/v1/campaigns/{other_id}/test-email/result", headers=admin_headers).status_code == 404
    assert client.get(f"{path}/result", headers=admin_headers).json()["status"] == "expired"
    assert client.post(confirm_path, json={"token": tokens[-1]}).status_code == 410
    assert client.post(path, headers=admin_headers).status_code == 409


def test_built_in_generator_copy_is_accepted_for_inbox_tests():
    """The realistic template writer describes its copy; it no longer carries a lesson digest."""
    scenario = Scenario(
        title="Invoice training", theme="invoice/payment approval", channel=Channel.EMAIL,
        difficulty_level=DifficultyLevel.HIGH,
    )
    metadata = {
        "provider": "rule-based", "model": "deterministic-template-v1", "theme": scenario.theme,
        "channel": scenario.channel.value, "difficulty_level": scenario.difficulty_level.value,
    }
    version = ScenarioVersion(
        subject="Payment approval needed before the 4pm run",
        body_copy="Hi {{first_name}},\n\nAn invoice came in for your queue this morning.",
        cta_text="Review invoice", rationale_metadata=dict(metadata),
    )
    assert campaign_email_test._test_copy_is_valid(version, scenario)
    # An approved but emptied version cannot supply a message body.
    version.body_copy = "   "
    assert not campaign_email_test._test_copy_is_valid(version, scenario)
    version.body_copy = "Hi {{first_name}}, the invoice is waiting."
    # Copy moved onto another theme was written for something else.
    scenario.theme = "password reset"
    assert not campaign_email_test._test_copy_is_valid(version, scenario)
