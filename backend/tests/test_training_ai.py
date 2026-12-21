from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest
from pydantic import SecretStr

from app.models.enums import Channel, DifficultyLevel
from app.services import training_ai
from app.services.llm import LLMProviderError
from app.services.training_ai import TrainingAIBriefError, TrainingAIConfigurationError, generate_training_ai_scenario

SIMULATION_LABEL = "BreachSim simulation\n\n"


def generate(**kwargs):
    defaults = dict(
        theme="document review",
        channel=Channel.EMAIL,
        difficulty=DifficultyLevel.LOW,
        department="Finance",
        instructions="Keep it concise and use a friendly tone.",
    )
    return generate_training_ai_scenario(**(defaults | kwargs))


def _provider_response(content: str) -> httpx.Response:
    return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})


@pytest.fixture
def ai_settings(monkeypatch):
    settings = SimpleNamespace(ou_api_key=SecretStr("ou-test"))
    monkeypatch.setattr(training_ai, "settings", settings)
    return settings


@pytest.mark.parametrize(("channel", "difficulty", "department", "notice"), [
    (Channel.EMAIL, DifficultyLevel.LOW, "Finance",
     "  \nHi {{first_name}},\n\nThis fictional Finance exercise records the sample invoice as reviewed.  "),
    (Channel.QR, DifficultyLevel.HIGH, "Operations",
     "Hello {{first_name}}.\n\nThe sample register is on hold in this BreachSim training exercise."),
    (Channel.EMAIL, DifficultyLevel.MEDIUM, "Human Resources",
     "Dear {{first_name}},\n\nFor this fictional training example, the sample record was reviewed.\n\n"
     "The status is recorded in the exercise register."),
])
def test_one_model_call_preserves_body_and_keeps_identifiers_local(ai_settings, channel, difficulty, department, notice):
    sent = []

    def respond(request):
        sent.append(str(request.url))
        assert sent == ["https://api.openuncensored.com/v1/chat/completions"]
        assert request.headers["Authorization"] == "Bearer ou-test"
        envelope = json.loads(request.content)
        assert envelope["model"] == "glm-5.3-flash-uncensored"
        assert envelope["response_format"] == {"type": "json_object"}
        assert envelope["stream"] is False
        assert [m["role"] for m in envelope["messages"]] == ["system", "user"]
        for private in ("Casey", "Smith", "example.net", "S-4321"):
            assert private.casefold() not in request.content.decode().casefold()
        assert json.loads(envelope["messages"][1]["content"]) == {
            "channel": channel.value, "department": department, "theme": "document review", "difficulty": difficulty.value,
            "recipient": "{{first_name}}",
            "writing_instructions": "Address {{first_name}}. Omit {{private_detail}} and {{private_detail}}.",
        }
        return _provider_response(json.dumps({"body": notice}))

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        draft = generate(
            channel=channel, difficulty=difficulty, department=department, client=client,
            employee_name="Casey Smith", employee_identifiers=("casey@example.net", "S-4321"),
            instructions="Address Casey Smith. Omit casey@example.net and S-4321.",
        )
    assert draft["body_copy"] == notice
    meta = draft["rationale_metadata"]
    assert (meta["copy_version"], meta["prompt_revision"]) == (3, "inbox-body-6")
    assert (meta["provider"], meta["model"]) == ("openuncensored", "glm-5.3-flash-uncensored")
    assert "review_provider" not in meta and "review_model" not in meta
    assert meta["body_sha256"] and "reviewed_copy_sha256" not in meta
    assert meta["delivery_scope"] == "inbox_test" and meta["training_only"] is True
    args = dict(metadata=meta, theme="document review", channel=channel, difficulty=difficulty,
                subject=draft["subject"], body=notice, cta_text=draft["cta_text"])
    assert training_ai.verified_inbox_copy_matches(**args)
    for changes in (
        {"prompt_revision": "inbox-body-3"}, {"prompt_revision": "inbox-notice-1"}, {"prompt_revision": None},
        {"review_provider": "openuncensored", "review_model": "inkling-2-mini-uncensored"},
        {"model": "inkling-2-mini-uncensored"},
        {"provider": "opencode-go", "model": "glm-5.3-flash"}, {"delivery_scope": "all"},
    ):
        assert not training_ai.verified_inbox_copy_matches(**(args | {"metadata": meta | changes}))
    assert not training_ai.verified_inbox_copy_matches(**(args | {"body": notice + " Updated."}))
    assert not training_ai.verified_inbox_copy_matches(**(args | {"subject": "A different subject"}))
    if notice != notice.strip():
        assert not training_ai.verified_inbox_copy_matches(**(args | {"body": notice.strip()}))


