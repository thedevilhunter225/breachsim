from __future__ import annotations

import json

import httpx
import pytest
from pydantic import SecretStr

from app.core.config import Settings
from app.services import scenario_service, training_ai


def test_existing_dotenv_discards_retired_provider_key(tmp_path):
    dotenv = tmp_path / ".env"
    dotenv.write_text("OPENCODE_GO_API_KEY=unused-test-value\n", encoding="utf-8")
    settings = Settings(_env_file=dotenv)
    assert settings.retired_opencode_key is None
    assert "retired_opencode_key" not in settings.model_dump()


def test_without_a_model_key_the_template_writer_is_used(client, admin_headers, monkeypatch):
    employee = client.get("/api/v1/employees", headers=admin_headers).json()[0]
    settings = scenario_service.settings
    monkeypatch.setattr(settings, "environment", "development")
    monkeypatch.setattr(settings, "lab_campaign_test_ai_required", False)
    monkeypatch.setattr(settings, "ou_api_key", None)
    monkeypatch.setattr(
        scenario_service, "generate_training_ai_scenario", lambda **kwargs: pytest.fail("Unexpected inbox test"),
    )
    response = client.post("/api/v1/scenarios/generate", headers=admin_headers, json={
        "employee_id": employee["id"], "channel": "email", "theme": "policy update", "difficulty_level": "low",
    })
    assert response.status_code == 201, response.text
    assert response.json()["latest_version"]["rationale_metadata"].get("delivery_scope") != "inbox_test"


def test_any_employee_uses_the_model_once_a_key_is_configured(client, admin_headers, monkeypatch):
    employee = client.get("/api/v1/employees", headers=admin_headers).json()[0]
    settings = scenario_service.settings
    monkeypatch.setattr(settings, "environment", "development")
    monkeypatch.setattr(settings, "lab_campaign_test_ai_required", False)
    monkeypatch.setattr(settings, "ou_api_key", SecretStr("ou-test"))
    monkeypatch.setattr(settings, "lab_email_fixed_recipients", "another-inbox@example.invalid")
    seen = []
    body = "Hi {{first_name}},\n\nA fictional register entry is waiting on you today."

    def provider(request):
        seen.append(json.loads(json.loads(request.content)["messages"][1]["content"]))
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps({"body": body})}}]})

    with httpx.Client(transport=httpx.MockTransport(provider)) as http:
        monkeypatch.setattr(
            scenario_service,
            "generate_training_ai_scenario",
            lambda **kwargs: training_ai.generate_training_ai_scenario(**kwargs, client=http),
        )
        response = client.post("/api/v1/scenarios/generate", headers=admin_headers, json={
            "employee_id": employee["id"], "channel": "email", "theme": "invoice/payment approval",
            "difficulty_level": "medium", "prompt_instructions": "Mention invoice INV-4471 for 2,480 USD.",
        })
    assert response.status_code == 201, response.text
    assert seen[0]["writing_instructions"] == "Mention invoice INV-4471 for 2,480 USD."
    assert seen[0]["theme"] == "invoice/payment approval"
    assert response.json()["latest_version"]["rationale_metadata"]["provider"] == "openuncensored"


def test_invalid_inbox_body_is_rejected_without_a_second_request(client, admin_headers, monkeypatch):
    employee = client.get("/api/v1/employees", headers=admin_headers).json()[0]
    settings = scenario_service.settings
    monkeypatch.setattr(settings, "environment", "development")
    monkeypatch.setattr(settings, "lab_campaign_test_ai_required", True)
    monkeypatch.setattr(settings, "lab_campaign_test_organization_slug", settings.demo_org_slug)
    monkeypatch.setattr(settings, "lab_email_fixed_recipients", employee["email"])
    monkeypatch.setattr(settings, "ou_api_key", SecretStr("ou-test"))
    instructions = "Write one sentence about a fictional invoice."
    before = len(client.get("/api/v1/scenarios", headers=admin_headers).json())
    requests = []

    def provider(request):
        assert request.url.host == "api.openuncensored.com"
        call = json.loads(request.content)
        assert call["model"] == "glm-5.3-flash-uncensored"
        data = json.loads(call["messages"][1]["content"])
        assert employee["email"] not in request.content.decode()
        assert employee["full_name"] not in request.content.decode()
        requests.append(data["writing_instructions"])
        assert data["recipient"] == "{{first_name}}"
        assert data["department"] == (employee["department_name"] or "General")
        result = {"body": "Hi {{first_name}},\n\nPlease bring a printed copy tomorrow. Open company.invalid to confirm."}
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(result)}}]})

    with httpx.Client(transport=httpx.MockTransport(provider)) as http:
        monkeypatch.setattr(
            scenario_service,
            "generate_training_ai_scenario",
            lambda **kwargs: training_ai.generate_training_ai_scenario(**kwargs, client=http),
        )
        response = client.post("/api/v1/scenarios/generate", headers=admin_headers, json={
            "employee_id": employee["id"], "channel": "email", "theme": "invoice/payment approval",
            "difficulty_level": "medium", "prompt_instructions": instructions,
        })
    assert not response.is_success
    assert requests == [instructions]
    assert len(client.get("/api/v1/scenarios", headers=admin_headers).json()) == before


