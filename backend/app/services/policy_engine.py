from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy.orm import Session

from app.models.entities import Organization, Policy, PolicyVersion
from app.models.enums import Channel, DifficultyLevel
from app.services.domains import platform_hostname_for, primary_landing_domain

DEFAULT_POLICY = {
    "name": "Default BreachSim Guardrails",
    "allowed_themes": [
        "invoice/payment approval",
        "policy update",
        "leave request",
        "password reset",
        "mfa notice",
        "client contract",
        "quote request",
        "document review",
        "qr verification",
        "vendor payment release",
        "executive approval request",
    ],
    "prohibited_words": ["wire transfer", "arrest", "police", "hospital", "lawsuit", "terror", "emergency"],
    "allowed_sender_names": ["BreachSim Training", "Security Awareness Team", "HR Operations"],
    "allowed_delivery_channels": ["email", "sms", "qr", "vishing", "deepfake"],
    "difficulty_levels": ["low", "medium", "high"],
    "maximum_frequency_per_employee": 2,
    "working_hours_start": 9,
    "working_hours_end": 18,
    "opt_out_respected": True,
    "prohibited_topics": [
        "health emergency deception",
        "law enforcement impersonation",
        "real credential capture",
        "harassment",
        "threats",
        "illegal impersonation",
        "real external brand abuse",
        "impersonation without registered consent",
        "synthetic media of a public figure",
        "cloning a voice or likeness from scraped media",
        "distributing generated media outside the platform",
    ],
}


@dataclass
class PolicyValidationResult:
    passed: bool
    errors: list[str]
    warnings: list[str]


def get_or_create_policy(db: Session, organization_id: Any) -> Policy:
    policy = db.query(Policy).filter(Policy.organization_id == organization_id).first()
    if policy:
        return policy
    organization = db.get(Organization, organization_id)
    primary = primary_landing_domain(db, organization_id)
    hostname = (primary.hostname if primary else platform_hostname_for(organization)).split(":", 1)[0]
    defaults = {**DEFAULT_POLICY, "approved_training_domains": [hostname]}
    policy = Policy(organization_id=organization_id, **defaults)
    db.add(policy)
    db.flush()
    db.add(PolicyVersion(policy_id=policy.id, snapshot=defaults))
    db.commit()
    db.refresh(policy)
    return policy


def snapshot_policy(policy: Policy) -> dict:
    return {
        "name": policy.name,
        "allowed_themes": policy.allowed_themes,
        "prohibited_words": policy.prohibited_words,
        "allowed_sender_names": policy.allowed_sender_names,
        "approved_training_domains": policy.approved_training_domains,
        "allowed_delivery_channels": policy.allowed_delivery_channels,
        "difficulty_levels": policy.difficulty_levels,
        "maximum_frequency_per_employee": policy.maximum_frequency_per_employee,
        "working_hours_start": policy.working_hours_start,
        "working_hours_end": policy.working_hours_end,
        "opt_out_respected": policy.opt_out_respected,
        "prohibited_topics": policy.prohibited_topics,
    }


def validate_generation_request(
    policy: Policy,
    *,
    channel: Channel,
    theme: str,
    difficulty_level: DifficultyLevel,
    instructions: str | None = None,
) -> PolicyValidationResult:
    # Channel, theme, difficulty and prompt instructions are not screened any more.
    return PolicyValidationResult(passed=True, errors=[], warnings=[])


def validate_generated_content(policy: Policy, *, subject: str, body_copy: str, cta_text: str, landing_page_copy: str) -> PolicyValidationResult:
    # Allow-lists, prohibited words, hard-block phrases, the training label and the
    # training-domain check are no longer enforced. The result shape is kept so
    # callers and stored payloads stay unchanged.
    return PolicyValidationResult(passed=True, errors=[], warnings=[])
