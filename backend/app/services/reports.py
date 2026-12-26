"""Evidence exports.

A campaign report has to stand up as evidence: an assessor should be able to read one
document and follow the whole chain — who approved the simulation, what was sent, who
interacted, where in the pressure sequence they complied or verified, what remediation
was assigned, and how the risk score moved as a result.

Exports are written to disk *and* returned inline so the console can stream a download
without a second round trip to the filesystem.
"""

from __future__ import annotations

import csv
import html
import io
import json
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import HTTPException, status
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.core.crypto import pseudonymous_id
from app.models.entities import (
    AuditLog,
    Campaign,
    CampaignRun,
    DeliveryAttempt,
    Employee,
    EventLog,
    ImpersonationPersona,
    Organization,
    ReportExport,
    RiskScore,
    Scenario,
    SimulationResponse,
    TrainingAssignment,
    User,
)
from app.models.enums import (
    PROTECTIVE_EVENT_TYPES,
    RISKY_EVENT_TYPES,
    DeliveryStatus,
    EventType,
    UserRole,
)
from app.services.evidence_store import persist_evidence
from app.services.metrics import TRANSPORT_EVENTS, preview_filter

CHANNEL_LABELS = {
    "email": "Email phishing",
    "sms": "SMS / smishing",
    "qr": "QR phishing",
    "vishing": "Voice / vishing",
    "deepfake": "Synthetic media impersonation",
}

ACCEPTED_STATUSES = {DeliveryStatus.ACCEPTED, DeliveryStatus.DELIVERED}


@dataclass(frozen=True)
class ReportPeriod:
    month: str
    timezone: str
    start_utc: datetime
    end_utc: datetime

    def filters(self) -> dict[str, str]:
        return {
            "month": self.month,
            "timezone": self.timezone,
            "window_start_utc": self.start_utc.isoformat(),
            "window_end_utc": self.end_utc.isoformat(),
        }


def resolve_report_period(
    db: Session,
    organization_id,
    month: str | None = None,
    *,
    now: datetime | None = None,
) -> ReportPeriod:
    """Use the organization's calendar month and a half-open UTC query window."""
    organization = db.query(Organization).filter(Organization.id == organization_id).first()
    if organization is None:
        raise HTTPException(status_code=404, detail="Organization not found")
    try:
        zone = ZoneInfo(organization.timezone or "UTC")
        zone_name = organization.timezone or "UTC"
    except (ZoneInfoNotFoundError, ValueError):
        zone = ZoneInfo("UTC")
        zone_name = "UTC"
    if month is None:
        month = (now or datetime.now(timezone.utc)).astimezone(zone).strftime("%Y-%m")
    if not re.fullmatch(r"\d{4}-(?:0[1-9]|1[0-2])", month):
        raise HTTPException(status_code=422, detail="month must be YYYY-MM")
    year, number = map(int, month.split("-"))
    if not 1 <= year <= 9999 or year == 9999 and number == 12:
        raise HTTPException(status_code=422, detail="month is out of range")
    start = datetime(year, number, 1, tzinfo=zone)
    next_year, next_number = (year + 1, 1) if number == 12 else (year, number + 1)
    end = datetime(next_year, next_number, 1, tzinfo=zone)
    return ReportPeriod(month, zone_name, start.astimezone(timezone.utc), end.astimezone(timezone.utc))


def _as_utc(value: datetime) -> datetime:
    return (value if value.tzinfo else value.replace(tzinfo=timezone.utc)).astimezone(timezone.utc)


def _fmt(value: datetime | None) -> str:
    if not value:
        return "-"
    moment = value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    return moment.strftime("%Y-%m-%d %H:%M UTC")


def _record(db: Session, *, organization_id, user_id, report_type: str, fmt: str, path: str, filters: dict) -> ReportExport:
    report = ReportExport(
        organization_id=organization_id,
        generated_by_user_id=user_id,
        report_type=report_type,
        format=fmt,
        path=path,
        filters=filters,
    )
    db.add(report)
    db.commit()
    db.refresh(report)
    return report


# --------------------------------------------------------------------------------------
# Audit CSV
# --------------------------------------------------------------------------------------

def audit_actor_names(db: Session, organization_id) -> dict[str, str]:
    return {
        str(user.id): user.full_name
        for user in db.query(User).filter(User.organization_id == organization_id).all()
    }


def audit_actor_label(row: AuditLog, actor_names: dict[str, str]) -> str:
    """Who performed an audited action, in words an auditor can read."""
    if row.user_id is not None:
        return actor_names.get(str(row.user_id), "Former operator")
    if row.action.startswith("employee."):
        # Opt-out and deletion requests made by the employee through the portal.
        return "Employee (self-service)"
    return "System"


def build_audit_csv(db: Session, organization_id) -> str:
    rows = (
        db.query(AuditLog)
        .filter(AuditLog.organization_id == organization_id)
        .order_by(AuditLog.occurred_at.desc())
        .all()
    )
    actor_names = audit_actor_names(db, organization_id)

    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(["occurred_at", "actor", "action", "resource_type", "resource_id", "details"])
    for row in rows:
        writer.writerow(
            [
                _fmt(row.occurred_at),
                audit_actor_label(row, actor_names),
                row.action,
                row.resource_type,
                row.resource_id or "",
                # JSON, not a Python repr, so the export can be parsed by other tools.
                json.dumps(row.details or {}, sort_keys=True, default=str),
            ]
        )
    return buffer.getvalue()


def export_audit_csv(db: Session, organization_id, user_id, *, content: str | None = None) -> ReportExport:
    content = content if content is not None else build_audit_csv(db, organization_id)
    path = persist_evidence(
        content.encode("utf-8"),
        organization_id=organization_id,
        report_type="audit",
        extension="csv",
        content_type="text/csv; charset=utf-8",
    )
    return _record(
        db,
        organization_id=organization_id,
        user_id=user_id,
        report_type="audit",
        fmt="csv",
        path=path,
        filters={"scope": "all_time"},
    )


