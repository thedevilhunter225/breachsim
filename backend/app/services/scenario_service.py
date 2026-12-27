from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone
from functools import partial

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.entities import Campaign, CampaignScenario, Employee, Organization, Scenario, ScenarioVersion
from app.models.enums import CampaignStatus, Channel, ScenarioStatus
from app.schemas.scenarios import ScenarioEditRequest, ScenarioGenerateRequest
from app.services.audit import audit_log
from app.services.llm import (
    LLMProvider,
    LLMProviderError,
    RuleBasedLLMProvider,
    ScenarioPrompt,
    get_default_llm_provider,
)
from app.services.media_generation import generate_media_for_version
from app.services.personas import resolve_persona_for_scenario, to_context
from app.services.policy_engine import get_or_create_policy, validate_generated_content, validate_generation_request
from app.services.profiling import ensure_context_profile
from app.services.prompt_privacy import mask_employee_fields
from app.services.training_ai import (
    TRAINING_AI_THEMES,
    TrainingAIBriefError,
    TrainingAIConfigurationError,
    TrainingAITimeoutError,
    generate_training_ai_scenario,
)


def _requires_training_ai(channel: Channel, theme: str) -> bool:
    """Inbox drafts are written by the model whenever one is configured.

    The lab switch only forces the path so a missing key surfaces as an error
    instead of quietly falling back to the template writer.
    """
    if channel not in {Channel.EMAIL, Channel.QR, Channel.SMS} or theme not in TRAINING_AI_THEMES:
        return False
    if settings.lab_campaign_test_ai_required:
        return True
    key = settings.ou_api_key
    return key is not None and bool(key.get_secret_value().strip())


def generate_scenario(db: Session, *, request: ScenarioGenerateRequest, actor, llm_provider: LLMProvider | None = None) -> Scenario:
    employee = db.query(Employee).filter(Employee.id == request.employee_id, Employee.organization_id == actor.organization_id).first()
    if not employee:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Employee not found")

    organization = db.query(Organization).filter(Organization.id == actor.organization_id).first()
    policy = get_or_create_policy(db, actor.organization_id)
    validation = validate_generation_request(
        policy,
        channel=request.channel,
        theme=request.theme,
        difficulty_level=request.difficulty_level,
        instructions=request.prompt_instructions,
    )
    if not validation.passed:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"errors": validation.errors})

    # Voice and synthetic-media scenarios cannot be generated without an approved,
    # in-consent persona. This raises before any content is produced.
    persona = resolve_persona_for_scenario(
        db,
        organization=organization,
        channel=request.channel,
        persona_id=request.persona_id,
    )

    profile = ensure_context_profile(db, employee)
    prompt = ScenarioPrompt(
        employee_name=employee.full_name,
        role_title=employee.role_title,
        department_name=employee.department.name if employee.department else "General",
        company_name=organization.name if organization else "Organization",
        channel=request.channel,
        theme=request.theme,
        difficulty_level=request.difficulty_level,
        context_profile=profile.employee_context_profile,
        prompt_instructions=request.prompt_instructions,
        previous_failure_reasons=request.previous_failure_reasons,
        prior_training_history=request.prior_training_history,
        persona=to_context(persona, disclosure_text=organization.impersonation_disclosure_text if organization else None),
        disclosure_text=organization.impersonation_disclosure_text if organization else None,
    )
    mask_directory = partial(mask_employee_fields, db, employee)
    if _requires_training_ai(request.channel, request.theme):
        if request.theme not in TRAINING_AI_THEMES:
            raise HTTPException(status_code=400, detail="Choose a supported theme for the AI training draft")
        try:
            result = generate_training_ai_scenario(
                theme=request.theme,
                channel=request.channel,
                difficulty=request.difficulty_level,
                department=prompt.department_name,
                instructions=request.prompt_instructions,
                employee_name=employee.full_name,
                employee_identifiers=(employee.email, employee.phone, employee.employee_id, employee.external_id),
                mask_directory=mask_directory,
            )
        except TrainingAIBriefError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except TrainingAIConfigurationError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except TrainingAITimeoutError as exc:
            raise HTTPException(status_code=504, detail=str(exc)) from exc
        except LLMProviderError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
    else:
        provider = llm_provider or get_default_llm_provider()
        provider_prompt = prompt
        if not isinstance(provider, RuleBasedLLMProvider):
            instructions, theme = mask_directory(prompt.prompt_instructions or "", prompt.theme)
            provider_prompt = replace(prompt, prompt_instructions=instructions or None, theme=theme)
        try:
            result = provider.generate(provider_prompt)
        except LLMProviderError as exc:
            result = RuleBasedLLMProvider().generate(prompt)
            result["rationale_metadata"].update(
                {
                    "provider_status": "fallback",
                    "fallback_from": type(provider).__name__,
                    "fallback_reason": str(exc),
                }
            )

    post_validation = validate_generated_content(
        policy,
        subject=result["subject"],
        body_copy=result["body_copy"],
        cta_text=result["cta_text"],
        landing_page_copy=result["landing_page_copy"],
    )
    if not post_validation.passed:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"errors": post_validation.errors})

    scenario = Scenario(
        organization_id=actor.organization_id,
        created_by_user_id=actor.id,
        profile_id=profile.id,
        persona_id=persona.id if persona else None,
        title=result["title"],
        channel=request.channel,
        theme=request.theme,
        difficulty_level=request.difficulty_level,
        status=ScenarioStatus.GENERATED,
        detected_persuasion_triggers=result["detected_persuasion_triggers"],
        policy_validation={"errors": post_validation.errors, "warnings": post_validation.warnings, "passed": True},
    )
    db.add(scenario)
    db.flush()

    version = ScenarioVersion(
        scenario_id=scenario.id,
        version_number=1,
        created_by_user_id=actor.id,
        subject=result["subject"],
        body_copy=result["body_copy"],
        cta_text=result["cta_text"],
        landing_page_copy=result["landing_page_copy"],
        rationale_metadata=result["rationale_metadata"],
        detected_persuasion_triggers=result["detected_persuasion_triggers"],
        difficulty_score=result["difficulty_score"],
        validation_result={"errors": post_validation.errors, "warnings": post_validation.warnings, "passed": True},
        channel_payload=result.get("channel_payload") or {},
    )
    db.add(version)
    db.flush()
    scenario.current_version_id = version.id

    if persona:
        persona.usage_count = (persona.usage_count or 0) + 1

    # Render real cloned voice/video for the interactive channels. Best-effort: a missing
    # or failing provider leaves the scenario fully usable on the browser-TTS fallback.
    media_summary = generate_media_for_version(
        db, version=version, persona=persona, channel=request.channel, actor=actor
    )
    if media_summary.get("voice") != "skipped":
        rationale = dict(version.rationale_metadata or {})
        rationale["media_generation"] = media_summary
        version.rationale_metadata = rationale
        db.flush()

    audit_log(
        db,
        organization_id=actor.organization_id,
        user_id=actor.id,
        action="scenario.generate",
        resource_type="scenario",
        resource_id=str(scenario.id),
        details={
            "theme": request.theme,
            "channel": request.channel.value,
            "prompt_instructions": request.prompt_instructions,
            "provider": result["rationale_metadata"].get("provider", "rule-based"),
            "model": result["rationale_metadata"].get("model", "fallback"),
            "persona_id": str(persona.id) if persona else None,
            "persona_reference": persona.reference_code if persona else None,
        },
    )
    db.commit()
    db.refresh(scenario)
    return scenario


