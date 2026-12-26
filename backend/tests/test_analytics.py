from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from app.core.config import settings
from app.db.session import SessionLocal
from app.models.entities import Campaign, DeliveryAttempt, Department, Employee, EventLog, Organization, RiskScore, User
from app.models.enums import Channel, DeliveryStatus, EmployeeStatus, EventType
from app.services.analytics import build_dashboard, build_risk_intelligence
from app.services.metrics import summarize_delivery_attempts, summarize_opportunities
from app.services.scoring import recalculate_employee_risk


def _risk_employee(db):
    org = Organization(name="Risk indicators", slug=f"risk-indicators-{uuid.uuid4().hex}")
    db.add(org)
    db.flush()
    department = Department(organization_id=org.id, name="Research", code="RES")
    db.add(department)
    db.flush()
    employee = Employee(
        organization_id=org.id, department_id=department.id, employee_id="1",
        full_name="Example Analyst", email="analyst@example.org", role_title="Analyst",
    )
    db.add(employee)
    db.flush()
    return employee


def test_indicator_tracks_measured_behavior_and_returns_to_zero_after_reset(client):
    with SessionLocal() as db:
        employee = _risk_employee(db)
        org_id = employee.organization_id

        def measure(expected, event_type=None, channel=Channel.EMAIL):
            if event_type:
                db.add(EventLog(
                    organization_id=org_id, employee_id=employee.id, channel=channel,
                    event_type=event_type, pseudo_event_id=uuid.uuid4().hex,
                ))
                db.flush()
            assert recalculate_employee_risk(db, employee).score == expected
            report = build_risk_intelligence(db, org_id)
            summary, = report.employee_summaries
            recommendation, = report.adaptive_recommendations
            assert summary.risk_score == recommendation.current_risk_score == expected
            assert recommendation.estimated_fall_likelihood == report.overview.average_risk_score == expected
            assert report.department_reports[0].avg_risk_score == expected
            return summary

        assert measure(0).last_interaction_at is None
        empty = build_risk_intelligence(db, org_id).department_reports[0]
        assert empty.link_recipients == empty.email_recipients == 0
        assert empty.click_rate == empty.report_rate == empty.opened_email_rate == 0
        assert measure(0, EventType.PROVIDER_ACCEPTED).last_interaction_at is None
        delivered = build_risk_intelligence(db, org_id).department_reports[0]
        assert delivered.link_recipients == delivered.email_recipients == 1
        assert delivered.last_activity_at is None
        assert measure(20, EventType.CLICKED_LINK).link_clicks == 1
        assert measure(0, EventType.CLICKED_REPORT).reports == 1
        measured = measure(15, EventType.SCANNED_QR, Channel.QR)
        assert measured.qr_scans == measured.link_clicks == measured.reports == 1
        assert measured.risky_actions == 2
        assert measured.last_interaction_at is not None
        assert sum(point.value for point in build_dashboard(db, org_id).trend) == 3
        assert measure(5, EventType.TRAINING_COMPLETED).training_completed == 1

        # Keep the delivery record when resetting the test employee's behavioral history.
        db.query(EventLog).filter(
            EventLog.employee_id == employee.id, EventLog.event_type != EventType.PROVIDER_ACCEPTED,
        ).delete()
        reset = measure(0)
        assert reset.risky_actions == reset.qr_scans == reset.link_clicks == reset.reports == 0
        assert reset.training_completed == 0
        assert reset.last_interaction_at is None
        assert sum(point.value for point in build_dashboard(db, org_id).trend) == 0