# --------------------------------------------------------------------------------------
# Campaign evidence pack
# --------------------------------------------------------------------------------------

def gather_campaign_evidence(
    db: Session,
    organization_id,
    campaign_id,
    *,
    period: ReportPeriod | None = None,
) -> dict[str, Any]:
    """Assemble tenant-scoped evidence, including targets who never interacted."""

    campaign = (
        db.query(Campaign)
        .filter(Campaign.organization_id == organization_id, Campaign.id == campaign_id)
        .first()
    )
    if not campaign:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Campaign not found")

    organization = db.query(Organization).filter(Organization.id == organization_id).first()
    attempt_query = db.query(DeliveryAttempt).filter(DeliveryAttempt.campaign_id == campaign_id)
    event_query = db.query(EventLog).filter(EventLog.organization_id == organization_id, EventLog.campaign_id == campaign_id)
    response_query = db.query(SimulationResponse).filter(
        SimulationResponse.organization_id == organization_id, SimulationResponse.campaign_id == campaign_id
    )
    assignment_query = db.query(TrainingAssignment).filter(TrainingAssignment.campaign_id == campaign_id)
    preview_count = 0
    if period:
        # A response this month may belong to a preview from a previous month.
        # Use the attempt's own status, since one campaign can have both kinds.
        preview = preview_filter()
        preview_ids = select(DeliveryAttempt.id).where(DeliveryAttempt.campaign_id == campaign_id, preview)
        preview_events = select(EventLog.id).where(
            EventLog.organization_id == organization_id, EventLog.campaign_id == campaign_id,
            EventLog.delivery_attempt_id.in_(preview_ids),
        )
        attempt_query = attempt_query.filter(
            DeliveryAttempt.created_at >= period.start_utc, DeliveryAttempt.created_at < period.end_utc
        )
        preview_count = attempt_query.filter(preview).count()
        attempt_query = attempt_query.filter(~preview)
        event_query = event_query.filter(
            EventLog.occurred_at >= period.start_utc, EventLog.occurred_at < period.end_utc,
            or_(EventLog.delivery_attempt_id.is_(None), EventLog.delivery_attempt_id.not_in(preview_ids)),
        )
        response_query = response_query.filter(
            SimulationResponse.occurred_at >= period.start_utc, SimulationResponse.occurred_at < period.end_utc,
            or_(SimulationResponse.delivery_attempt_id.is_(None), SimulationResponse.delivery_attempt_id.not_in(preview_ids)),
            or_(SimulationResponse.event_id.is_(None), SimulationResponse.event_id.not_in(preview_events)),
        )
        assignment_query = assignment_query.filter(
            TrainingAssignment.created_at >= period.start_utc, TrainingAssignment.created_at < period.end_utc,
            or_(TrainingAssignment.source_event_id.is_(None), TrainingAssignment.source_event_id.not_in(preview_events)),
        )
    attempts = attempt_query.all()
    events = event_query.order_by(EventLog.occurred_at.asc(), EventLog.id.asc()).all()
    responses = response_query.order_by(SimulationResponse.occurred_at.asc(), SimulationResponse.id.asc()).all()
    assignments = assignment_query.all()

    # A later-month response to an old campaign should not pull every historical
    # target into that month's denominator. Run-linked attempts are the recipient
    # snapshot for runs started this month, even if their attempt timestamp differs.
    run_recipient_ids: set[Any] = set()
    has_run_without_attempts = False
    if period:
        run_ids = [run_id for (run_id,) in db.query(CampaignRun.id).filter(
            CampaignRun.organization_id == organization_id,
            CampaignRun.campaign_id == campaign_id,
            CampaignRun.created_at >= period.start_utc,
            CampaignRun.created_at < period.end_utc,
        ).all()]
        if run_ids:
            run_attempts = db.query(DeliveryAttempt.employee_id, preview.label("is_preview")).filter(
                DeliveryAttempt.campaign_id == campaign_id, DeliveryAttempt.campaign_run_id.in_(run_ids)
            ).all()
            run_recipient_ids = {row.employee_id for row in run_attempts if not row.is_preview}
            # A preview-only run must not pull in all configured recipients.
            has_run_without_attempts = not run_attempts
    configured_targets = {
        target.employee_id for target in campaign.targets
    } if period is None or has_run_without_attempts else set()
    employee_ids = configured_targets | run_recipient_ids | {attempt.employee_id for attempt in attempts} | {
        event.employee_id for event in events if event.employee_id
    } | {response.employee_id for response in responses} | {assignment.employee_id for assignment in assignments}
    employees = {
        employee.id: employee
        for employee in db.query(Employee).filter(Employee.organization_id == organization_id, Employee.id.in_(employee_ids)).all()
    } if employee_ids else {}

    scenario = None
    persona = None
    if campaign.scenario_links:
        scenario = db.query(Scenario).filter(
            Scenario.organization_id == organization_id, Scenario.id == campaign.scenario_links[0].scenario_id
        ).first()
        if scenario and scenario.persona_id:
            persona = (
                db.query(ImpersonationPersona)
                .filter(ImpersonationPersona.organization_id == organization_id, ImpersonationPersona.id == scenario.persona_id)
                .first()
            )

    users = {
        str(user.id): user.full_name
        for user in db.query(User).filter(User.organization_id == organization_id).all()
    }

    risky = [event for event in events if event.event_type in RISKY_EVENT_TYPES]
    protective = [
        event
        for event in events
        if event.event_type in PROTECTIVE_EVENT_TYPES and event.event_type != EventType.TRAINING_COMPLETED
    ]

    # One row per configured recipient, even when no delivery or interaction exists.
    per_employee: dict[Any, dict[str, Any]] = defaultdict(
        lambda: {"risky_events": [], "protective_events": [], "neutral": False, "steps": [], "training": 0, "attempts": []}
    )
    for employee_id in employees:
        per_employee[employee_id]
    for attempt in attempts:
        per_employee[attempt.employee_id]["attempts"].append(attempt)
    for event in events:
        if not event.employee_id:
            continue
        if event.event_type in RISKY_EVENT_TYPES:
            per_employee[event.employee_id]["risky_events"].append(event)
        elif event.event_type in PROTECTIVE_EVENT_TYPES and event.event_type != EventType.TRAINING_COMPLETED:
            per_employee[event.employee_id]["protective_events"].append(event)
        elif event.event_type not in TRANSPORT_EVENTS and event.event_type != EventType.TRAINING_COMPLETED:
            per_employee[event.employee_id]["neutral"] = True
    for response in responses:
        per_employee[response.employee_id]["steps"].append(response)
        per_employee[response.employee_id]["neutral"] = True
    for assignment in assignments:
        per_employee[assignment.employee_id]["training"] += 1

    rows = []
    for employee_id, stats in per_employee.items():
        employee = employees.get(employee_id)
        if not employee:
            continue
        risky_events = stats["risky_events"]
        protective_events = stats["protective_events"]
        if risky_events and protective_events and _as_utc(protective_events[-1].occurred_at) > _as_utc(risky_events[-1].occurred_at):
            outcome = "Recovered"
        elif risky_events:
            outcome = "Compromised"
        elif protective_events:
            outcome = "Resilient"
        elif stats["neutral"]:
            outcome = "Interacted"
        else:
            outcome = "No interaction"
        steps = sorted(stats["steps"], key=lambda step: (_as_utc(step.occurred_at), step.step_index))
        first_unsafe = next((step for step in steps if not step.is_safe_action and step.risk_weight > 0), None)
        recipient_attempts = sorted(stats["attempts"], key=lambda attempt: _as_utc(attempt.created_at))
        rows.append(
            {
                "employee": employee,
                "outcome": outcome,
                "risky": len(risky_events),
                "protective": len(protective_events),
                "training": stats["training"],
                "steps": steps,
                "breaking_point": first_unsafe.step_key if first_unsafe else None,
                "delivery_status": recipient_attempts[-1].status.value if recipient_attempts else "not attempted",
            }
        )
    order = {"Compromised": 0, "Recovered": 1, "Resilient": 2, "Interacted": 3, "No interaction": 4}
    rows.sort(key=lambda row: (order[row["outcome"]], str(row["employee"].id)))

    # Rates use the stable recipient opportunity count, including untouched targets.
    targets = len(rows)
    engaged = sum(1 for row in rows if row["outcome"] != "No interaction")
    compromised_targets = sum(1 for row in rows if row["outcome"] == "Compromised")
    recovered_targets = sum(1 for row in rows if row["outcome"] == "Recovered")
    resilient_targets = sum(1 for row in rows if row["outcome"] == "Resilient")
    accepted_attempts = {attempt.id for attempt in attempts if attempt.status in ACCEPTED_STATUSES}
    delivered_attempts = {attempt.id for attempt in attempts if attempt.status == DeliveryStatus.DELIVERED}
    delivered_attempts.update(
        event.delivery_attempt_id for event in events
        if event.event_type == EventType.DELIVERED and event.delivery_attempt_id in accepted_attempts
    )

    return {
        "campaign": campaign,
        "organization": organization,
        "scenario": scenario,
        "persona": persona,
        "attempts": attempts,
        "events": events,
        "responses": responses,
        "assignments": assignments,
        "employees": employees,
        "users": users,
        "rows": rows,
        "metrics": {
            "targets": targets,
            "attempts": len(attempts),
            "accepted": len(accepted_attempts),
            "delivered": len(delivered_attempts),
            "failed": sum(attempt.status == DeliveryStatus.FAILED for attempt in attempts),
            "bounced": sum(attempt.status == DeliveryStatus.BOUNCED for attempt in attempts),
            "unknown": sum(attempt.status == DeliveryStatus.UNKNOWN for attempt in attempts),
            "sandboxed": preview_count if period else sum(attempt.status == DeliveryStatus.SANDBOXED for attempt in attempts),
            "engaged_targets": engaged,
            "risky_actions": len(risky),
            "protective_actions": len(protective),
            "training_assigned": len(assignments),
            "compromised_targets": compromised_targets,
            "recovered_targets": recovered_targets,
            "resilient_targets": resilient_targets,
            "interacted_targets": sum(row["outcome"] == "Interacted" for row in rows),
            "no_interaction_targets": sum(row["outcome"] == "No interaction" for row in rows),
            "failure_rate": round((compromised_targets + recovered_targets) / targets * 100, 1) if targets else 0.0,
            "resilience_rate": round(resilient_targets / targets * 100, 1) if targets else 0.0,
            "event_breakdown": Counter(event.event_type.value for event in events),
        },
    }


