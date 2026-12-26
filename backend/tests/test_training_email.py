"""Isolated educational-email tests. No live sender or shared test database."""

from __future__ import annotations

import unittest
from datetime import datetime, timezone
from unittest.mock import Mock, patch
from uuid import uuid4

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.crypto import blind_index
from app.db.base import Base
from app.models.entities import (
    Campaign,
    DeliveryAttempt,
    DeliverySuppression,
    EmailConnection,
    Employee,
    EventLog,
    LandingToken,
    Organization,
    OutboxEvent,
    TrainingAssignment,
    User,
)
from app.models.enums import (
    Channel,
    ConnectionStatus,
    ConsentStatus,
    DeliveryStatus,
    EmailProviderKind,
    EmployeeStatus,
    EventType,
    SuppressionReason,
)
from app.services import training_email
from app.services.email_providers import ProviderError, SendResult


class TrainingEmailTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
        Base.metadata.create_all(self.engine)
        self.sessions = sessionmaker(bind=self.engine, expire_on_commit=False)
        self.db = self.sessions()
        self.org = Organization(name="BreachSim", slug=f"training-{uuid4().hex}", smtp_from_email="training@breachsim.tech")
        self.db.add(self.org)
        self.db.flush()
        self.user = User(organization_id=self.org.id, full_name="Administrator", email=f"admin-{uuid4().hex}@example.org", password_hash="unused")
        self.employee = Employee(
            organization_id=self.org.id, employee_id="1", full_name="Hamza <Jawad>",
            email="hamza@breachsim.tech", role_title="Engineer", risk_score=20,
            status=EmployeeStatus.ACTIVE, consent_status=ConsentStatus.CONSENTED,
        )
        self.sender = EmailConnection(
            organization_id=self.org.id, provider=EmailProviderKind.BUSINESS_SMTP,
            display_name="Training mailbox", sender_email="training@breachsim.tech",
            sender_name="BreachSim Training", status=ConnectionStatus.HEALTHY,
        )
        self.db.add_all([self.user, self.employee, self.sender])
        self.db.commit()
        self.provider = Mock()
        self.provider.send.return_value = SendResult(accepted=True, provider_message_id="training-message-1")
        self.session_patch = patch.object(training_email, "SessionLocal", self.sessions)
        self.provider_patch = patch.object(training_email, "provider_for_connection", return_value=self.provider)
        self.session_patch.start()
        self.provider_factory = self.provider_patch.start()

    def tearDown(self):
        self.provider_patch.stop()
        self.session_patch.stop()
        self.db.close()
        self.engine.dispose()

    def source(self, channel=Channel.SMS, *, sandbox=False):
        campaign = Campaign(
            organization_id=self.org.id, created_by_user_id=self.user.id,
            name="December <link> awareness", channel=channel, sandbox_mode=sandbox,
        )
        self.db.add(campaign)
        self.db.flush()
        attempt = DeliveryAttempt(
            campaign_id=campaign.id, employee_id=self.employee.id, channel=channel,
            sandbox_mode=sandbox, status=DeliveryStatus.SANDBOXED if sandbox else DeliveryStatus.ACCEPTED,
            preview_payload={"body_copy": "Never copy these instructions https://untrusted.example.org"},
        )
        self.db.add(attempt)
        self.db.flush()
        token = LandingToken(
            delivery_attempt_id=attempt.id, employee_id=self.employee.id,
            campaign_id=campaign.id, landing_type="notification", token=uuid4().hex,
        )
        self.db.add(token)
        self.db.flush()
        event = EventLog(
            organization_id=self.org.id, employee_id=self.employee.id, campaign_id=campaign.id,
            delivery_attempt_id=attempt.id, landing_token_id=token.id,
            event_type=EventType.SCANNED_QR if channel == Channel.QR else EventType.CLICKED_LINK,
            channel=channel, pseudo_event_id=uuid4().hex, event_metadata={"source": "public_entry"},
        )
        self.db.add(event)
        self.db.commit()
        return event, campaign, attempt, token

    def queue(self, event):
        row = training_email.queue_training_email(self.db, source_event=event)
        self.db.commit()
        return row

    def status(self, event):
        self.db.expire_all()
        return self.db.get(EventLog, event.id).event_metadata

    def test_each_channel_has_personalized_educational_copy_without_extra_events_or_score(self):
        for channel, action, guidance in (
            (Channel.SMS, "You clicked an SMS simulation link", "text messages"),
            (Channel.EMAIL, "You clicked an Email simulation link", "sender's full email address"),
            (Channel.QR, "You scanned a QR code in a simulation", "Preview the destination address"),
        ):
            with self.subTest(channel=channel):
                event, _, _, _ = self.source(channel)
                self.queue(event)
                events_before = self.db.query(EventLog).count()
                attempts_before = self.db.query(DeliveryAttempt).count()
                self.assertEqual(training_email.process_training_email(event.id), "accepted")
                envelope = self.provider.send.call_args.args[0]
                self.assertEqual(envelope.recipient, "hamza@breachsim.tech")
                self.assertEqual(envelope.sender_email, "training@breachsim.tech")
                self.assertIn("Hi Hamza <Jawad>", envelope.text_body)
                self.assertIn("Hamza &lt;Jawad&gt;", envelope.html_body)
                self.assertIn("December &lt;link&gt;", envelope.html_body)
                self.assertIn(action, envelope.text_body)
                self.assertIn(guidance, envelope.text_body)
                self.assertIn("change it through the official site", envelope.text_body)
                self.assertNotIn("untrusted.example.org", envelope.text_body)
                self.assertNotIn("href=", envelope.html_body)
                self.assertEqual(self.db.query(EventLog).count(), events_before)
                self.assertEqual(self.db.query(DeliveryAttempt).count(), attempts_before)
                self.assertEqual(self.db.query(TrainingAssignment).count(), 0)
                self.assertEqual(self.db.get(Employee, self.employee.id).risk_score, 20)

    def test_queue_is_once_per_landing_token_even_with_a_different_source_event(self):
        event, _, _, _ = self.source()
        row = self.queue(event)
        self.assertEqual(row.payload, {"source_event_id": str(event.id)})
        self.assertEqual(row.aggregate_type, "training_email")
        self.assertEqual(row.aggregate_id, event.landing_token_id)
        self.assertIsNone(self.queue(event))
        second = EventLog(
            organization_id=event.organization_id, employee_id=event.employee_id,
            campaign_id=event.campaign_id, delivery_attempt_id=event.delivery_attempt_id,
            landing_token_id=event.landing_token_id, channel=event.channel,
            event_type=EventType.CLICKED_LINK, pseudo_event_id=uuid4().hex,
        )
        self.db.add(second)
        self.db.commit()
        self.assertIsNone(self.queue(second))
        self.assertEqual(self.db.query(OutboxEvent).count(), 1)

    def test_worker_is_idempotent_and_does_not_mutate_outbox(self):
        event, _, _, _ = self.source()
        row = self.queue(event)
        before = (row.status, row.publish_attempts, row.published_at)
        self.assertEqual(training_email.process_training_email(str(event.id)), "accepted")
        self.assertEqual(training_email.process_training_email(event.id), "accepted")
        self.provider.send.assert_called_once()
        self.db.refresh(row)
        self.assertEqual((row.status, row.publish_attempts, row.published_at), before)
        self.assertEqual(self.status(event)["training_email_provider_message_id"], "training-message-1")

    def test_sandbox_inactive_nonconsenting_and_suppressed_recipients_do_not_queue(self):
        event, _, _, _ = self.source(sandbox=True)
        self.assertIsNone(self.queue(event))
        live, _, _, _ = self.source()
        self.employee.consent_status = ConsentStatus.OPTED_OUT
        self.db.commit()
        self.assertIsNone(self.queue(live))
        self.employee.consent_status = ConsentStatus.CONSENTED
        self.employee.status = EmployeeStatus.INACTIVE
        self.db.commit()
        self.assertIsNone(self.queue(live))
        self.employee.status = EmployeeStatus.ACTIVE
        self.db.add(DeliverySuppression(
            organization_id=self.org.id, email_hash=blind_index(self.employee.email, namespace="employee-email"),
            active=True, reason=SuppressionReason.OPT_OUT,
        ))
        self.db.commit()
        self.assertIsNone(self.queue(live))
        self.provider.send.assert_not_called()

    def test_eligibility_is_rechecked_before_sending(self):
        event, _, _, _ = self.source()
        self.queue(event)
        self.employee.consent_status = ConsentStatus.OPTED_OUT
        self.db.commit()
        self.assertEqual(training_email.process_training_email(event.id), "suppressed")
        self.provider.send.assert_not_called()
        self.assertEqual(self.status(event)["training_email_status"], "suppressed")

    def test_campaign_sender_is_preferred_for_email_and_tenant_boundary_is_enforced(self):
        event, campaign, _, _ = self.source(Channel.EMAIL)
        selected = EmailConnection(
            organization_id=self.org.id, provider=EmailProviderKind.GOOGLE_WORKSPACE,
            display_name="Selected", sender_email="security@breachsim.tech", sender_name="Security",
            status=ConnectionStatus.HEALTHY,
        )
        other_org = Organization(name="Other", slug=uuid4().hex)
        self.db.add_all([selected, other_org])
        self.db.flush()
        foreign = EmailConnection(
            organization_id=other_org.id, provider=EmailProviderKind.BUSINESS_SMTP,
            display_name="Foreign", sender_email="training@other.example.org", sender_name="Other",
            status=ConnectionStatus.HEALTHY,
        )
        self.db.add(foreign)
        campaign.email_connection_id = selected.id
        self.db.commit()
        self.queue(event)
        training_email.process_training_email(event.id)
        self.assertEqual(self.provider.send.call_args.args[0].sender_email, selected.sender_email)
        next_event, next_campaign, _, _ = self.source(Channel.QR)
        next_campaign.email_connection_id = foreign.id
        self.db.commit()
        self.queue(next_event)
        training_email.process_training_email(next_event.id)
        self.assertEqual(self.provider.send.call_args.args[0].sender_email, self.sender.sender_email)
        foreign_event, _, _, _ = self.source()
        foreign_event.organization_id = other_org.id
        self.db.commit()
        self.assertIsNone(self.queue(foreign_event))

    def test_graph_followup_uses_custom_headers(self):
        event, campaign, _, _ = self.source(Channel.EMAIL)
        self.sender.provider = EmailProviderKind.MICROSOFT_GRAPH
        campaign.email_connection_id = self.sender.id
        self.db.commit()
        self.queue(event)
        self.assertEqual(training_email.process_training_email(event.id), "accepted")
        message = self.provider.send.call_args.args[0]
        self.assertEqual(message.headers["X-BreachSim-Training"], "post-click")
        self.assertTrue(all(key.startswith("X-") for key in message.headers))

    def test_no_sender_remains_retryable_then_sends_after_configuration(self):
        event, _, _, _ = self.source()
        self.sender.status = ConnectionStatus.DEGRADED
        self.db.commit()
        self.assertIsNotNone(self.queue(event))
        with self.assertRaises(ProviderError) as raised:
            training_email.process_training_email(event.id)
        self.assertTrue(raised.exception.retryable)
        self.assertEqual(self.status(event)["training_email_status"], "unavailable")
        self.provider.send.assert_not_called()
        self.sender.status = ConnectionStatus.HEALTHY
        self.db.commit()
        self.assertEqual(training_email.process_training_email(event.id), "accepted")

    def test_definite_transient_failure_retries_and_sanitizes_errors(self):
        event, _, _, _ = self.source()
        self.queue(event)
        self.provider.send.side_effect = [
            ProviderError("secret provider detail", code="smtp_451", retryable=True, retry_after_seconds=60),
            SendResult(accepted=True),
        ]
        with self.assertRaises(ProviderError) as raised:
            training_email.process_training_email(event.id)
        self.assertTrue(raised.exception.retryable)
        self.assertEqual(raised.exception.retry_after_seconds, 60)
        self.assertNotIn("secret provider detail", str(raised.exception))
        self.assertEqual(self.status(event)["training_email_status"], "queued")
        self.assertEqual(training_email.process_training_email(event.id), "accepted")
        self.assertEqual(self.provider.send.call_count, 2)

    def test_unknown_handoff_and_interrupted_worker_do_not_resend(self):
        event, _, _, _ = self.source()
        self.queue(event)
        self.provider.send.side_effect = ProviderError("private detail", code="smtp_submission_unknown", retryable=True, outcome_unknown=True)
        self.assertEqual(training_email.process_training_email(event.id), "unknown")
        self.assertEqual(training_email.process_training_email(event.id), "unknown")
        self.provider.send.assert_called_once()
        interrupted, _, _, _ = self.source()
        self.queue(interrupted)
        interrupted.event_metadata = {**interrupted.event_metadata, "training_email_status": "sending"}
        self.db.commit()
        self.assertEqual(training_email.process_training_email(interrupted.id), "unknown")
        self.assertEqual(self.provider.send.call_count, 1)

    def test_permanent_failure_is_terminal_and_missing_source_is_skipped(self):
        event, _, _, _ = self.source()
        self.queue(event)
        self.provider.send.side_effect = ProviderError("private detail", code="smtp_550", retryable=False)
        self.assertEqual(training_email.process_training_email(event.id), "failed")
        self.assertEqual(training_email.process_training_email(event.id), "failed")
        self.provider.send.assert_called_once()
        self.assertEqual(training_email.process_training_email(uuid4()), "missing")

    def test_suspended_organization_does_not_queue(self):
        event, _, _, _ = self.source()
        self.org.suspended_at = datetime.now(timezone.utc)
        self.db.commit()
        self.assertIsNone(self.queue(event))


if __name__ == "__main__":
    unittest.main()