def test_previews_and_delivery_updates_do_not_count_as_employee_activity(client):
    with SessionLocal() as db:
        employee = _risk_employee(db)
        org_id = employee.organization_id
        user = User(organization_id=org_id, email="insights-admin@example.org",
                    full_name="Test Admin", password_hash="unused-in-test")
        db.add(user)
        db.flush()
        campaign = Campaign(organization_id=org_id, created_by_user_id=user.id,
                            name="Test analytics", channel=Channel.EMAIL)
        db.add(campaign)
        db.flush()
        for status, sandbox, event_type in (
            (DeliveryStatus.SANDBOXED, False, EventType.CLICKED_LINK),
            (DeliveryStatus.ACCEPTED, True, EventType.CLICKED_REPORT),
            (DeliveryStatus.DELIVERED, False, EventType.DELIVERED),
            (DeliveryStatus.BOUNCED, False, EventType.BOUNCED),
        ):
            attempt = DeliveryAttempt(
                campaign_id=campaign.id, employee_id=employee.id, channel=Channel.EMAIL,
                status=status, sandbox_mode=sandbox,
            )
            db.add(attempt)
            db.flush()
            db.add(EventLog(
                organization_id=org_id, employee_id=employee.id, campaign_id=campaign.id,
                delivery_attempt_id=attempt.id, channel=Channel.EMAIL,
                event_type=event_type, pseudo_event_id=uuid.uuid4().hex,
            ))
        db.flush()
        score = recalculate_employee_risk(db, employee)
        assert score.score == 0
        assert "clicked_link" not in score.reason_breakdown
        assert "clicked_report" not in score.reason_breakdown
        report = build_risk_intelligence(db, org_id)
        summary, = report.employee_summaries
        department, = report.department_reports
        recommendation, = report.adaptive_recommendations
        assert summary.risk_score == recommendation.estimated_fall_likelihood == 0
        assert summary.risky_actions == summary.link_clicks == summary.reports == 0
        assert summary.last_interaction_at is department.last_activity_at is None
        assert department.risky_interactions == department.report_events == 0
        assert department.top_behavior_signals == []
        assert sum(point.value for point in department.behavior_trend) == 0
        assert recommendation.reason_breakdown["recent_activity"] == recommendation.priority_score == 0
        dashboard = build_dashboard(db, org_id)
        assert dashboard.delivery_overview.submitted_attempts == 2
        assert dashboard.delivery_overview.delivery_confirmed == dashboard.delivery_overview.bounced == 1
        assert sum(point.value for point in dashboard.trend) == 0
        email = next(row for row in dashboard.channel_performance if row["channel"] == "email")
        assert email["clicks"] == email["reports"] == email["risky_actions"] == 0


def test_risk_summaries_follow_identity_visibility_and_include_all_active_employees(client):
    with SessionLocal() as db:
        employee = _risk_employee(db)
        org_id = employee.organization_id
        for index in range(2, 11):
            db.add(Employee(
                organization_id=org_id, employee_id=str(index), role_title="Analyst",
                full_name=f"Analyst {index}", email=f"analyst-{index}@example.org",
                status=EmployeeStatus.INACTIVE if index == 10 else EmployeeStatus.ACTIVE,
            ))
        db.flush()
        private = build_risk_intelligence(db, org_id)
        assert private.can_view_identities is False
        assert len(private.employee_summaries) == private.overview.monitored_employees == 9
        names = {row.employee_id: row.employee_name for row in private.employee_summaries}
        assert all(key.startswith("anon-") and value.startswith("Employee ") for key, value in names.items())
        assert all(names[row.employee_id] == row.employee_name for row in private.adaptive_recommendations)
        for field in (str(employee.id), employee.full_name, employee.email):
            assert field not in private.model_dump_json()
        named = build_risk_intelligence(db, org_id, include_identities=True)
        assert named.can_view_identities is True
        assert len(named.employee_summaries) == 9
        assert {row.employee_id: row.employee_name for row in named.employee_summaries}[str(employee.id)] == employee.full_name
        assert all(row.employee_name != "Analyst 10" for row in named.employee_summaries)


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


def test_submission_success_uses_final_attempts_not_click_events():
    statuses = [
        DeliveryStatus.ACCEPTED,
        DeliveryStatus.DELIVERED,
        DeliveryStatus.BOUNCED,
        DeliveryStatus.FAILED,
        DeliveryStatus.UNKNOWN,
        DeliveryStatus.SANDBOXED,
        DeliveryStatus.QUEUED,
        DeliveryStatus.PROCESSING,
        DeliveryStatus.SUPPRESSED,
    ]
    attempts = [SimpleNamespace(status=status, sandbox_mode=False) for status in statuses]
    attempts.append(SimpleNamespace(status=DeliveryStatus.DELIVERED, sandbox_mode=True))
    summary = summarize_delivery_attempts(attempts)
    assert summary.submitted_attempts == 5
    assert summary.provider_accepted == 2
    assert summary.delivery_confirmed == 1
    assert summary.bounced == summary.failed == summary.unknown == 1
    assert summary.submission_success_rate == 40.0