def _can_view_named_identities(db: Session, organization_id, user_id) -> bool:
    organization = db.query(Organization).filter(Organization.id == organization_id).first()
    if not organization or organization.reporting_identity_mode.value != "named":
        return False
    user = db.query(User).filter(User.id == user_id, User.organization_id == organization_id).first()
    return bool(user and any(link.role.name == UserRole.RISK_IDENTITY_VIEWER for link in user.roles))


def _report_identity(organization_id, employee: Employee, include_identities: bool) -> tuple[str, str]:
    if include_identities:
        return employee.full_name, employee.email
    label = pseudonymous_id(str(organization_id), str(employee.id))[:10].upper()
    return f"Employee {label}", ""


def risk_snapshots(db: Session, organization_id, period: ReportPeriod) -> dict[str, Any]:
    """Latest employee scores strictly before each boundary; never infer history from current state."""
    employee_ids = {
        row.id for row in db.query(Employee.id).filter(Employee.organization_id == organization_id).all()
    }
    scores = (
        db.query(RiskScore)
        .filter(
            RiskScore.organization_id == organization_id,
            RiskScore.employee_id.isnot(None),
            RiskScore.calculated_at < period.end_utc,
        )
        .all()
    )
    scores.sort(key=lambda row: (_as_utc(row.calculated_at), str(row.id)))
    before: dict[Any, int] = {}
    after: dict[Any, int] = {}
    for score in scores:
        if score.employee_id not in employee_ids:
            continue
        if _as_utc(score.calculated_at) < period.start_utc:
            before[score.employee_id] = score.score
        if _as_utc(score.calculated_at) < period.end_utc:
            after[score.employee_id] = score.score
    comparable = [employee_id for employee_id in employee_ids if employee_id in before and employee_id in after]
    return {
        "by_employee": {employee_id: (before.get(employee_id), after.get(employee_id)) for employee_id in employee_ids},
        "scored_at_start": len(before),
        "scored_at_end": len(after),
        "comparable": len(comparable),
        "improved": sum(after[employee_id] < before[employee_id] for employee_id in comparable),
        "worsened": sum(after[employee_id] > before[employee_id] for employee_id in comparable),
        "unchanged": sum(after[employee_id] == before[employee_id] for employee_id in comparable),
        "average_start": round(sum(before[employee_id] for employee_id in comparable) / len(comparable), 1) if comparable else None,
        "average_end": round(sum(after[employee_id] for employee_id in comparable) / len(comparable), 1) if comparable else None,
    }