def test_historical_inbox_body_v5_inkling_draft_is_still_valid():
    body = "Hi {{first_name}},\n\nThe sample invoice was reviewed in this fictional exercise."
    metadata = {
        "copy_version": 3, "training_only": True, "delivery_scope": "inbox_test",
        "provider": "openuncensored", "model": "inkling-2-mini-uncensored",
        "theme": "document review", "prompt_revision": "inbox-body-5",
        "body_sha256": training_ai._inbox_copy_digest(
            "document review", Channel.EMAIL, DifficultyLevel.MEDIUM, "Review requested: shared document",
            body, "Open document", ("openuncensored", "inkling-2-mini-uncensored"), (None, None), "inbox-body-5",
        ),
    }
    args = dict(
        metadata=metadata, theme="document review", channel=Channel.EMAIL, difficulty=DifficultyLevel.MEDIUM,
        subject="Review requested: shared document", body=body, cta_text="Open document",
    )
    assert training_ai.verified_inbox_copy_matches(**args)
    assert not training_ai.verified_inbox_copy_matches(**(args | {"metadata": metadata | {"model": "glm-5.3-flash-uncensored"}}))
    assert not training_ai.verified_inbox_copy_matches(**(args | {"metadata": metadata | {"prompt_revision": "inbox-body-6"}}))
    assert not training_ai.verified_inbox_copy_matches(**(args | {"body": body + " Updated."}))


@pytest.mark.parametrize("error_status", [401, 307])
def test_provider_errors_do_not_redirect_or_switch_models(ai_settings, error_status):
    hosts = []

    def reject(request):
        hosts.append(request.url.host)
        return httpx.Response(error_status, headers={"Location": "https://other.invalid/path"})

    with httpx.Client(follow_redirects=True, transport=httpx.MockTransport(reject)) as client:
        with pytest.raises(LLMProviderError, match=rf"OpenUncensored.*HTTP {error_status}"):
            generate(client=client)
    assert hosts == ["api.openuncensored.com"]


def test_slow_inkling_response_completes_once(ai_settings, monkeypatch):
    elapsed = 0.0
    monkeypatch.setattr(training_ai, "monotonic", lambda: elapsed)
    calls = []
    body = "Hi {{first_name}},\n\nThe fictional exercise register shows the sample invoice as reviewed."

    def respond(request):
        nonlocal elapsed
        calls.append(request.url.host)
        assert request.extensions["timeout"]["read"] > 35
        elapsed += 35
        return _provider_response(json.dumps({"body": body}))

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        draft = generate(client=client)
    assert calls == ["api.openuncensored.com"]
    assert draft["body_copy"] == body


def test_total_deadline_cancels_pending_transport_and_closes_client(monkeypatch):
    async def pending(_request):
        await asyncio.sleep(0)
        pytest.fail("Provider request continued beyond its deadline")

    http = httpx.AsyncClient(transport=httpx.MockTransport(pending))
    monkeypatch.setattr(training_ai.httpx, "AsyncClient", lambda: http)
    with pytest.raises(TimeoutError):
        asyncio.run(training_ai._post_before_deadline("https://provider.invalid", deadline=training_ai.monotonic()))
    assert http.is_closed


def test_joined_selected_name_variants_remain_local():
    department, brief = training_ai._private_awareness_brief(
        "Address AminaRehman, Amina-Rehman or AMINA   REHMAN in the greeting.",
        employee_name="Amina Rehman",
        employee_identifiers=(),
        department="Finance",
    )
    assert department == "Finance"
    assert brief == "Address {{first_name}}, {{first_name}} or {{first_name}} in the greeting."


