"""Approval check shared by durable runs and legacy outbound adapters."""

from fastapi import HTTPException, status

from app.models.entities import Campaign, ScenarioVersion


def require_campaign_approval(campaign: Campaign) -> None:
    """Refuse delivery unless an administrator has approved the campaign.

    One administrator's approval is enough, so a company with a single administrator
    can launch on its own. The approval is cleared whenever the campaign switches to
    live delivery or a linked scenario is edited, so it always covers what is sent.
    """
    if campaign.approved_by_user_id is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Delivery requires an administrator to approve the campaign",
        )


def require_campaign_delivery_scope(version: ScenarioVersion) -> None:
    if (version.rationale_metadata or {}).get("delivery_scope") == "inbox_test":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This draft was reviewed for the configured test inbox. Send it from the inbox test preview.",
        )