def gather_monthly_evidence(db: Session, organization_id, period: ReportPeriod) -> dict[str, Any]:
    """Summarize all campaign activity in the workspace's local calendar month."""
    organization = db.query(Organization).filter(Organization.id == organization_id).first()
    if organization is None:
        raise HTTPException(status_code=404, detail="Organization not found")
    attempt_campaign_ids = {
        campaign_id for (campaign_id,) in (
            db.query(DeliveryAttempt.campaign_id)
            .join(Campaign, Campaign.id == DeliveryAttempt.campaign_id)
            .filter(
                Campaign.organization_id == organization_id,
                DeliveryAttempt.created_at >= period.start_utc,
                DeliveryAttempt.created_at < period.end_utc,
            )
            .all()
        )
    }
    event_campaign_ids = {
        campaign_id for (campaign_id,) in (
            db.query(EventLog.campaign_id)
            .filter(
                EventLog.organization_id == organization_id,
                EventLog.campaign_id.isnot(None),
                EventLog.occurred_at >= period.start_utc,
                EventLog.occurred_at < period.end_utc,
            )
            .all()
        )
    }
    run_campaign_ids = {
        campaign_id for (campaign_id,) in (
            db.query(CampaignRun.campaign_id)
            .filter(
                CampaignRun.organization_id == organization_id,
                CampaignRun.created_at >= period.start_utc,
                CampaignRun.created_at < period.end_utc,
            )
            .all()
        )
    }
    campaign_ids = attempt_campaign_ids | event_campaign_ids | run_campaign_ids
    for model, timestamp in (
        (SimulationResponse, SimulationResponse.occurred_at),
        (TrainingAssignment, TrainingAssignment.created_at),
    ):
        activity = db.query(model.campaign_id).join(Campaign, Campaign.id == model.campaign_id).filter(
            Campaign.organization_id == organization_id, timestamp >= period.start_utc, timestamp < period.end_utc,
        )
        campaign_ids.update(campaign_id for (campaign_id,) in activity.distinct())
    campaigns = [
        gather_campaign_evidence(db, organization_id, campaign_id, period=period)
        for campaign_id in campaign_ids
    ]
    preview_count = sum(item["metrics"]["sandboxed"] for item in campaigns)
    campaigns = [item for item in campaigns if item["rows"] or item["attempts"] or item["events"]]
    campaigns.sort(key=lambda item: (item["campaign"].channel.value, item["campaign"].name, str(item["campaign"].id)))
    keys = (
        "targets", "attempts", "accepted", "delivered", "failed", "bounced", "unknown", "sandboxed",
        "engaged_targets", "compromised_targets", "recovered_targets", "resilient_targets",
        "interacted_targets", "no_interaction_targets", "risky_actions", "protective_actions", "training_assigned",
    )
    totals = {key: sum(item["metrics"][key] for item in campaigns) for key in keys}
    totals["sandboxed"] = preview_count
    targets = totals["targets"]
    totals["failure_rate"] = round(
        (totals["compromised_targets"] + totals["recovered_targets"]) / targets * 100, 1
    ) if targets else 0.0
    totals["resilience_rate"] = round(totals["resilient_targets"] / targets * 100, 1) if targets else 0.0
    by_channel: dict[str, dict[str, int]] = defaultdict(lambda: {key: 0 for key in keys})
    for item in campaigns:
        channel = item["campaign"].channel.value
        for key in keys:
            by_channel[channel][key] += item["metrics"][key]
    return {
        "organization": organization,
        "period": period,
        "campaigns": campaigns,
        "totals": totals,
        "by_channel": dict(sorted(by_channel.items())),
        "risk": risk_snapshots(db, organization_id, period),
    }


