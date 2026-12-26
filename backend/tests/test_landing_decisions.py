from __future__ import annotations

from app.core.config import settings
from app.db.session import SessionLocal
from app.models.entities import DeliveryAttempt, Employee, EventLog, LandingToken, RiskScore, TrainingAssignment
from app.models.enums import DeliveryStatus


def _sandbox_landing_token(client, admin_headers, manager_headers, name: str) -> str:
    employee = client.get("/api/v1/employees", headers=manager_headers).json()[0]
    scenario = client.post(
        "/api/v1/scenarios/generate",
        json={"employee_id": employee["id"], "channel": "email", "theme": "document review", "difficulty_level": "low"},
        headers=manager_headers,
    ).json()
    client.post(f"/api/v1/scenarios/{scenario['id']}/approve", headers=admin_headers)
    campaign = client.post(
        "/api/v1/campaigns",
        json={
            "name": name,
            "channel": "email",
            "target_employee_ids": [employee["id"]],
            "scenario_ids": [scenario["id"]],
            "requires_second_approval": False,
        },
        headers=manager_headers,
    ).json()
    client.post(f"/api/v1/campaigns/{campaign['id']}/request-approval", headers=manager_headers)
    client.post(f"/api/v1/campaigns/{campaign['id']}/approve", headers=admin_headers)
    attempts = client.post(f"/api/v1/campaigns/{campaign['id']}/launch-sandbox", headers=admin_headers).json()
    return attempts[0]["preview_payload"]["preview_url"].rstrip("/").split("/")[-1]


def _events_for(token: str) -> list[EventLog]:
    session = SessionLocal()
    try:
        landing = session.query(LandingToken).filter(LandingToken.token == token).one()
        return session.query(EventLog).filter(EventLog.landing_token_id == landing.id).all()
    finally:
        session.close()


def test_first_landing_answer_wins_and_is_returned_on_reload(client, admin_headers, manager_headers):
    token = _sandbox_landing_token(client, admin_headers, manager_headers, "Landing first answer")
    assert client.get(f"/api/v1/public/training/{token}").json()["recorded_decision"] is None

    first = client.post(
        f"/api/v1/public/training/{token}/events",
        json={"event_type": "submitted_form_boolean", "metadata": {"simulation_choice": "would_provide_details"}},
    )
    assert first.status_code == 200, first.text

    replay = client.post(f"/api/v1/public/training/{token}/events", json={"event_type": "clicked_report"})
    assert replay.status_code == 409
    assert replay.json()["detail"]["recorded_decision"]["event_type"] == "submitted_form_boolean"

    reloaded = client.get(f"/api/v1/public/training/{token}").json()
    assert reloaded["recorded_decision"]["event_type"] == "submitted_form_boolean"
    assert reloaded["recorded_decision"]["occurred_at"].endswith("+00:00"), "times carry their UTC offset"
    decisions = [event for event in _events_for(token) if event.event_type.value in {"submitted_form_boolean", "clicked_report"}]
    assert len(decisions) == 1


def test_page_reloads_do_not_inflate_visit_counts(client, admin_headers, manager_headers):
    token = _sandbox_landing_token(client, admin_headers, manager_headers, "Landing reload")
    for _ in range(3):
        response = client.post(f"/api/v1/public/training/{token}/events", json={"event_type": "visited_landing_page"})
        assert response.status_code == 200, response.text
    visits = [event for event in _events_for(token) if event.event_type.value == "visited_landing_page"]
    assert len(visits) == 1


def test_public_pages_cannot_report_server_side_events(client, admin_headers, manager_headers):
    token = _sandbox_landing_token(client, admin_headers, manager_headers, "Landing server events")
    for event_type in ["training_completed", "delivered", "opened_email", "answered_call"]:
        response = client.post(f"/api/v1/public/training/{token}/events", json={"event_type": event_type})
        assert response.status_code == 422, (event_type, response.text)


def test_assessment_links_score_live_entries_only_and_do_not_assign_lessons(
    client, admin_headers, manager_headers, monkeypatch,
):
    token = _sandbox_landing_token(client, admin_headers, manager_headers, "Assessment-only exercise")
    with SessionLocal() as db:
        landing = db.query(LandingToken).filter_by(token=token).one()
        employee = db.get(Employee, landing.employee_id)
        monkeypatch.setattr(settings, "email_qr_assessment_workspace", employee.organization.slug)
        employee_id, attempt_id, campaign_id = employee.id, landing.delivery_attempt_id, landing.campaign_id
        baseline = employee.risk_score

    path = f"/api/v1/public/training/{token}"
    redirect = f"/api/v1/public/l/{token}"
    initial_ids = {event.id for event in _events_for(token)}
    assert client.get(path).json() == {
        "assessment_only": True, "sandbox_preview": True, "landing_type": "email", "assessment_entry_path": None,
    }
    assert client.get(redirect, follow_redirects=False).status_code == 302
    for event in ("clicked_link", "submitted_form_boolean"):
        assert client.post(f"{path}/events", json={"event_type": event}).json()["recorded"] is False
    with SessionLocal() as db:
        assert db.get(Employee, employee_id).risk_score == baseline
        assert {event.id for event in _events_for(token)} == initial_ids
        # A live SMTP submission has both the live flag and provider acceptance.
        attempt = db.get(DeliveryAttempt, attempt_id)
        assert attempt.status == DeliveryStatus.SANDBOXED
        attempt.sandbox_mode = False
        attempt.status = DeliveryStatus.ACCEPTED
        db.commit()

    assert client.get(path).json()["assessment_entry_path"] == f"/l/{token}"
    assert {event.id for event in _events_for(token)} == initial_ids
    for _ in range(2):
        assert client.get(redirect, follow_redirects=False).status_code == 302
    assert client.post(f"{path}/events", json={"event_type": "clicked_link"}).json()["recorded"] is False
    assert [event.event_type.value for event in _events_for(token) if event.id not in initial_ids] == ["clicked_link"]
    with SessionLocal() as db:
        assert db.query(TrainingAssignment).filter_by(employee_id=employee_id, campaign_id=campaign_id).count() == 0
        latest_risk = (
            db.query(RiskScore)
            .filter(RiskScore.employee_id == employee_id)
            .order_by(RiskScore.created_at.desc())
            .first()
        )
        assert latest_risk is not None and latest_risk.reason_breakdown.get("clicked_link", 0) > 0