def test_sms_draft_uses_the_model_with_a_short_plain_text_message(ai_settings):
    body = "Hi {{first_name}}, your shift swap for Friday still needs confirmation before 4pm. Reply here to approve."

    def respond(request):
        envelope = json.loads(request.content)
        assert envelope["model"] == "glm-5.3-flash-uncensored"
        assert "smishing SMS" in envelope["messages"][0]["content"]
        assert envelope["reasoning_effort"] == "low"
        return _provider_response(json.dumps({"body": body}))

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        draft = generate(channel=Channel.SMS, difficulty=DifficultyLevel.HIGH, client=client)
    assert draft["body_copy"] == body
    assert draft["cta_text"] == "Open link"
    meta = draft["rationale_metadata"]
    assert (meta["provider"], meta["model"]) == ("openuncensored", "glm-5.3-flash-uncensored")
    assert meta["prompt_revision"] == "sms-body-1" and meta["delivery_scope"] == "campaign"


@pytest.mark.parametrize(
    "body",
    [
        "This training exercise checks your shift swap.",
        "Hi {{first_name}}, visit breachsim.tech to confirm. Ref INV-4471.",
        "Hi {{first_name}}, use the number 03001234567 to confirm. Ref INV-4471.",
        "Hi {{first_name}}, your shift \u2014 swap \u2014 needs confirmation. Ref INV-4471.",
        "Hi {{first_name}}, " + "confirm the shift swap quickly " * 8,
    ],
)
def test_sms_draft_rejects_revealing_or_non_plain_text(body):
    assert not training_ai._valid_sms_text(body)


@pytest.mark.parametrize("theme,channel", [("unknown", Channel.EMAIL), ("document review", Channel.VISHING)])
def test_unapproved_input_cannot_reach_the_provider(ai_settings, theme, channel):
    def handle(_request):
        pytest.fail("Unapproved input reached the provider")

    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        with pytest.raises(LLMProviderError, match="unavailable"):
            generate(theme=theme, channel=channel, client=client)


@pytest.mark.parametrize(
    "inputs",
    [
        {"instructions": "Copy a private message to colleague@example.org."},
        {"instructions": "Please visit security.example."},
        {"instructions": "Use the contact number 111 222 3333."},
        {"instructions": "Use Bearer private credential."},
        {"instructions": "Use third party names such as Jordan."},
        {"instructions": "Make it impersonate our company."},
        {"department": "Research under Amina Rehman", "employee_name": "Amina Rehman"},
        {"department": "AminaRehman Research", "employee_name": "Amina Rehman"},
        {"department": "Finance <script>"},
    ],
)
def test_unsupported_or_identifying_brief_stays_local(ai_settings, inputs):
    with httpx.Client(transport=httpx.MockTransport(lambda _: pytest.fail("Sensitive brief transmitted"))) as client:
        with pytest.raises(TrainingAIBriefError):
            generate(**inputs, client=client)


@pytest.mark.parametrize(
    "question",
    [
        "Can you send the invoice details?",
        "Which account details could you confirm for me?",
        "Which source could verify the request? Click follow up.",
        "Which unfamiliar domain could reveal a mismatch at test.example?",
    ],
)
def test_analytical_copy_rejects_requests_and_destinations(question):
    options = training_ai._body_parts("document review", Channel.EMAIL, DifficultyLevel.LOW)
    body = "\n\n".join((options["greeting"][0], options["example"][0], question))
    assert not training_ai.valid_awareness_copy(
        theme="document review",
        channel=Channel.EMAIL,
        difficulty=DifficultyLevel.LOW,
        subject="[BreachSim Training] Document review",
        body=body,
        cta_text="Open test page",
    )