def build_monthly_html(
    db: Session,
    organization_id,
    period: ReportPeriod,
    *,
    include_identities: bool = False,
) -> str:
    data = gather_monthly_evidence(db, organization_id, period)
    totals = data["totals"]
    risk = data["risk"]
    end_label = "month end" if period.end_utc <= datetime.now(timezone.utc) else "latest available"
    rates = (
        f"Failure rate {totals['failure_rate']}% includes anyone who took an unsafe action, even if they later recovered. "
        f"Resilience rate {totals['resilience_rate']}% includes anyone who took protective action without an unsafe action. "
        "Each recipient counts once per campaign, including those with failed deliveries or no interaction."
        if totals["targets"] else "No recipients this month. Failure and resilience rates are unavailable."
    )

    def esc(value: Any) -> str:
        return html.escape(str(value if value is not None else "—"))

    def status_cells(metrics: dict[str, Any]) -> str:
        return "".join(f'<td class="num">{metrics[key]}</td>' for key in ("targets", "attempts", "accepted", "delivered", "failed", "bounced", "unknown", "no_interaction_targets"))

    channel_rows = "".join(
        f"<tr><th>{esc(CHANNEL_LABELS.get(channel, channel))}</th>{status_cells(metrics)}</tr>"
        for channel, metrics in data["by_channel"].items()
    ) or '<tr><td colspan="9" class="muted">No campaign activity in this month.</td></tr>'
    campaign_rows = "".join(
        f"<tr><th>{esc(item['campaign'].name)}</th><td>{esc(CHANNEL_LABELS.get(item['campaign'].channel.value, item['campaign'].channel.value))}</td>{status_cells(item['metrics'])}</tr>"
        for item in data["campaigns"]
    ) or '<tr><td colspan="10" class="muted">No campaign activity in this month.</td></tr>'

    recipient_rows = []
    for item in data["campaigns"]:
        campaign = item["campaign"]
        for row in item["rows"]:
            employee = row["employee"]
            name, email = _report_identity(organization_id, employee, include_identities)
            start_score, end_score = risk["by_employee"].get(employee.id, (None, None))
            change = end_score - start_score if start_score is not None and end_score is not None else None
            delivery_status = row["delivery_status"].replace("_", " ").title()
            if row["delivery_status"] == "not attempted":
                delivery_status = "No attempt this month"
            recipient_rows.append(
                f"<tr><td>{esc(campaign.name)}</td><td>{esc(name)}"
                + (f'<br><span class="muted">{esc(email)}</span>' if email else "")
                + f"</td><td>{esc(delivery_status)}</td>"
                + f"<td>{esc(row['outcome'])}</td><td class=\"num\">{esc(start_score)}</td>"
                + f"<td class=\"num\">{esc(end_score)}</td><td class=\"num\">{esc(f'{change:+d}' if change is not None else None)}</td></tr>"
            )
    outcome_rows = "".join(recipient_rows) or '<tr><td colspan="7" class="muted">No recipient opportunities in this month.</td></tr>'
    local_start = period.start_utc.astimezone(ZoneInfo(period.timezone)).strftime("%Y-%m-%d")
    local_end = period.end_utc.astimezone(ZoneInfo(period.timezone)).strftime("%Y-%m-%d")
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>BreachSim monthly report — {esc(period.month)}</title>
<style>
  * {{ box-sizing:border-box }} body {{ margin:0; background:#eef2f8; color:#102039; font:14px/1.5 -apple-system,Segoe UI,Roboto,sans-serif }}
  main {{ max-width:1150px; margin:28px auto; background:white; border:1px solid #dce5f0; border-radius:12px; overflow:hidden }}
  header {{ background:#102c50; color:white; padding:28px 32px }} header h1 {{ margin:0 0 4px; font-size:26px }} header p {{ margin:0; opacity:.82 }}
  section {{ padding:22px 32px; border-top:1px solid #dce5f0 }} h2 {{ margin:0 0 12px; font-size:17px }}
  .kpis {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(140px,1fr)); gap:10px }} .kpi {{ background:#f4f8fc; padding:13px; border-radius:8px }}
  .kpi span {{ display:block; color:#5a6b82; font-size:11px; text-transform:uppercase; letter-spacing:.08em }} .kpi strong {{ font-size:23px }}
  table {{ border-collapse:collapse; width:100%; font-size:12px }} th,td {{ text-align:left; padding:8px; border-bottom:1px solid #e5ebf2; vertical-align:top }}
  thead th {{ background:#f4f8fc }} .num {{ text-align:right; font-variant-numeric:tabular-nums; white-space:nowrap }} .muted {{ color:#5a6b82 }}
  .scroll {{ overflow-x:auto }} footer {{ padding:18px 32px; color:#5a6b82; background:#f4f8fc; font-size:12px }}
  @media print {{ body {{ background:white }} main {{ margin:0; border:0 }} section {{ break-inside:avoid }} }}
</style></head><body><main>
<header><h1>Monthly human risk report · {esc(period.month)}</h1><p>{esc(data['organization'].name)} · {esc(period.timezone)} · {local_start} through {local_end} (end exclusive)</p></header>
<section><h2>Delivery and response</h2><div class="kpis">
  <div class="kpi"><span>Recipient opportunities</span><strong>{totals['targets']}</strong></div>
  <div class="kpi"><span>Attempts created</span><strong>{totals['attempts']}</strong></div>
  <div class="kpi"><span>Provider accepted</span><strong>{totals['accepted']}</strong></div>
  <div class="kpi"><span>Recorded deliveries</span><strong>{totals['delivered']}</strong></div>
  <div class="kpi"><span>Failed</span><strong>{totals['failed']}</strong></div>
  <div class="kpi"><span>Bounced</span><strong>{totals['bounced']}</strong></div>
  <div class="kpi"><span>Unknown</span><strong>{totals['unknown']}</strong></div>
  <div class="kpi"><span>No interaction</span><strong>{totals['no_interaction_targets']}</strong></div>
</div><p class="muted">Attempts are grouped by creation date and show their status at export time. Provider acceptance and recorded delivery do not guarantee inbox receipt. Preview attempts excluded this month · {totals['sandboxed']}</p></section>
<section><h2>Recipient outcomes</h2><p>Compromised: {totals['compromised_targets']} · Recovered: {totals['recovered_targets']} · Resilient: {totals['resilient_targets']} · Other interaction: {totals['interacted_targets']} · No interaction: {totals['no_interaction_targets']}.</p>
<p class="muted">{esc(rates)}</p></section>
<section><h2>Risk movement</h2><p>Comparable employees: {risk['comparable']} · Improved: {risk['improved']} · Worsened: {risk['worsened']} · Unchanged: {risk['unchanged']}.</p>
<p>Average risk at month start {esc(risk['average_start'])} · Average risk ({end_label}) {esc(risk['average_end'])}</p>
<p class="muted">Both averages include only employees with a score at both dates. We use the last score recorded before each date. A dash indicates missing data. Lower scores indicate improvement.</p>
<p class="muted">Employees with a starting score · {risk['scored_at_start']} &nbsp; Employees with a closing score · {risk['scored_at_end']}</p></section>
<section><h2>By channel</h2><div class="scroll"><table><thead><tr><th>Channel</th><th class="num">Targets</th><th class="num">Attempts</th><th class="num">Accepted</th><th class="num">Recorded delivered</th><th class="num">Failed</th><th class="num">Bounced</th><th class="num">Unknown</th><th class="num">No interaction</th></tr></thead><tbody>{channel_rows}</tbody></table></div></section>
<section><h2>By campaign</h2><div class="scroll"><table><thead><tr><th>Campaign</th><th>Channel</th><th class="num">Targets</th><th class="num">Attempts</th><th class="num">Accepted</th><th class="num">Recorded delivered</th><th class="num">Failed</th><th class="num">Bounced</th><th class="num">Unknown</th><th class="num">No interaction</th></tr></thead><tbody>{campaign_rows}</tbody></table></div></section>
<section><h2>All recipient outcomes</h2><div class="scroll"><table><thead><tr><th>Campaign</th><th>Recipient</th><th>Delivery status</th><th>Outcome</th><th class="num">Start risk</th><th class="num">Risk ({end_label})</th><th class="num">Change</th></tr></thead><tbody>{outcome_rows}</tbody></table></div></section>
<footer>BreachSim monthly evidence · UTC window [{esc(period.start_utc.isoformat())}, {esc(period.end_utc.isoformat())})</footer>
</main></body></html>"""


def build_campaign_html(
    db: Session,
    organization_id,
    campaign_id,
    *,
    period: ReportPeriod | None = None,
    include_identities: bool = False,
) -> str:
    data = gather_campaign_evidence(db, organization_id, campaign_id, period=period)
    campaign = data["campaign"]
    scenario = data["scenario"]
    persona = data["persona"]
    metrics = data["metrics"]
    users = data["users"]
    end_risk = risk_snapshots(db, organization_id, period)["by_employee"] if period else {}
    risk_label = "Current risk"
    if period:
        risk_label = "Risk at month end" if period.end_utc <= datetime.now(timezone.utc) else "Latest available risk"

    def rate(key: str) -> str:
        return "—" if period and not metrics["targets"] else f"{metrics[key]}%"

    def shown_risk(employee: Employee) -> int | None:
        return end_risk.get(employee.id, (None, None))[1] if period else employee.risk_score

    def esc(value: Any) -> str:
        return html.escape(str(value if value is not None else "-"))

    approvals = [
        ("Created by", users.get(str(campaign.created_by_user_id), "-")),
        ("Approved by", users.get(str(campaign.approved_by_user_id), "Not recorded")),
    ]
    if campaign.second_approved_by_user_id:
        # Campaigns approved before single-admin approval may carry a second approver.
        approvals.append(("Second approval", users.get(str(campaign.second_approved_by_user_id), "-")))

    persona_block = ""
    if persona:
        persona_block = f"""
        <section>
          <h2>Impersonation authorization</h2>
          <table class="kv">
            <tr><th>Persona</th><td>{esc(persona.display_name)} ({esc(persona.reference_code)})</td></tr>
            <tr><th>Role presented</th><td>{esc(persona.role_title)}</td></tr>
            <tr><th>Represents a real person</th><td>{"Yes" if persona.is_real_person else "No — synthetic composite role"}</td></tr>
            <tr><th>Consent reference</th><td>{esc(persona.consent_reference or "Not applicable")}</td></tr>
            <tr><th>Consent window</th><td>{_fmt(persona.consent_granted_at)} to {_fmt(persona.consent_expires_at)}</td></tr>
            <tr><th>Approved by</th><td>{esc(users.get(str(persona.approved_by_user_id), "-"))}</td></tr>
          </table>
        </section>
        """

    employee_rows = "".join(
        f"""
        <tr class="outcome-{row['outcome'].lower().replace(' ', '-')}">
          <td><strong>{esc(_report_identity(organization_id, row['employee'], include_identities)[0])}</strong><br><span class="muted">{esc(_report_identity(organization_id, row['employee'], include_identities)[1])}</span></td>
          <td><span class="pill pill-{row['outcome'].lower().replace(' ', '-')}">{esc(row['outcome'])}</span></td>
          <td class="num">{row['risky']}</td>
          <td class="num">{row['protective']}</td>
          <td class="num">{row['training']}</td>
          <td class="num">{esc(shown_risk(row['employee']))}</td>
          <td>{esc(row['breaking_point'] or "-")}</td>
        </tr>
        """
        for row in data["rows"]
    ) or '<tr><td colspan="7" class="muted">No targeted recipients recorded.</td></tr>'

    decision_rows = "".join(
        f"""
        <tr>
          <td>{esc(_report_identity(organization_id, data['employees'][step.employee_id], include_identities)[0] if data['employees'].get(step.employee_id) else '-')}</td>
          <td class="num">{step.step_index + 1}</td>
          <td>{esc(step.step_key)}</td>
          <td>{esc(step.response_label)}</td>
          <td>{"Safe" if step.is_safe_action else "Unsafe"}</td>
          <td class="num">{step.risk_weight:+d}</td>
          <td class="num">{step.elapsed_ms / 1000:.1f}s</td>
        </tr>
        """
        for step in data["responses"]
    )
    decision_section = (
        f"""
        <section>
          <h2>Interaction decision trail</h2>
          <p class="muted">Each decision the target made inside the {esc(CHANNEL_LABELS.get(campaign.channel.value, campaign.channel.value))} simulation, in order.</p>
          <table>
            <thead><tr><th>Employee</th><th>Step</th><th>Prompt</th><th>Response</th><th>Outcome</th><th>Weight</th><th>Time</th></tr></thead>
            <tbody>{decision_rows}</tbody>
          </table>
        </section>
        """
        if data["responses"]
        else ""
    )

    breakdown_rows = "".join(
        f"<tr><td>{esc(event_type.replace('_', ' ').title())}</td><td class='num'>{count}</td></tr>"
        for event_type, count in metrics["event_breakdown"].most_common()
    )

    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>BreachSim campaign report — {esc(campaign.name)}</title>
<style>
  :root {{ --navy:#0a1730; --brand:#2b8bff; --line:#dde5ef; --muted:#5c6c85; --breach:#e5484d; --signal:#12a594; }}
  * {{ box-sizing:border-box; }}
  body {{ margin:0; padding:40px 24px; background:#eef2f8; color:#0c1528;
         font:15px/1.6 -apple-system,Segoe UI,Roboto,sans-serif; }}
  .sheet {{ max-width:1000px; margin:0 auto; background:#fff; border:1px solid var(--line);
            border-radius:14px; overflow:hidden; box-shadow:0 18px 44px rgba(10,23,48,.09); }}
  header {{ background:linear-gradient(135deg,var(--navy),#12305e 60%,var(--brand)); color:#fff; padding:32px; }}
  header .eyebrow {{ font-size:11px; letter-spacing:.18em; text-transform:uppercase; opacity:.7; }}
  header h1 {{ margin:8px 0 4px; font-size:27px; letter-spacing:-.02em; }}
  header p {{ margin:0; opacity:.78; font-size:14px; }}
  section {{ padding:26px 32px; border-top:1px solid var(--line); }}
  h2 {{ margin:0 0 14px; font-size:16px; letter-spacing:.01em; }}
  .kpis {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(140px,1fr)); gap:12px; }}
  .kpi {{ background:#f5f8fc; border:1px solid var(--line); border-radius:10px; padding:14px; }}
  .kpi .label {{ font-size:10.5px; letter-spacing:.11em; text-transform:uppercase; color:var(--muted); font-weight:700; }}
  .kpi .value {{ font-size:24px; font-weight:700; margin-top:4px; letter-spacing:-.02em; }}
  table {{ width:100%; border-collapse:collapse; font-size:13.5px; }}
  th,td {{ text-align:left; padding:9px 10px; border-bottom:1px solid var(--line); vertical-align:top; }}
  thead th {{ background:#f5f8fc; font-size:10.5px; letter-spacing:.1em; text-transform:uppercase; color:var(--muted); }}
  table.kv th {{ width:220px; color:var(--muted); font-weight:600; background:transparent; text-transform:none;
                 font-size:13.5px; letter-spacing:0; }}
  .num {{ text-align:right; font-variant-numeric:tabular-nums; white-space:nowrap; }}
  .muted {{ color:var(--muted); }}
  .pill {{ display:inline-block; padding:2px 9px; border-radius:999px; font-size:11.5px; font-weight:700; }}
  .pill-compromised {{ background:rgba(229,72,77,.12); color:var(--breach); }}
  .pill-recovered {{ background:rgba(43,139,255,.12); color:#1e6fe0; }}
  .pill-resilient {{ background:rgba(18,165,148,.13); color:var(--signal); }}
  .pill-interacted {{ background:#f2e9ff; color:#684297; }}
  .pill-no-interaction {{ background:#eef2f8; color:var(--muted); }}
  .note {{ background:#f5f8fc; border-left:3px solid var(--brand); padding:12px 14px; border-radius:0 8px 8px 0;
           font-size:13px; color:var(--muted); }}
  footer {{ padding:20px 32px; background:#f5f8fc; color:var(--muted); font-size:12px; }}
  @media print {{ body {{ background:#fff; padding:0; }} .sheet {{ box-shadow:none; border:0; }} }}
</style>
</head>
<body>
<div class="sheet">
  <header>
    <div class="eyebrow">BreachSim · Campaign evidence report</div>
    <h1>{esc(campaign.name)}</h1>
    <p>{esc(CHANNEL_LABELS.get(campaign.channel.value, campaign.channel.value))} · {esc(data['organization'].name if data['organization'] else '')} · {f'{esc(period.month)} ({esc(period.timezone)}) · ' if period else ''}generated {_fmt(datetime.now(timezone.utc))}</p>
  </header>

  <section>
    <h2>Outcome at a glance</h2>
    <p class="muted" style="margin-top:-6px">Rates use all targeted recipients, including those with no interaction. Accepted by a provider does not prove delivery.</p>
    <div class="kpis">
      <div class="kpi"><div class="label">Targets</div><div class="value">{metrics['targets']}</div></div>
      <div class="kpi"><div class="label">Provider accepted</div><div class="value">{metrics['accepted']}</div></div>
      <div class="kpi"><div class="label">Recorded deliveries</div><div class="value">{metrics['delivered']}</div></div>
      <div class="kpi"><div class="label">Unsafe action</div><div class="value">{metrics['compromised_targets'] + metrics['recovered_targets']}</div></div>
      <div class="kpi"><div class="label">No interaction</div><div class="value">{metrics['no_interaction_targets']}</div></div>
      <div class="kpi"><div class="label">Failure rate</div><div class="value">{rate('failure_rate')}</div></div>
      <div class="kpi"><div class="label">Resilience rate</div><div class="value">{rate('resilience_rate')}</div></div>
      <div class="kpi"><div class="label">Training assigned</div><div class="value">{metrics['training_assigned']}</div></div>
    </div>
  </section>

  <section>
    <h2>Authorization chain</h2>
    <table class="kv">
      {''.join(f'<tr><th>{esc(label)}</th><td>{esc(value)}</td></tr>' for label, value in approvals)}
      <tr><th>Learning objective</th><td>{esc(campaign.learning_objective)}</td></tr>
      <tr><th>Scenario</th><td>{esc(scenario.title if scenario else "-")}</td></tr>
      <tr><th>Theme / difficulty</th><td>{esc(scenario.theme if scenario else "-")} · {esc(scenario.difficulty_level.value if scenario else "-")}</td></tr>
    </table>
  </section>

  {persona_block}

  <section>
    <h2>Per-employee outcome</h2>
    <table>
      <thead><tr><th>Employee</th><th>Outcome</th><th class="num">Risky</th><th class="num">Protective</th><th class="num">Training</th><th class="num">{risk_label}</th><th>Broke at</th></tr></thead>
      <tbody>{employee_rows}</tbody>
    </table>
  </section>

  {decision_section}

  <section>
    <h2>Event breakdown</h2>
    <table>
      <thead><tr><th>Event</th><th class="num">Count</th></tr></thead>
      <tbody>{breakdown_rows or '<tr><td colspan="2" class="muted">No events recorded.</td></tr>'}</tbody>
    </table>
  </section>

  <section>
    <div class="note">
      This simulation was run under the organization's approved guardrails. No real credentials were
      captured, no real calls were placed, and no synthetic media was generated, stored or published.
      Analytics are keyed to pseudonymous event identifiers.
    </div>
  </section>

  <footer>Generated by BreachSim · Human Risk Intelligence · report id {esc(campaign.id)}</footer>
</div>
</body>
</html>"""


def export_campaign_html(
    db: Session,
    organization_id,
    user_id,
    campaign_id,
    *,
    period: ReportPeriod | None = None,
    content: str | None = None,
) -> ReportExport:
    content = content if content is not None else build_campaign_html(
        db, organization_id, campaign_id,
        period=period,
        include_identities=_can_view_named_identities(db, organization_id, user_id),
    )
    path = persist_evidence(
        content.encode("utf-8"),
        organization_id=organization_id,
        report_type=f"campaign-{campaign_id}" + (f"-{period.month}" if period else ""),
        extension="html",
        content_type="text/html; charset=utf-8",
    )
    return _record(
        db,
        organization_id=organization_id,
        user_id=user_id,
        report_type="campaign",
        fmt="html",
        path=path,
        filters={"campaign_id": str(campaign_id), **(period.filters() if period else {"scope": "all_time"})},
    )


def export_monthly_html(
    db: Session,
    organization_id,
    user_id,
    period: ReportPeriod,
    *,
    content: str | None = None,
) -> ReportExport:
    content = content if content is not None else build_monthly_html(
        db, organization_id, period,
        include_identities=_can_view_named_identities(db, organization_id, user_id),
    )
    path = persist_evidence(
        content.encode("utf-8"),
        organization_id=organization_id,
        report_type=f"monthly-{period.month}",
        extension="html",
        content_type="text/html; charset=utf-8",
    )
    return _record(
        db,
        organization_id=organization_id,
        user_id=user_id,
        report_type="monthly",
        fmt="html",
        path=path,
        filters=period.filters(),
    )


def build_campaign_csv(db: Session, organization_id, campaign_id, *, include_identities: bool = False) -> str:
    """Flat per-employee outcome table, for import into a spreadsheet."""
    data = gather_campaign_evidence(db, organization_id, campaign_id)
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(
        [
            "employee_name",
            "employee_email",
            "department",
            "channel",
            "outcome",
            "risky_actions",
            "protective_actions",
            "training_assigned",
            "breaking_point_step",
            "current_risk_score",
        ]
    )
    channel = data["campaign"].channel.value
    for row in data["rows"]:
        employee = row["employee"]
        identity_name, identity_email = _report_identity(organization_id, employee, include_identities)
        writer.writerow(
            [
                identity_name,
                identity_email,
                employee.department.name if employee.department else "",
                channel,
                row["outcome"],
                row["risky"],
                row["protective"],
                row["training"],
                row["breaking_point"] or "",
                employee.risk_score,
            ]
        )
    return buffer.getvalue()


def export_campaign_csv(db: Session, organization_id, user_id, campaign_id, *, content: str | None = None) -> ReportExport:
    content = content if content is not None else build_campaign_csv(
        db, organization_id, campaign_id,
        include_identities=_can_view_named_identities(db, organization_id, user_id),
    )
    path = persist_evidence(
        content.encode("utf-8"),
        organization_id=organization_id,
        report_type=f"campaign-{campaign_id}",
        extension="csv",
        content_type="text/csv; charset=utf-8",
    )
    return _record(
        db,
        organization_id=organization_id,
        user_id=user_id,
        report_type="campaign",
        fmt="csv",
        path=path,
        filters={"campaign_id": str(campaign_id), "scope": "all_time"},
    )
