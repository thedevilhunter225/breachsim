from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy.orm import Session

from app.api.deps import get_role_names, require_roles
from app.db.session import get_db
from app.models.entities import AccessLog, AuditLog, Campaign, Organization
from app.models.enums import UserRole
from app.services.audit import verify_audit_chain
from app.services.reports import (
    audit_actor_label,
    audit_actor_names,
    build_audit_csv,
    build_campaign_csv,
    build_campaign_html,
    build_monthly_html,
    export_audit_csv,
    export_campaign_csv,
    export_campaign_html,
    export_monthly_html,
    resolve_report_period,
)

router = APIRouter()


def _attachment(content: str, *, media_type: str, filename: str) -> Response:
    return Response(
        content=content,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/audit-logs")
def list_audit_logs(db: Annotated[Session, Depends(get_db)], user=Depends(require_roles(UserRole.ADMIN, UserRole.AUDITOR))):
    rows = db.query(AuditLog).filter(AuditLog.organization_id == user.organization_id).order_by(AuditLog.occurred_at.desc()).all()
    actor_names = audit_actor_names(db, user.organization_id)
    return [
        {
            "id": str(row.id),
            "actor": audit_actor_label(row, actor_names),
            "action": row.action,
            "resource_type": row.resource_type,
            "resource_id": row.resource_id,
            "details": row.details,
            "occurred_at": row.occurred_at,
        }
        for row in rows
    ]


@router.get("/access-logs")
def list_access_logs(db: Annotated[Session, Depends(get_db)], user=Depends(require_roles(UserRole.ADMIN, UserRole.AUDITOR))):
    rows = db.query(AccessLog).filter(AccessLog.organization_id == user.organization_id).order_by(AccessLog.occurred_at.desc()).all()
    return [
        {
            "id": str(row.id),
            "resource_type": row.resource_type,
            "resource_id": row.resource_id,
            "action": row.action,
            "occurred_at": row.occurred_at,
        }
        for row in rows
    ]


@router.get("/audit-logs/verify")
def verify_audit_log_chain(
    db: Annotated[Session, Depends(get_db)],
    user=Depends(require_roles(UserRole.ADMIN, UserRole.AUDITOR)),
):
    return verify_audit_chain(db, user.organization_id)


@router.get("/reports/audit")
def get_audit_report(db: Annotated[Session, Depends(get_db)], user=Depends(require_roles(UserRole.ADMIN, UserRole.AUDITOR))):
    report = export_audit_csv(db, user.organization_id, user.id)
    return {"report_id": str(report.id), "path": report.path}


@router.get("/reports/campaign/{campaign_id}")
def get_campaign_report(
    campaign_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    month: str | None = None,
    user=Depends(require_roles(UserRole.ADMIN, UserRole.AUDITOR)),
):
    period = resolve_report_period(db, user.organization_id, month)
    report = export_campaign_html(db, user.organization_id, user.id, campaign_id, period=period)
    return {"report_id": str(report.id), "path": report.path}


@router.post("/reports/export")
def export_report(payload: dict, db: Annotated[Session, Depends(get_db)], user=Depends(require_roles(UserRole.ADMIN, UserRole.AUDITOR))):
    report_type = payload.get("report_type")
    if report_type == "audit":
        report = export_audit_csv(db, user.organization_id, user.id)
        return {"report_id": str(report.id), "path": report.path}
    if report_type == "campaign":
        campaign_id = payload.get("campaign_id")
        if not campaign_id:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="campaign_id is required")
        export_format = str(payload.get("format") or "html").lower()
        month = payload.get("month")
        if month is not None and not isinstance(month, str):
            raise HTTPException(status_code=422, detail="month must be YYYY-MM")
        if export_format == "csv" and month is not None:
            raise HTTPException(status_code=422, detail="month is supported for HTML reports only")
        exporter = export_campaign_csv if export_format == "csv" else export_campaign_html
        period = resolve_report_period(db, user.organization_id, month) if export_format != "csv" else None
        report = exporter(db, user.organization_id, user.id, campaign_id, **({"period": period} if period else {}))
        return {"report_id": str(report.id), "path": report.path, "format": report.format}
    if report_type == "monthly":
        month = payload.get("month")
        if month is not None and not isinstance(month, str):
            raise HTTPException(status_code=422, detail="month must be YYYY-MM")
        period = resolve_report_period(db, user.organization_id, month)
        report = export_monthly_html(db, user.organization_id, user.id, period)
        return {"report_id": str(report.id), "path": report.path, "format": report.format}
    raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Unsupported report type")


