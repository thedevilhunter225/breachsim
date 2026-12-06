from __future__ import annotations

import uuid

from app.db.session import SessionLocal
from app.models.entities import Employee, EventLog, Organization
from app.models.enums import Channel, EventType
from app.services.analytics import build_dashboard


def test_channel_rates_include_accepted_and_observed_participants_once(client):
    with SessionLocal() as db:
        org = Organization(name="Channel metrics", slug=f"metrics-{uuid.uuid4().hex}")
        db.add(org)
        db.flush()
        participant_events = [
            [EventType.PROVIDER_ACCEPTED, EventType.DELIVERED, EventType.SCANNED_QR, EventType.CLICKED_REPORT],
            [EventType.PROVIDER_ACCEPTED],
            [EventType.SCANNED_QR, EventType.SCANNED_QR],
            [EventType.CLICKED_REPORT, EventType.MARKED_SPAM],
        ]
        for index, event_types in enumerate(participant_events):
            employee = Employee(organization_id=org.id, employee_id=str(index), full_name=f"Test {index}",
                                email=f"metrics-{index}@example.org", role_title="Test participant")
            db.add(employee)
            db.flush()
            for event_type in event_types:
                db.add(EventLog(organization_id=org.id, employee_id=employee.id, channel=Channel.QR,
                                event_type=event_type, pseudo_event_id=uuid.uuid4().hex))
        db.flush()
        dashboard = build_dashboard(db, org.id)
        row = next(item for item in dashboard.channel_performance if item["channel"] == "qr")
        assert row["delivered"] == 1
        assert row["failure_rate"] == 50.0
        assert row["resilience_rate"] == 25.0


def test_risk_intelligence_returns_department_reports(client, admin_headers):
    response = client.get("/api/v1/analytics/risk-intelligence", headers=admin_headers)
    assert response.status_code == 200, response.text

    payload = response.json()
    assert payload["overview"]["monitored_employees"] >= 1
    assert payload["department_reports"]
    assert "department" in payload["department_reports"][0]
    assert "behavior_trend" in payload["department_reports"][0]


def test_adaptive_recommendations_only_use_permitted_themes(client, admin_headers):
    policy = client.get("/api/v1/policies/current", headers=admin_headers).json()
    policy.pop("id", None)
    policy.pop("organization_id", None)
    original_themes = list(policy["allowed_themes"])
    policy["allowed_themes"] = ["document review"]
    assert client.put("/api/v1/policies/current", json=policy, headers=admin_headers).status_code == 200
    try:
        payload = client.get("/api/v1/analytics/risk-intelligence", headers=admin_headers).json()
        assert payload["adaptive_recommendations"]
        assert {row["recommended_theme"] for row in payload["adaptive_recommendations"]} == {"document review"}
    finally:
        # The test database is shared across modules; restore the themes other tests use.
        policy["allowed_themes"] = original_themes
        client.put("/api/v1/policies/current", json=policy, headers=admin_headers)