def test_opportunity_rates_are_unique_by_campaign_and_recipient():
    employee_id = uuid.uuid4()
    campaign_a, campaign_b = uuid.uuid4(), uuid.uuid4()
    attempts = [
        SimpleNamespace(id=uuid.uuid4(), campaign_id=campaign_id, employee_id=employee_id,
                        channel=Channel.EMAIL, status=DeliveryStatus.ACCEPTED)
        for campaign_id in [campaign_a, campaign_b]
    ]
    events = [
        SimpleNamespace(delivery_attempt_id=attempts[0].id, campaign_id=campaign_a,
                        employee_id=employee_id, channel=Channel.EMAIL, event_type=event_type)
        for event_type in [EventType.VISITED_LANDING_PAGE, EventType.CLICKED_LINK, EventType.CLICKED_LINK]
    ]
    metrics = summarize_opportunities(attempts, events)["email"]
    assert len(metrics.reached_pairs) == 2
    assert metrics.risky_actions == 2
    assert metrics.click_rate == metrics.failure_rate == 50.0


def test_report_rate_uses_only_recipients_with_a_reporting_option():
    attempts = [
        SimpleNamespace(id=uuid.uuid4(), campaign_id=uuid.uuid4(), employee_id=uuid.uuid4(),
                        channel=channel, status=DeliveryStatus.ACCEPTED, preview_payload={"provider": provider})
        for channel, provider in [
            (Channel.EMAIL, "business_smtp"), (Channel.EMAIL, "microsoft_graph"),
            (Channel.QR, "microsoft_graph"), (Channel.SMS, None),
        ]
    ]

    def report(attempt):
        return SimpleNamespace(delivery_attempt_id=attempt.id, campaign_id=attempt.campaign_id,
                               employee_id=attempt.employee_id, channel=attempt.channel, event_type=EventType.CLICKED_REPORT)

    unlinked = SimpleNamespace(delivery_attempt_id=None, campaign_id=attempts[0].campaign_id,
                               employee_id=attempts[0].employee_id, channel=Channel.EMAIL, event_type=EventType.OPENED_EMAIL)
    ordinary = summarize_opportunities(attempts, [report(attempts[1]), unlinked])
    assert len(ordinary["email"].reached_pairs) == 2
    assert len(ordinary["email"].reportable_pairs) == 1
    assert ordinary["email"].report_rate == 100
    assert len(ordinary["qr"].reportable_pairs) == 1
    limited = summarize_opportunities(attempts, [report(attempts[3])], assessment_only=True)
    assert not limited["email"].reportable_pairs and not limited["qr"].reportable_pairs
    assert len(limited["sms"].reportable_pairs) == 1
    assert limited["sms"].report_rate == 100
    historical = summarize_opportunities(attempts, [report(attempts[1])], assessment_only=True)
    assert historical["email"].report_rate == 100