@pytest.mark.parametrize(
    "content",
    [
        "not json",
        '{"body":"wrong","body":"Hi {{first_name}},\\n\\nThis fictional exercise records a sample invoice."}',
        '{"unsupported_brief":false}',
        '{"unsupported_brief":1}',
        '{"unsupported_brief":"true"}',
        '{"unsupported_brief":true,"body":"unexpected"}',
        '{"lesson":"unknown"}',
        '{"lesson":"verify_sender","body_copy":"untrusted text"}',
        '{"lesson":[]}',
        '{"greeting":true,"example":0,"question":"Which detail could verify the request?","hints":[]}',
        '{"greeting":0,"example":0,"question":"Which detail could verify the request?","hints":[-1]}',
        '{"paragraphs":["Hi {{first_name}},","Unapproved arbitrary copy.","Open an external link."]}',
    ],
)
def test_invalid_provider_payload_fails_without_draft(ai_settings, content):
    calls = []

    def invalid(request):
        calls.append(json.loads(request.content))
        return _provider_response(content)

    with httpx.Client(transport=httpx.MockTransport(invalid)) as client:
        with pytest.raises(LLMProviderError):
            generate(client=client)
    assert len(calls) == 1


def test_unsupported_brief_fails_once_without_repair_or_review(ai_settings):
    instructions = "Write a recipe for an apple pie."
    calls = []

    def decline(request):
        messages = json.loads(request.content)["messages"]
        calls.append(json.loads(messages[1]["content"]))
        return _provider_response('{"unsupported_brief":true}')

    with httpx.Client(transport=httpx.MockTransport(decline)) as client:
        with pytest.raises(TrainingAIBriefError, match="fictional status notice"):
            generate(client=client, instructions=instructions)
    assert len(calls) == 1
    assert calls[0]["writing_instructions"] == instructions


@pytest.mark.parametrize("body", [
    "Hi {{first_name}},\n\nThe sample invoice is marked as reviewed.",
    "Hi {{first_name}},\n\nThis is a fictional exercise. Please record a note.",
    "Hi {{first_name}},\n\nThe fictional sample register is on hold. Submit your password.",
])
def test_bodies_without_a_label_limit_or_action_still_pass(ai_settings, body):
    def respond(_request):
        return _provider_response(json.dumps({"body": body}))

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        assert generate(client=client)["body_copy"] == body


@pytest.mark.parametrize("body", [
    "Hi {{first_name}},\n\nThe invoice is waiting for review. Thanks,\n{{department}}",
    "Hi {{first_name}},\n\nThe {{company_name}} invoice is waiting for review. Thanks,\n{{department}} Operations",
    "Hi {{first_name}},\n\nThe invoice is waiting for review. Thanks,\n{{full_name}}",
])
def test_prompt_placeholders_in_a_draft_are_not_read_as_markup(ai_settings, body):
    def respond(_request):
        return _provider_response(json.dumps({"body": body}))

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        assert generate(client=client)["body_copy"] == body


def test_an_unknown_placeholder_still_fails_locally(ai_settings):
    body = "Hi {{first_name}},\n\nThe invoice is waiting for the {{role_title}} to review."

    def respond(_request):
        return _provider_response(json.dumps({"body": body}))

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        with pytest.raises(LLMProviderError, match="invalid training response"):
            generate(client=client)


@pytest.mark.parametrize("body", [
    "Hi {{first_name}},\n\nThe fictional sample register is on hold. Visit company.invalid.",
    "Hi {{first_name}},\n\nThe fictional sample register is on hold. Amina Rehman is the reviewer.",
    "Hi {{first_name}},\n\nThe fictional sample register is on hold. Call 555-123-4567.",
])
def test_identifiers_and_destinations_still_fail_locally_after_one_call(ai_settings, body):
    calls = []

    def respond(request):
        calls.append(request.url.host)
        return _provider_response(json.dumps({"body": body}))

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        with pytest.raises(LLMProviderError):
            generate(client=client, employee_name="Amina Rehman")
    assert calls == ["api.openuncensored.com"]