@pytest.mark.parametrize("channel", ["email", "qr"])
def test_fixed_inbox_generation_uses_one_request(client, admin_headers, auditor_headers, monkeypatch, channel):
    employee = client.get("/api/v1/employees", headers=admin_headers).json()[0]
    settings = scenario_service.settings
    monkeypatch.setattr(settings, "environment", "development")
    monkeypatch.setattr(settings, "lab_campaign_test_ai_required", True)
    monkeypatch.setattr(settings, "lab_campaign_test_organization_slug", settings.demo_org_slug)
    monkeypatch.setattr(settings, "lab_email_fixed_recipients", employee["email"])
    monkeypatch.setattr(settings, "ou_api_key", None)
    payload = {
        "employee_id": employee["id"],
        "channel": channel,
        "theme": "client contract",
        "difficulty_level": "low",
        "prompt_instructions": "Use a friendly tone and give the fictional revision status.",
    }
    before = len(client.get("/api/v1/scenarios", headers=admin_headers).json())
    requests = []
    unrelated_brief = "Write a recipe for an apple pie."

    def unavailable(request):
        brief = json.loads(json.loads(request.content)["messages"][1]["content"])
        requests.append((brief["theme"], brief["channel"], request.url.host))
        if brief["writing_instructions"] == unrelated_brief:
            return httpx.Response(200, json={"choices": [{"message": {"content": '{"unsupported_brief":true}'}}]})
        if brief["channel"] == "email":
            raise httpx.ReadTimeout("upstream response delayed", request=request)
        return httpx.Response(503)

    with httpx.Client(transport=httpx.MockTransport(unavailable)) as http:
        monkeypatch.setattr(
            scenario_service,
            "generate_training_ai_scenario",
            lambda **kwargs: training_ai.generate_training_ai_scenario(**kwargs, client=http),
        )
        missing = client.post("/api/v1/scenarios/generate", headers=admin_headers, json=payload)
        assert missing.status_code == 503
        assert "OpenUncensored" in missing.json()["detail"]
        assert requests == []
        monkeypatch.setattr(settings, "ou_api_key", SecretStr("ou-test"))
        for failed_channel, theme, expected_status in [("email", "client contract", 504), ("qr", "document review", 502)]:
            failed = client.post(
                "/api/v1/scenarios/generate",
                headers=admin_headers,
                json={**payload, "theme": theme, "channel": failed_channel},
            )
            assert failed.status_code == expected_status
            assert "OpenUncensored" in failed.json()["detail"]
        incompatible = client.post(
            "/api/v1/scenarios/generate",
            headers=admin_headers,
            json={**payload, "prompt_instructions": unrelated_brief},
        )
        assert incompatible.status_code == 422
        assert "fictional status notice" in incompatible.json()["detail"]
    generator_host = "api.openuncensored.com"
    assert requests == [
        ("client contract", "email", generator_host), ("document review", "qr", generator_host),
        ("client contract", channel, generator_host),
    ]
    assert len(client.get("/api/v1/scenarios", headers=admin_headers).json()) == before

    notice = (
        "Hello {{first_name}}.\n\nThe sample contract now shows a reviewed status in this "
        "fictional BreachSim exercise.\n\nThe exercise register has been updated."
    )
    draft_calls = []

    def compose(request):
        assert request.url.host == generator_host
        call = json.loads(request.content)
        assert call["model"] == "glm-5.3-flash-uncensored"
        data = json.loads(call["messages"][1]["content"])
        draft_calls.append(data["channel"])
        assert data["writing_instructions"] == payload["prompt_instructions"]
        assert data["difficulty"] == "low"
        assert data["department"] == (employee["department_name"] or "General")
        assert employee["email"] not in request.content.decode()
        assert employee["full_name"] not in request.content.decode()
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps({"body": notice})}}]})

    with httpx.Client(transport=httpx.MockTransport(compose)) as http:
        monkeypatch.setattr(
            scenario_service,
            "generate_training_ai_scenario",
            lambda **kwargs: training_ai.generate_training_ai_scenario(**kwargs, client=http),
        )
        response = client.post("/api/v1/scenarios/generate", headers=admin_headers, json=payload)
    assert response.is_success, response.text
    assert draft_calls == [channel]
    version = response.json()["latest_version"]
    metadata = version["rationale_metadata"]
    assert metadata["provider"] == "openuncensored"
    assert metadata["model"] == "glm-5.3-flash-uncensored"
    assert metadata["copy_version"] == 3 and metadata["prompt_revision"] == "inbox-body-6"
    assert metadata["delivery_scope"] == "inbox_test"
    assert "review_model" not in metadata and "review_provider" not in metadata
    assert version["body_copy"] == notice
    assert version["preview_body_copy"] == version["body_copy"].replace(
        "{{first_name}}", employee["full_name"].split()[0]
    )
    resource = "/api/v1/scenarios/" + response.json()["id"]
    own_preview = client.get(resource, headers=admin_headers)
    assert own_preview.is_success
    assert own_preview.json()["latest_version"]["preview_body_copy"] == version["preview_body_copy"]
    restricted = client.get(resource, headers=auditor_headers)
    assert restricted.status_code == 403 or (
        restricted.is_success and restricted.json()["latest_version"].get("preview_body_copy") is None
    )
