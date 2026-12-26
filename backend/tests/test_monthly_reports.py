"""Focused monthly report checks; runnable with unittest without the shared test DB."""

from __future__ import annotations

import unittest
import uuid
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.api.routes.audit import download_audit_csv, download_campaign_report, download_monthly_report
from app.db.base import Base
from app.models.entities import (
    Campaign,
    CampaignRun,
    CampaignTarget,
    DeliveryAttempt,
    Employee,
    EventLog,
    Organization,
    ReportExport,
    RiskScore,
    SimulationResponse,
    TrainingAssignment,
)
from app.models.enums import Channel, DeliveryStatus, EventType
from app.services.reports import (
    build_campaign_html,
    build_monthly_html,
    export_monthly_html,
    gather_campaign_evidence,
    gather_monthly_evidence,
    resolve_report_period,
)


def utc(year: int, month: int, day: int, hour: int = 0, minute: int = 0) -> datetime:
    return datetime(year, month, day, hour, minute, tzinfo=timezone.utc)


class MonthlyReportTests(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = create_engine("sqlite+pysqlite:///:memory:")
        Base.metadata.create_all(self.engine)
        self.db = Session(self.engine)
        self.org = Organization(name="Example Workspace", slug="example-workspace", timezone="Asia/Karachi")
        self.db.add(self.org)
        self.db.flush()
        self.campaign = Campaign(
            organization_id=self.org.id,
            created_by_user_id=uuid.uuid4(),
            name="Prior month campaign",
            channel=Channel.EMAIL,
            created_at=utc(2026, 2, 25),
        )
        self.db.add(self.campaign)
        self.db.flush()
        self.employees = []
        for index in range(3):
            employee = Employee(
                organization_id=self.org.id,
                employee_id=f"EMP-{index}",
                full_name=f"Employee {index}",
                email=f"employee{index}@example.com",
                role_title="Analyst",
            )
            self.db.add(employee)
            self.db.flush()
            self.db.add(CampaignTarget(campaign_id=self.campaign.id, employee_id=employee.id))
            self.employees.append(employee)
        self.db.commit()

    def tearDown(self) -> None:
        self.db.close()
        self.engine.dispose()

    def event(
        self, employee: Employee, event_type: EventType, moment: datetime, attempt: DeliveryAttempt | None = None
    ) -> EventLog:
        event = EventLog(
            organization_id=self.org.id,
            campaign_id=self.campaign.id,
            employee_id=employee.id,
            delivery_attempt_id=attempt.id if attempt else None,
            event_type=event_type,
            channel=Channel.EMAIL,
            pseudo_event_id=str(uuid.uuid4()),
            occurred_at=moment,
        )
        self.db.add(event)
        return event

    def attempt(self, employee: Employee, moment: datetime, status: DeliveryStatus, sandbox: bool) -> DeliveryAttempt:
        attempt = DeliveryAttempt(
            campaign_id=self.campaign.id, employee_id=employee.id, channel=Channel.EMAIL,
            status=status, sandbox_mode=sandbox, created_at=moment,
        )
        self.db.add(attempt)
        self.db.flush()
        return attempt

    def test_preview_only_month_excludes_attempts_events_and_recipients(self) -> None:
        employee = self.employees[0]
        preview = self.attempt(employee, utc(2026, 3, 1), DeliveryStatus.SANDBOXED, True)
        self.event(employee, EventType.DELIVERED, utc(2026, 3, 1), preview)
        self.event(employee, EventType.CLICKED_LINK, utc(2026, 3, 2), preview)
        self.db.commit()
        period = resolve_report_period(self.db, self.org.id, "2026-03")
        data = gather_monthly_evidence(self.db, self.org.id, period)
        self.assertEqual(data["campaigns"], [])
        self.assertEqual(data["by_channel"], {})
        self.assertEqual(data["totals"]["sandboxed"], 1)
        for key in ("attempts", "targets", "engaged_targets", "risky_actions", "accepted", "delivered"):
            self.assertEqual(data["totals"][key], 0, key)
        self.assertNotIn(self.campaign.name, build_monthly_html(self.db, self.org.id, period))
        history = gather_campaign_evidence(self.db, self.org.id, self.campaign.id)
        self.assertEqual(history["metrics"]["attempts"], 1)
        self.assertEqual(history["metrics"]["risky_actions"], 1)

    def test_mixed_attempts_preserve_real_status_and_ignore_cross_month_preview_activity(self) -> None:
        first, second, third = self.employees
        live = self.attempt(first, utc(2026, 3, 2), DeliveryStatus.ACCEPTED, False)
        self.event(first, EventType.CLICKED_REPORT, utc(2026, 3, 3), live)
        late_preview = self.attempt(first, utc(2026, 3, 4), DeliveryStatus.SANDBOXED, False)
        self.event(first, EventType.CLICKED_LINK, utc(2026, 3, 5), late_preview)
        prior_preview = self.attempt(second, utc(2026, 2, 26), DeliveryStatus.ACCEPTED, True)
        preview_click = self.event(second, EventType.CLICKED_LINK, utc(2026, 3, 6), prior_preview)
        self.db.flush()
        self.db.add(TrainingAssignment(
            campaign_id=self.campaign.id, employee_id=second.id, source_event_id=preview_click.id,
            module_id=uuid.uuid4(), created_at=utc(2026, 3, 6),
        ))
        self.db.add(SimulationResponse(
            campaign_id=self.campaign.id, organization_id=self.org.id, employee_id=second.id,
            delivery_attempt_id=prior_preview.id, channel=Channel.EMAIL, occurred_at=utc(2026, 3, 6),
            step_key="preview", response_key="test",
        ))
        self.attempt(third, utc(2026, 3, 7), DeliveryStatus.ACCEPTED, True)
        self.db.commit()
        period = resolve_report_period(self.db, self.org.id, "2026-03")
        data = gather_monthly_evidence(self.db, self.org.id, period)
        totals = data["totals"]
        self.assertEqual(totals["sandboxed"], 2)
        self.assertEqual(totals["attempts"], 1)
        self.assertEqual(totals["accepted"], 1)
        self.assertEqual(totals["targets"], 1)
        self.assertEqual(totals["training_assigned"], 0)
        self.assertEqual(totals["risky_actions"], 0)
        self.assertEqual(totals["resilience_rate"], 100.0)
        self.assertEqual(data["campaigns"][0]["rows"][0]["delivery_status"], "accepted")

    def test_zero_denominator_does_not_imply_a_measured_zero_percent(self) -> None:
        period = resolve_report_period(self.db, self.org.id, "2026-03")
        monthly = build_monthly_html(self.db, self.org.id, period)
        self.assertIn("Failure and resilience rates are unavailable", monthly)
        self.assertNotIn("0.0%", monthly)
        campaign = build_campaign_html(self.db, self.org.id, self.campaign.id, period=period)
        self.assertIn('Failure rate</div><div class="value">—</div>', campaign)
        self.assertIn('Resilience rate</div><div class="value">—</div>', campaign)

    def test_campaign_rows_include_untouched_targets_and_chronological_recovery(self) -> None:
        self.event(self.employees[0], EventType.CLICKED_LINK, utc(2026, 3, 5, 8))
        self.event(self.employees[0], EventType.CLICKED_REPORT, utc(2026, 3, 5, 9))
        self.event(self.employees[1], EventType.CLICKED_REPORT, utc(2026, 3, 6, 8))
        self.event(self.employees[1], EventType.CLICKED_LINK, utc(2026, 3, 6, 9))
        for employee, delivery_status in zip(
            self.employees,
            (DeliveryStatus.ACCEPTED, DeliveryStatus.DELIVERED, DeliveryStatus.FAILED),
        ):
            self.db.add(DeliveryAttempt(
                campaign_id=self.campaign.id,
                employee_id=employee.id,
                channel=Channel.EMAIL,
                status=delivery_status,
                sandbox_mode=False,
                created_at=utc(2026, 3, 4),
            ))
        self.db.commit()

        period = resolve_report_period(self.db, self.org.id, "2026-03")
        evidence = gather_campaign_evidence(self.db, self.org.id, self.campaign.id, period=period)
        outcomes = {row["employee"].id: row["outcome"] for row in evidence["rows"]}
        self.assertEqual(outcomes[self.employees[0].id], "Recovered")
        self.assertEqual(outcomes[self.employees[1].id], "Compromised")
        self.assertEqual(outcomes[self.employees[2].id], "No interaction")
        self.assertEqual(evidence["metrics"]["targets"], 3)
        self.assertEqual(evidence["metrics"]["no_interaction_targets"], 1)
        self.assertEqual(evidence["metrics"]["failure_rate"], 66.7)
        self.assertEqual(evidence["metrics"]["accepted"], 2)
        self.assertEqual(evidence["metrics"]["delivered"], 1)
        self.assertEqual(evidence["metrics"]["failed"], 1)

    def test_local_month_boundaries_and_prior_month_campaign_activity(self) -> None:
        period = resolve_report_period(self.db, self.org.id, "2026-03")
        self.assertEqual(period.start_utc, utc(2026, 2, 28, 19))
        self.assertEqual(period.end_utc, utc(2026, 3, 31, 19))
        current = resolve_report_period(self.db, self.org.id, now=utc(2026, 2, 28, 20))
        self.assertEqual(current.month, "2026-03")

        self.event(self.employees[0], EventType.CLICKED_LINK, period.start_utc)
        self.event(self.employees[0], EventType.CLICKED_REPORT, utc(2026, 3, 20))
        self.event(self.employees[1], EventType.CLICKED_LINK, period.end_utc)
        self.db.add_all([
            RiskScore(organization_id=self.org.id, employee_id=self.employees[0].id, score=30, calculated_at=utc(2026, 2, 28, 18, 59)),
            RiskScore(organization_id=self.org.id, employee_id=self.employees[0].id, score=20, calculated_at=utc(2026, 3, 31, 18, 59)),
            RiskScore(organization_id=self.org.id, employee_id=self.employees[0].id, score=99, calculated_at=period.end_utc),
            RiskScore(organization_id=self.org.id, employee_id=self.employees[1].id, score=42, calculated_at=utc(2026, 2, 27)),
            RiskScore(organization_id=self.org.id, employee_id=self.employees[2].id, score=90, calculated_at=utc(2026, 3, 5)),
        ])
        self.db.commit()

        data = gather_monthly_evidence(self.db, self.org.id, period)
        self.assertEqual(len(data["campaigns"]), 1)
        self.assertEqual(data["totals"]["targets"], 1)
        self.assertEqual(data["totals"]["recovered_targets"], 1)
        self.assertEqual(data["totals"]["no_interaction_targets"], 0)
        self.assertEqual(data["risk"]["improved"], 1)
        self.assertEqual(data["risk"]["unchanged"], 1)
        self.assertEqual(data["risk"]["comparable"], 2)
        self.assertEqual(data["risk"]["average_start"], 36.0)
        self.assertEqual(data["risk"]["average_end"], 31.0)
        self.assertEqual(data["risk"]["by_employee"][self.employees[2].id], (None, 90))
        self.assertEqual(data["risk"]["by_employee"][self.employees[0].id], (30, 20))
        content = build_monthly_html(self.db, self.org.id, period)
        self.assertIn("Prior month campaign", content)
        self.assertIn("Recorded deliveries", content)
        self.assertIn("No attempt this month", content)
        self.assertNotIn("employee0@example.com", content)

    def test_invalid_month_is_rejected_and_invalid_workspace_zone_falls_back_to_utc(self) -> None:
        with self.assertRaises(HTTPException) as raised:
            resolve_report_period(self.db, self.org.id, "2026-13")
        self.assertEqual(raised.exception.status_code, 422)
        self.org.timezone = "Invalid/Zone"
        self.db.commit()
        period = resolve_report_period(self.db, self.org.id, "2026-03")
        self.assertEqual(period.timezone, "UTC")
        self.assertEqual(period.start_utc, utc(2026, 3, 1))

    def test_run_in_month_keeps_untouched_recipients_in_denominator(self) -> None:
        self.db.add(CampaignRun(
            organization_id=self.org.id,
            campaign_id=self.campaign.id,
            created_by_user_id=uuid.uuid4(),
            idempotency_key="monthly-run-1",
            scenario_snapshot={},
            policy_snapshot={},
            branding_snapshot={},
            delivery_snapshot={},
            created_at=utc(2026, 3, 3),
        ))
        self.db.commit()
        period = resolve_report_period(self.db, self.org.id, "2026-03")
        data = gather_monthly_evidence(self.db, self.org.id, period)
        self.assertEqual(data["totals"]["targets"], 3)
        self.assertEqual(data["totals"]["no_interaction_targets"], 3)

    def test_run_recipient_snapshot_does_not_pull_unrelated_current_targets(self) -> None:
        run = CampaignRun(
            organization_id=self.org.id,
            campaign_id=self.campaign.id,
            created_by_user_id=uuid.uuid4(),
            idempotency_key="monthly-run-late-attempt",
            scenario_snapshot={},
            policy_snapshot={},
            branding_snapshot={},
            delivery_snapshot={},
            created_at=utc(2026, 3, 31, 18),
        )
        self.db.add(run)
        self.db.flush()
        self.db.add(DeliveryAttempt(
            campaign_run_id=run.id,
            campaign_id=self.campaign.id,
            employee_id=self.employees[0].id,
            channel=Channel.EMAIL,
            status=DeliveryStatus.QUEUED,
            sandbox_mode=False,
            created_at=utc(2026, 3, 31, 20),
        ))
        self.db.commit()
        period = resolve_report_period(self.db, self.org.id, "2026-03")
        data = gather_monthly_evidence(self.db, self.org.id, period)
        self.assertEqual(data["totals"]["targets"], 1)
        self.assertEqual(data["totals"]["attempts"], 0)
        self.assertEqual(data["totals"]["no_interaction_targets"], 1)

    def test_monthly_export_records_period_without_exposing_identity(self) -> None:
        period = resolve_report_period(self.db, self.org.id, "2026-03")
        with patch("app.services.reports.persist_evidence", return_value="private-report-reference"):
            report = export_monthly_html(self.db, self.org.id, uuid.uuid4(), period)
        stored = self.db.query(ReportExport).filter(ReportExport.id == report.id).one()
        self.assertEqual(stored.report_type, "monthly")
        self.assertEqual(stored.format, "html")
        self.assertEqual(stored.filters["month"], "2026-03")
        self.assertEqual(stored.filters["timezone"], "Asia/Karachi")
        self.assertEqual(stored.filters["window_end_utc"], utc(2026, 3, 31, 19).isoformat())

    def test_every_download_is_recorded_with_the_correct_scope(self) -> None:
        actor = SimpleNamespace(id=uuid.uuid4(), organization_id=self.org.id, roles=[])
        with patch("app.services.reports.persist_evidence", return_value="private-report-reference"):
            monthly = download_monthly_report(self.db, month="2026-03", user=actor)
            campaign = download_campaign_report(self.campaign.id, self.db, month="2026-03", user=actor)
            campaign_csv = download_campaign_report(self.campaign.id, self.db, format="csv", user=actor)
            audit_csv = download_audit_csv(self.db, user=actor)
        self.assertIn("breachsim-monthly-2026-03.html", monthly.headers["content-disposition"])
        self.assertIn("breachsim-campaign-", campaign.headers["content-disposition"])
        self.assertIn(".csv", campaign_csv.headers["content-disposition"])
        self.assertIn("breachsim-audit-log.csv", audit_csv.headers["content-disposition"])
        exports = self.db.query(ReportExport).all()
        self.assertEqual(len(exports), 4)
        by_type = {(item.report_type, item.format): item for item in exports}
        self.assertEqual(by_type[("monthly", "html")].filters["month"], "2026-03")
        self.assertEqual(by_type[("campaign", "html")].filters["month"], "2026-03")
        self.assertEqual(by_type[("campaign", "csv")].filters["scope"], "all_time")
        self.assertEqual(by_type[("audit", "csv")].filters["scope"], "all_time")


if __name__ == "__main__":
    unittest.main()