def test_dashboard_acceptance_and_clicks_have_separate_denominators(client, monkeypatch):
    with SessionLocal() as db:
        org = Organization(name="Attempt metrics", slug=f"attempt-metrics-{uuid.uuid4().hex}")
        db.add(org)
        db.flush()
        user = User(organization_id=org.id, email=f"metrics-admin-{uuid.uuid4().hex}@example.org",
                    full_name="Metrics Admin", password_hash="unused-in-test")
        db.add(user)
        db.flush()
        campaign = Campaign(organization_id=org.id, created_by_user_id=user.id,
                            name="Test campaign", channel=Channel.EMAIL)
        db.add(campaign)
        department = Department(organization_id=org.id, name="Test finance", code="TF")
        db.add(department)
        db.flush()
        employees = []
        for index in range(2):
            employee = Employee(organization_id=org.id, department_id=department.id,
                                employee_id=f"A-{index}",
                                full_name=f"Target {index}", email=f"target-{index}@example.org",
                                role_title="Analyst")
            db.add(employee)
            employees.append(employee)
        db.flush()
        attempts = []
        for employee in employees:
            attempt = DeliveryAttempt(campaign_id=campaign.id, employee_id=employee.id,
                                      channel=Channel.EMAIL, status=DeliveryStatus.ACCEPTED,
                                      sandbox_mode=False)
            db.add(attempt)
            attempts.append(attempt)
        db.flush()
        for event_type in [EventType.VISITED_LANDING_PAGE, EventType.CLICKED_LINK, EventType.CLICKED_LINK]:
            db.add(EventLog(organization_id=org.id, employee_id=employees[0].id,
                            campaign_id=campaign.id, delivery_attempt_id=attempts[0].id,
                            channel=Channel.EMAIL, event_type=event_type,
                            pseudo_event_id=uuid.uuid4().hex))
        db.flush()
        dashboard = build_dashboard(db, org.id)
        kpis = {item.label: item.value for item in dashboard.kpis}
        assert kpis["Delivery Success"] == 100.0
        assert kpis["Click Rate"] == 50.0
        assert dashboard.delivery_overview.submitted_attempts == 2
        assert dashboard.delivery_overview.provider_accepted == 2
        assert dashboard.delivery_overview.delivery_confirmed == 0
        email = next(row for row in dashboard.channel_performance if row["channel"] == "email")
        assert email["accepted"] == email["reached"] == 2
        assert email["delivered"] == 0
        assert email["failure_rate"] == 50.0
        insights = build_risk_intelligence(db, org.id)
        assert insights.department_reports[0].click_rate == 50.0
        assert insights.department_reports[0].reportable_recipients == 2
        monkeypatch.setattr(settings, "email_qr_assessment_workspace", org.slug)
        restricted = build_dashboard(db, org.id)
        email = next(row for row in restricted.channel_performance if row["channel"] == "email")
        assert email["reportable_recipients"] == 0 and email["reached"] == 2
        department = build_risk_intelligence(db, org.id).department_reports[0]
        assert department.link_recipients == 2 and department.reportable_recipients == 0
        assert department.click_rate == 50.0


def test_risk_history_does_not_backfill_current_score_to_earlier_days(client):
    with SessionLocal() as db:
        org = Organization(name="Risk history", slug=f"risk-history-{uuid.uuid4().hex}")
        db.add(org)
        db.flush()
        department = Department(organization_id=org.id, name="Finance", code="FIN")
        db.add(department)
        db.flush()
        employee = Employee(organization_id=org.id, department_id=department.id,
                            employee_id="R-1", full_name="Risk Target", email="risk-target@example.org",
                            role_title="Analyst", risk_score=80, status=EmployeeStatus.ACTIVE)
        db.add(employee)
        db.flush()
        now = datetime.now(timezone.utc)
        employee.created_at = now - timedelta(days=10)
        db.add(RiskScore(organization_id=org.id, employee_id=employee.id,
                         department_id=department.id, score=80,
                         calculated_at=now - timedelta(days=2)))
        db.flush()
        report = build_risk_intelligence(db, org.id)
        trend = report.department_reports[0].risk_trend
        assert trend[0].value == 0.0
        assert trend[-1].value == 80.0
        assert report.overview.high_risk_employees == 1


def test_department_improvement_is_observed_score_change_not_inverse_risk(client):
    with SessionLocal() as db:
        org = Organization(name="Observed improvement", slug=f"observed-improvement-{uuid.uuid4().hex}")
        db.add(org)
        db.flush()
        department = Department(organization_id=org.id, name="Operations", code="OPS")
        db.add(department)
        db.flush()
        employee = Employee(organization_id=org.id, department_id=department.id,
                            employee_id="I-1", full_name="Observed Target",
                            email="observed-target@example.org", role_title="Analyst", risk_score=30)
        unmeasured = Employee(organization_id=org.id, department_id=department.id,
                              employee_id="I-2", full_name="Unmeasured Target",
                              email="unmeasured-target@example.org", role_title="Analyst", risk_score=0)
        db.add_all([employee, unmeasured])
        db.flush()
        now = datetime.now(timezone.utc)
        db.add_all([
            RiskScore(organization_id=org.id, employee_id=employee.id, department_id=department.id,
                      score=70, calculated_at=now - timedelta(days=2)),
            RiskScore(organization_id=org.id, employee_id=employee.id, department_id=department.id,
                      score=30, calculated_at=now - timedelta(days=1)),
        ])
        db.flush()
        insight = build_dashboard(db, org.id).vulnerable_departments[0]
        assert insight.avg_risk_score == 15.0
        assert insight.improvement_score == 40.0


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