def create_scenario_version(db: Session, *, scenario: Scenario, edit: ScenarioEditRequest, actor) -> Scenario:
    policy = get_or_create_policy(db, actor.organization_id)
    post_validation = validate_generated_content(
        policy,
        subject=edit.subject,
        body_copy=edit.body_copy,
        cta_text=edit.cta_text,
        landing_page_copy=edit.landing_page_copy,
    )
    if not post_validation.passed:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"errors": post_validation.errors})

    latest = max(scenario.versions, key=lambda version: version.version_number)
    next_number = latest.version_number + 1
    version = ScenarioVersion(
        scenario_id=scenario.id,
        version_number=next_number,
        created_by_user_id=actor.id,
        subject=edit.subject,
        body_copy=edit.body_copy,
        cta_text=edit.cta_text,
        landing_page_copy=edit.landing_page_copy,
        rationale_metadata=latest.rationale_metadata,
        detected_persuasion_triggers=latest.detected_persuasion_triggers,
        difficulty_score=latest.difficulty_score,
        validation_result={"errors": post_validation.errors, "warnings": post_validation.warnings, "passed": True},
        notes=edit.notes,
        # Manual copy edits never rewrite the branching script; the structure stays governed.
        channel_payload=latest.channel_payload or {},
    )
    db.add(version)
    db.flush()
    scenario.title = edit.subject
    scenario.current_version_id = version.id
    scenario.status = ScenarioStatus.PENDING_APPROVAL
    scenario.approved_by_user_id = None
    scenario.approved_at = None
    # Campaign approval covers the reviewed version. A content edit needs fresh
    # campaign review before a subsequent live run can use the new version.
    linked_campaigns = (
        db.query(Campaign)
        .join(CampaignScenario, CampaignScenario.campaign_id == Campaign.id)
        .filter(
            CampaignScenario.scenario_id == scenario.id,
            Campaign.organization_id == actor.organization_id,
            Campaign.status.in_(
                (CampaignStatus.PENDING_APPROVAL, CampaignStatus.APPROVED, CampaignStatus.SCHEDULED)
            ),
        )
        .all()
    )
    for campaign in linked_campaigns:
        campaign.status = CampaignStatus.PENDING_APPROVAL
        campaign.approved_by_user_id = None
        campaign.second_approved_by_user_id = None
    audit_log(
        db,
        organization_id=actor.organization_id,
        user_id=actor.id,
        action="scenario.edit",
        resource_type="scenario",
        resource_id=str(scenario.id),
        details={"version": next_number},
    )
    db.commit()
    db.refresh(scenario)
    return scenario


def approve_scenario(db: Session, *, scenario: Scenario, actor) -> Scenario:
    scenario.status = ScenarioStatus.APPROVED
    scenario.approved_by_user_id = actor.id
    scenario.approved_at = datetime.now(timezone.utc)
    audit_log(
        db,
        organization_id=actor.organization_id,
        user_id=actor.id,
        action="scenario.approve",
        resource_type="scenario",
        resource_id=str(scenario.id),
    )
    db.commit()
    db.refresh(scenario)
    return scenario


def reject_scenario(db: Session, *, scenario: Scenario, actor, reason: str | None = None) -> Scenario:
    scenario.status = ScenarioStatus.REJECTED
    audit_log(
        db,
        organization_id=actor.organization_id,
        user_id=actor.id,
        action="scenario.reject",
        resource_type="scenario",
        resource_id=str(scenario.id),
        details={"reason": reason or "No reason provided"},
    )
    db.commit()
    db.refresh(scenario)
    return scenario