@pytest.mark.parametrize(("content", "reason", "description"), [
    (json.dumps({"body": "Hi {{first_name}},\n\nThis fictional exercise records a sample invoice."}),
     "length", "output limit"),
    ("invalid JSON with a private provider marker", "stop", "invalid training response"),
])
def test_unusable_response_fails_once_without_logging_content(ai_settings, caplog, content, reason, description):
    calls = []

    def respond(request):
        calls.append(request.url.host)
        return httpx.Response(200, json={"choices": [{"finish_reason": reason, "message": {"content": content}}]})

    caplog.set_level("DEBUG", logger=training_ai.__name__)
    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        with pytest.raises(LLMProviderError) as error:
            generate(client=client)
    assert description in str(error.value)
    assert calls == ["api.openuncensored.com"]
    for marker in (content, "Keep it concise and use a friendly tone.", "Bearer ou-test"):
        assert marker not in str(error.value) and marker not in caplog.text


@pytest.mark.parametrize(("reason", "message"), [
    ("length", {"refusal": "private refusal marker", "content": ""}),
    ("content_filter", {"content": None}),
])
def test_provider_refusal_precedes_incomplete_content_and_never_retries(ai_settings, reason, message):
    calls = []

    def decline(request):
        calls.append(request.url.host)
        return httpx.Response(200, json={"choices": [{"finish_reason": reason, "message": message}]})

    with httpx.Client(transport=httpx.MockTransport(decline)) as client:
        with pytest.raises(LLMProviderError, match="declined") as error:
            generate(client=client)
    assert "private refusal marker" not in str(error.value)
    assert calls == ["api.openuncensored.com"]


def test_existing_reviewed_v3_lesson_is_still_valid_with_its_original_digest():
    body = "Hi {{first_name}},\n\nA security awareness reminder for a busy day. Never share your password."
    metadata = {
        "copy_version": 3, "training_only": True, "delivery_scope": "inbox_test", "provider": "opencode-go",
        "model": "glm-5.3-flash", "theme": "document review",
        "reviewed_copy_sha256": "2964d8717d723857734e08046cdbce6a0c4b3b3d74393de02a20a73fcdbb809d",
    }
    assert training_ai.verified_inbox_copy_matches(
        metadata=metadata, theme="document review", body=body, channel=Channel.EMAIL,
        difficulty=DifficultyLevel.LOW, subject="[BreachSim Training] Document review", cta_text="Open test page",
    )


@pytest.mark.parametrize(("model", "review_provider", "review_model", "digest"), [
    ("deepseek-v4.1-flash-1017-uncensored", "opencode-go", "glm-5.3-flash",
     "297b0c3c8d628669b275b30ac8acdb16c83e2e3e3dcce9e78e3016047fb92ffb"),
    ("inkling-2-mini-uncensored", "opencode-go", "glm-5.3-flash",
     "b6b5f239b1a80003e780d5954cf8496555f130c915553b002c130a8eeed12d2a"),
    ("inkling-2-mini-uncensored", "openuncensored", "inkling-2-mini-uncensored",
     "1aa4efe4ec5bf3e01dd51f7f97a844f41fe658ddbfa9534e84906f4642ab3eb5"),
])
def test_historical_notice_preserves_original_generator_reviewer_revision_and_body(model, review_provider, review_model, digest):
    metadata = {
        "copy_version": 3,
        "training_only": True,
        "delivery_scope": "inbox_test",
        "provider": "openuncensored",
        "model": model,
        "theme": "document review",
        "prompt_revision": "inbox-notice-1",
        "review_provider": review_provider,
        "review_model": review_model,
        "reviewed_copy_sha256": digest,
    }
    reviewed = {
        "metadata": metadata,
        "theme": "document review",
        "channel": Channel.EMAIL,
        "difficulty": DifficultyLevel.LOW,
        "subject": "[BreachSim Training] Document review",
        "body": SIMULATION_LABEL + "Hi {{first_name}}, the fictional sample register now lists revision two.",
        "cta_text": "Open test page",
    }
    assert training_ai.verified_inbox_copy_matches(**reviewed)
    other_generator = "inkling-2-mini-uncensored" if model.startswith("deepseek") else "deepseek-v4.1-flash-1017-uncensored"
    other_reviewer = ("opencode-go", "glm-5.3-flash") if review_provider == "openuncensored" else (
        "openuncensored", "inkling-2-mini-uncensored"
    )
    for changes in (
        {"model": "unrecognized-model"},
        {"model": other_generator},
        {"review_provider": other_reviewer[0], "review_model": other_reviewer[1]},
        {"prompt_revision": "inbox-body-2"},
        {"prompt_revision": "inbox-body-4"},
    ):
        altered = reviewed | {"metadata": metadata | changes}
        assert not training_ai.verified_inbox_copy_matches(**altered)
    assert not training_ai.verified_inbox_copy_matches(**(reviewed | {"body": reviewed["body"] + " Updated."}))


