"""Shared, side-effect-free definitions for delivery and recipient metrics.

Delivery attempts measure transport submission. Events measure what a recipient did.
Neither an opened page nor a second click is another successful delivery.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field

from sqlalchemy import and_, or_

from app.models.entities import DeliveryAttempt, EventLog
from app.models.enums import (
    PROTECTIVE_EVENT_TYPES,
    RISKY_EVENT_TYPES,
    Channel,
    DeliveryStatus,
    EmailProviderKind,
    EventType,
)

OpportunityKey = tuple[str, str]
TRANSPORT_EVENTS = frozenset({EventType.PROVIDER_ACCEPTED, EventType.DELIVERED, EventType.BOUNCED})
_SESSION_ONLY_CHANNELS = (Channel.VISHING, Channel.DEEPFAKE)


def is_preview(attempt: DeliveryAttempt) -> bool:
    if getattr(attempt, "channel", None) in _SESSION_ONLY_CHANNELS:
        return False
    return getattr(attempt, "sandbox_mode", False) or attempt.status == DeliveryStatus.SANDBOXED


def preview_filter():
    """SQL equivalent of is_preview for reports and score calculations."""
    return and_(
        DeliveryAttempt.channel.not_in(_SESSION_ONLY_CHANNELS),
        or_(DeliveryAttempt.sandbox_mode.is_(True), DeliveryAttempt.status == DeliveryStatus.SANDBOXED),
    )


def employee_interactions(attempts: list[DeliveryAttempt], events: list[EventLog]) -> list[EventLog]:
    """Keep transport updates in delivery totals and previews out of employee activity."""
    preview_ids = {attempt.id for attempt in attempts if is_preview(attempt)}
    return [
        event for event in events
        if event.event_type not in TRANSPORT_EVENTS and event.delivery_attempt_id not in preview_ids
    ]


def opportunity_key(campaign_id, employee_id) -> OpportunityKey:
    """Count the same employee in separate campaigns as separate opportunities."""
    return (str(campaign_id) if campaign_id is not None else "legacy", str(employee_id))


@dataclass(frozen=True)
class DeliverySummary:
    submitted_attempts: int
    provider_accepted: int
    delivery_confirmed: int
    bounced: int
    failed: int
    unknown: int

    @property
    def submission_success_rate(self) -> float:
        return round(100 * self.provider_accepted / self.submitted_attempts, 1) if self.submitted_attempts else 0.0


def summarize_delivery_attempts(attempts: list[DeliveryAttempt]) -> DeliverySummary:
    """Use final provider states; queued/sandbox/suppressed are not submitted."""
    statuses = Counter(
        attempt.status for attempt in attempts if not is_preview(attempt)
    )
    accepted = statuses[DeliveryStatus.ACCEPTED] + statuses[DeliveryStatus.DELIVERED]
    bounced = statuses[DeliveryStatus.BOUNCED]
    failed = statuses[DeliveryStatus.FAILED]
    unknown = statuses[DeliveryStatus.UNKNOWN]
    return DeliverySummary(
        submitted_attempts=accepted + bounced + failed + unknown,
        provider_accepted=accepted,
        delivery_confirmed=statuses[DeliveryStatus.DELIVERED],
        bounced=bounced,
        failed=failed,
        unknown=unknown,
    )


@dataclass
class OpportunityMetrics:
    accepted_pairs: set[OpportunityKey] = field(default_factory=set)
    confirmed_pairs: set[OpportunityKey] = field(default_factory=set)
    reached_pairs: set[OpportunityKey] = field(default_factory=set)
    clicked_pairs: set[OpportunityKey] = field(default_factory=set)
    opened_pairs: set[OpportunityKey] = field(default_factory=set)
    reported_pairs: set[OpportunityKey] = field(default_factory=set)
    reportable_pairs: set[OpportunityKey] = field(default_factory=set)
    risky_pairs: set[OpportunityKey] = field(default_factory=set)
    protective_pairs: set[OpportunityKey] = field(default_factory=set)
    risky_actions: int = 0
    protective_actions: int = 0
    report_events: int = 0

    def rate(self, numerator: set[OpportunityKey]) -> float:
        return round(100 * len(numerator & self.reached_pairs) / len(self.reached_pairs), 1) if self.reached_pairs else 0.0

    @property
    def click_rate(self) -> float:
        return self.rate(self.clicked_pairs)

    @property
    def opened_email_rate(self) -> float:
        return self.rate(self.opened_pairs)

    @property
    def report_rate(self) -> float:
        if not self.reportable_pairs:
            return 0.0
        return round(100 * len(self.reported_pairs & self.reportable_pairs) / len(self.reportable_pairs), 1)

    @property
    def failure_rate(self) -> float:
        return self.rate(self.risky_pairs)

    @property
    def resilience_rate(self) -> float:
        # A recipient who both resisted and took an unsafe action is not resilient.
        return self.rate(self.protective_pairs - self.risky_pairs)


def summarize_opportunities(
    attempts: list[DeliveryAttempt], events: list[EventLog],
    *, assessment_only: bool = False,
) -> dict[str, OpportunityMetrics]:
    """Aggregate unique campaign-recipient outcomes separately for each channel.

    ACCEPTED means the provider took the message, not confirmed inbox delivery.
    A real interaction also proves participation when the provider has no receipt.
    """
    result: dict[str, OpportunityMetrics] = defaultdict(OpportunityMetrics)
    attempt_by_id = {attempt.id: attempt for attempt in attempts}
    eligibility: dict[tuple[str, OpportunityKey], bool] = {}

    def offers_reporting(channel: str, attempt: DeliveryAttempt | None) -> bool:
        # Match the assessment-only email/QR page, which has no report action.
        if channel not in {Channel.EMAIL.value, Channel.QR.value}:
            return channel == Channel.SMS.value
        payload = getattr(attempt, "preview_payload", None) or {}
        return not assessment_only and payload.get("provider") != EmailProviderKind.BUSINESS_SMTP.value

    for attempt in attempts:
        if is_preview(attempt):
            continue
        channel = attempt.channel.value if attempt.channel else "unknown"
        key = opportunity_key(attempt.campaign_id, attempt.employee_id)
        eligible = offers_reporting(channel, attempt)
        eligibility[channel, key] = eligible or eligibility.get((channel, key), False)
        metrics = result[channel]
        if attempt.status in {DeliveryStatus.ACCEPTED, DeliveryStatus.DELIVERED}:
            metrics.accepted_pairs.add(key)
            metrics.reached_pairs.add(key)
            if eligible:
                metrics.reportable_pairs.add(key)
        if attempt.status == DeliveryStatus.DELIVERED:
            metrics.confirmed_pairs.add(key)

    observed = {
        EventType.OPENED_EMAIL,
        EventType.VISITED_LANDING_PAGE,
        EventType.ANSWERED_CALL,
        EventType.PLAYED_SYNTHETIC_MEDIA,
    }
    for event in events:
        attempt = attempt_by_id.get(event.delivery_attempt_id)
        if attempt is not None and is_preview(attempt):
            continue
        channel = event.channel.value if event.channel else (attempt.channel.value if attempt else "unknown")
        metrics = result[channel]
        if event.event_type in RISKY_EVENT_TYPES:
            metrics.risky_actions += 1
        if event.event_type in PROTECTIVE_EVENT_TYPES and event.event_type != EventType.TRAINING_COMPLETED:
            metrics.protective_actions += 1
        if event.event_type == EventType.CLICKED_REPORT:
            metrics.report_events += 1
        if event.employee_id is None and attempt is None:
            continue
        employee_id = event.employee_id or attempt.employee_id
        campaign_id = event.campaign_id or (attempt.campaign_id if attempt else None)
        key = opportunity_key(campaign_id, employee_id)
        if event.event_type == EventType.PROVIDER_ACCEPTED:
            # A later final bounce supersedes an earlier provider acceptance.
            if attempt is None or attempt.status not in {DeliveryStatus.BOUNCED, DeliveryStatus.FAILED}:
                metrics.accepted_pairs.add(key)
                metrics.reached_pairs.add(key)
        elif event.event_type == EventType.DELIVERED:
            if attempt is None or attempt.status not in {DeliveryStatus.BOUNCED, DeliveryStatus.FAILED}:
                metrics.accepted_pairs.add(key)
                metrics.confirmed_pairs.add(key)
                metrics.reached_pairs.add(key)
        elif (
            event.event_type in observed
            or event.event_type in RISKY_EVENT_TYPES
            or (event.event_type in PROTECTIVE_EVENT_TYPES and event.event_type != EventType.TRAINING_COMPLETED)
        ):
            metrics.reached_pairs.add(key)
        if event.event_type in {EventType.CLICKED_LINK, EventType.SCANNED_QR}:
            metrics.clicked_pairs.add(key)
        if event.event_type == EventType.OPENED_EMAIL:
            metrics.opened_pairs.add(key)
        if event.event_type == EventType.CLICKED_REPORT:
            metrics.reported_pairs.add(key)
        # A recorded report proves the option existed even if settings changed.
        eligible = offers_reporting(channel, attempt)
        if attempt is None:
            eligible = eligibility.get((channel, key), eligible)
        if key in metrics.reached_pairs and (event.event_type == EventType.CLICKED_REPORT or eligible):
            metrics.reportable_pairs.add(key)
        if event.event_type in RISKY_EVENT_TYPES:
            metrics.risky_pairs.add(key)
        if event.event_type in PROTECTIVE_EVENT_TYPES and event.event_type != EventType.TRAINING_COMPLETED:
            metrics.protective_pairs.add(key)
    return dict(result)
