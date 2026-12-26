from __future__ import annotations

import re
import smtplib
import uuid
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock
from urllib.parse import urlsplit

import pytest

from app.db.session import SessionLocal
from app.models.entities import Campaign, CampaignTarget, DeliveryAttempt, Employee, LandingToken
from app.services.delivery import _qr_email_html
from tests.test_business_smtp import _smtp_campaign


@pytest.fixture
def smtp_transport(monkeypatch):
    session = MagicMock(spec=smtplib.SMTP)
    session.__enter__.return_value = session
    session.send_message.return_value = {}
    factory = Mock(return_value=session)
    monkeypatch.setattr(smtplib, "SMTP", factory)
    monkeypatch.setattr("app.api.routes.enterprise._dns_txt", lambda name: [])
    return factory, session


def test_legacy_qr_html_personalizes_one_template_without_changing_it(monkeypatch):
    template = SimpleNamespace(
        subject="Team update for {{first_name}}",
        body_copy="Hi {{first_name}},\n\nAn update for {{full_name}} in {{department}}.\n\n{{company_name}}",
    )
    original = vars(template).copy()
    organization = SimpleNamespace(name="Example company")
    monkeypatch.setattr("app.services.delivery._qr_html_table", lambda value: f"QR:{value}")
    rendered = {}

    for name in ("Ali", "Arun"):
        employee = SimpleNamespace(full_name=name, department=SimpleNamespace(name="Finance"))
        url = f"https://example.test/q/{name.lower()}-existing-link"
        rendered[name] = _qr_email_html(
            organization=organization, employee=employee, latest_version=template, scan_url=url,
        )
        assert f"Team update for {name}" in rendered[name]
        assert f"Hi {name}," in rendered[name]
        assert f"An update for {name} in Finance." in rendered[name]
        assert "Dear " not in rendered[name]
        assert "{{" not in rendered[name]
        assert f'href="{url}"' in rendered[name]
        assert f"QR:{url}" in rendered[name]

    assert "Hi Arun," not in rendered["Ali"]
    assert "Hi Ali," not in rendered["Arun"]
    assert rendered["Ali"] != rendered["Arun"]
    assert vars(template) == original


def test_legacy_qr_html_escapes_values_after_local_personalization(monkeypatch):
    template = SimpleNamespace(subject="Update: {{full_name}}", body_copy="Hi {{first_name}},\n\n{{department}}")
    employee = SimpleNamespace(full_name="Ali <Reviewer>", department=SimpleNamespace(name="Finance & Operations"))
    monkeypatch.setattr("app.services.delivery._qr_html_table", lambda value: "QR")

    rendered = _qr_email_html(
        organization=SimpleNamespace(name="Example"), employee=employee, latest_version=template,
        scan_url="https://example.test/q/existing-link?source=mail&view=qr",
    )

    assert "Update: Ali &lt;Reviewer&gt;" in rendered
    assert "<Reviewer>" not in rendered
    assert "Finance &amp; Operations" in rendered
    assert "source=mail&amp;view=qr" in rendered
    assert template.subject == "Update: {{full_name}}"


@pytest.mark.parametrize("channel", ["email", "qr"])
def test_business_smtp_reuses_template_with_separate_recipient_names_and_links(
    client, admin_headers, monkeypatch, smtp_transport, channel,
):
    _, transport = smtp_transport
    campaign_id, _, _, first, second = _smtp_campaign(client, admin_headers, monkeypatch, channel)
    template_subject = "Team update for {{first_name}}"
    template_body = "Hi {{first_name}},\n\nYour team update is ready.\n\n{{company_name}}"
    employee_names = {first["email"]: "Ali", second["email"]: "Arun"}

    with SessionLocal() as db:
        campaign = db.get(Campaign, uuid.UUID(campaign_id))
        version = next(
            version for version in campaign.scenario_links[0].scenario.versions
            if version.id == campaign.scenario_links[0].scenario.current_version_id
        )
        version_id = version.id
        version.subject = template_subject
        version.body_copy = template_body
        db.get(Employee, uuid.UUID(first["id"])).full_name = "Ali"
        db.get(Employee, uuid.UUID(second["id"])).full_name = "Arun"
        db.add(CampaignTarget(campaign_id=campaign.id, employee_id=uuid.UUID(second["id"]), target_group_label="test"))
        db.commit()

    response = client.post(
        f"/api/v1/campaigns/{campaign_id}/runs",
        headers={**admin_headers, "Idempotency-Key": f"recipient-copy-{uuid.uuid4()}"}, json={},
    )
    assert response.status_code == 202, response.text
    assert response.json()["accepted_count"] == 2, response.text
    assert transport.send_message.call_count == 2
    urls = {}
    for call in transport.send_message.call_args_list:
        message = call.args[0]
        recipient = str(message["To"])
        name = employee_names[recipient]
        other_name = "Arun" if name == "Ali" else "Ali"
        html = message.get_body(preferencelist=("html",)).get_content()
        plain = message.get_body(preferencelist=("plain",)).get_content()
        assert str(message["Subject"]) == f"Team update for {name}"
        assert f"Hi {name}," in html and f"Hi {name}," in plain
        assert f"Hi {other_name}," not in html and f"Hi {other_name}," not in plain
        assert "{{" not in html and "{{" not in plain
        url = re.search(r'href="([^"]+)"', html).group(1)
        assert urlsplit(url).path.startswith("/q/" if channel == "qr" else "/l/")
        urls[recipient] = url
    assert len(set(urls.values())) == 2

    with SessionLocal() as db:
        campaign = db.get(Campaign, uuid.UUID(campaign_id))
        stored_version = next(version for version in campaign.scenario_links[0].scenario.versions if version.id == version_id)
        assert stored_version.subject == template_subject
        assert stored_version.body_copy == template_body
        attempts = db.query(DeliveryAttempt).filter_by(campaign_run_id=uuid.UUID(response.json()["id"])).all()
        assert len(attempts) == 2
        for attempt in attempts:
            employee = db.get(Employee, attempt.employee_id)
            token = db.query(LandingToken).filter_by(delivery_attempt_id=attempt.id).one()
            assert token.employee_id == employee.id
            assert urlsplit(urls[employee.email]).path.rsplit("/", 1)[1].split(".", 1)[0] == token.token_public_id
            assert attempt.preview_payload["body_text"] == template_body