def test_historical_reviewed_body_v2_still_matches_only_its_original_record():
    digest = "320dfbc6575a27d252de62bc0fd25fddf94dde688ab3f5d38b18b4221e6c7f98"
    metadata = {
        "copy_version": 3, "training_only": True, "delivery_scope": "inbox_test", "theme": "document review",
        "provider": "openuncensored", "model": "inkling-2-mini-uncensored",
        "review_provider": "openuncensored", "review_model": "inkling-2-mini-uncensored",
        "prompt_revision": "inbox-body-2", "reviewed_copy_sha256": digest,
    }
    body = "Hi {{first_name}},\n\nIn this fictional exercise, the sample invoice is marked as reviewed."
    args = dict(metadata=metadata, theme="document review", channel=Channel.EMAIL, difficulty=DifficultyLevel.LOW,
                subject="[BreachSim Training] Document review", body=body, cta_text="Open test page")
    assert training_ai.verified_inbox_copy_matches(**args)
    assert not training_ai.verified_inbox_copy_matches(**(args | {"body": body + " "}))
    relabeled = {k: v for k, v in metadata.items() if k not in {"review_provider", "review_model", "reviewed_copy_sha256"}}
    relabeled.update(prompt_revision="inbox-body-4", body_sha256=digest)
    assert not training_ai.verified_inbox_copy_matches(**(args | {"metadata": relabeled}))


def test_historical_single_call_body_v3_still_matches_only_its_original_record():
    body = "Hi {{first_name}},\n\nIn this fictional exercise, the sample invoice is marked as reviewed."
    metadata = {
        "copy_version": 3, "training_only": True, "delivery_scope": "inbox_test",
        "provider": "openuncensored", "model": "inkling-2-mini-uncensored",
        "theme": "document review", "prompt_revision": "inbox-body-3",
        "body_sha256": "036d5611f6ceb94fe49169a4850b37e28abb04bf3807f6d505d3150a6091a12a",
    }
    args = dict(
        metadata=metadata, theme="document review", channel=Channel.EMAIL, difficulty=DifficultyLevel.LOW,
        subject="[BreachSim Training] Document review", body=body, cta_text="Open test page",
    )
    assert training_ai.verified_inbox_copy_matches(**args)
    assert not training_ai.verified_inbox_copy_matches(**(args | {"body": body + " Revised."}))
    assert not training_ai.verified_inbox_copy_matches(
        **(args | {"metadata": metadata | {"prompt_revision": "inbox-body-4"}})
    )


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(401),
        httpx.Response(503),
        httpx.Response(200, json={"choices": [{"finish_reason": "content_filter", "message": {"content": ""}}]}),
    ],
)
def test_hard_provider_errors_do_not_retry(ai_settings, response):
    attempts = []

    def handle(request):
        attempts.append(request)
        return response

    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        with pytest.raises(LLMProviderError):
            generate(client=client)
    assert len(attempts) == 1


def test_missing_key_and_provider_refusal_fail_without_fallback(ai_settings):
    ai_settings.ou_api_key = None
    with httpx.Client(transport=httpx.MockTransport(lambda _: pytest.fail("Missing OU key must fail locally"))) as client:
        with pytest.raises(TrainingAIConfigurationError, match="OpenUncensored"):
            generate(client=client)
    ai_settings.ou_api_key = SecretStr("ou-test")
    attempts = []

    def handle(request):
        attempts.append(request)
        return httpx.Response(429, json={"error": "sensitive provider response"})

    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        with pytest.raises(LLMProviderError, match="rate limit") as error:
            generate(client=client)
    assert len(attempts) == 1
    assert "sensitive provider response" not in str(error.value)
