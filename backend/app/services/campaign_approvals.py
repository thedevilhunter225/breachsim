"""Approval checks shared by durable runs and legacy outbound adapters."""

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.models.entities import Campaign, Scenario, ScenarioVersion


def require_independent_live_approval(db: Session, campaign: Campaign) -> None:
    """Require two admins, including one who did not write each linked scenario."""
    approvers = {campaign.approved_by_user_id, campaign.second_approved_by_user_id}
    if None in approvers or len(approvers) != 2:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Live delivery requires approval by two different administrators",
        )

    for link in campaign.scenario_links:
        scenario = db.query(Scenario).filter(
            Scenario.id == link.scenario_id,
            Scenario.organization_id == campaign.organization_id,
        ).first()
        if scenario is None:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Campaign scenario is unavailable")
        authors = {scenario.created_by_user_id}
        if scenario.current_version_id:
            version = db.query(ScenarioVersion).filter(
                ScenarioVersion.id == scenario.current_version_id,
                ScenarioVersion.scenario_id == scenario.id,
            ).first()
            if version is None:
                raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Campaign scenario version is unavailable")
            authors.add(version.created_by_user_id)
        if approvers.issubset(authors):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="A scenario author cannot be the only administrator reviewing a live delivery",
            )