@router.get("/reports/campaigns")
def list_reportable_campaigns(
    db: Annotated[Session, Depends(get_db)],
    user=Depends(require_roles(UserRole.ADMIN, UserRole.AUDITOR, UserRole.CAMPAIGN_MANAGER)),
):
    """Campaigns that have run, so the console can offer an evidence pack for each."""
    campaigns = (
        db.query(Campaign)
        .filter(Campaign.organization_id == user.organization_id)
        .order_by(Campaign.created_at.desc())
        .all()
    )
    return [
        {
            "id": str(campaign.id),
            "name": campaign.name,
            "channel": campaign.channel.value,
            "status": campaign.status.value,
            "target_count": len(campaign.targets),
            "created_at": campaign.created_at,
        }
        for campaign in campaigns
    ]


@router.get("/reports/audit/download")
def download_audit_csv(
    db: Annotated[Session, Depends(get_db)],
    user=Depends(require_roles(UserRole.ADMIN, UserRole.AUDITOR)),
):
    content = build_audit_csv(db, user.organization_id)
    export_audit_csv(db, user.organization_id, user.id, content=content)
    return _attachment(
        content,
        media_type="text/csv; charset=utf-8",
        filename="breachsim-audit-log.csv",
    )


@router.get("/reports/monthly/period")
def get_monthly_period(
    db: Annotated[Session, Depends(get_db)],
    user=Depends(require_roles(UserRole.ADMIN, UserRole.AUDITOR, UserRole.CAMPAIGN_MANAGER)),
):
    """Return the workspace-local current month used by report downloads."""
    period = resolve_report_period(db, user.organization_id)
    return {"month": period.month, "timezone": period.timezone}


@router.get("/reports/monthly/download")
def download_monthly_report(
    db: Annotated[Session, Depends(get_db)],
    month: str | None = None,
    user=Depends(require_roles(UserRole.ADMIN, UserRole.AUDITOR, UserRole.CAMPAIGN_MANAGER)),
):
    period = resolve_report_period(db, user.organization_id, month)
    organization = db.query(Organization).filter(Organization.id == user.organization_id).one()
    include_identities = (
        organization.reporting_identity_mode.value == "named"
        and UserRole.RISK_IDENTITY_VIEWER.value in get_role_names(user)
    )
    content = build_monthly_html(db, user.organization_id, period, include_identities=include_identities)
    export_monthly_html(db, user.organization_id, user.id, period, content=content)
    return _attachment(
        content,
        media_type="text/html; charset=utf-8",
        filename=f"breachsim-monthly-{period.month}.html",
    )


@router.get("/reports/campaign/{campaign_id}/download")
def download_campaign_report(
    campaign_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    format: str = "html",
    month: str | None = None,
    user=Depends(require_roles(UserRole.ADMIN, UserRole.AUDITOR, UserRole.CAMPAIGN_MANAGER)),
):
    """HTML covers the selected workspace-local month; CSV remains whole-campaign."""
    organization = db.query(Organization).filter(Organization.id == user.organization_id).one()
    include_identities = (
        organization.reporting_identity_mode.value == "named"
        and UserRole.RISK_IDENTITY_VIEWER.value in get_role_names(user)
    )
    if format.lower() == "csv":
        if month is not None:
            raise HTTPException(status_code=422, detail="month is supported for HTML reports only")
        content = build_campaign_csv(
            db, user.organization_id, campaign_id,
            include_identities=include_identities,
        )
        export_campaign_csv(db, user.organization_id, user.id, campaign_id, content=content)
        return _attachment(
            content,
            media_type="text/csv; charset=utf-8",
            filename=f"breachsim-campaign-{campaign_id}.csv",
        )
    period = resolve_report_period(db, user.organization_id, month)
    content = build_campaign_html(
        db, user.organization_id, campaign_id,
        period=period,
        include_identities=include_identities,
    )
    export_campaign_html(db, user.organization_id, user.id, campaign_id, period=period, content=content)
    return _attachment(
        content,
        media_type="text/html; charset=utf-8",
        filename=f"breachsim-campaign-{campaign_id}-{period.month}.html",
    )
