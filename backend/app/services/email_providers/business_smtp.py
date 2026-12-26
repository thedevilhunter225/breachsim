from __future__ import annotations

import re
import smtplib
import ssl
from contextlib import contextmanager, suppress
from email.message import EmailMessage
from email.utils import formataddr, formatdate, make_msgid
from html import escape
from urllib.parse import urlsplit
from uuid import UUID

from email_validator import validate_email

from app.core.config import is_production_environment, settings
from app.models.enums import ConnectionStatus, EmailProviderKind
from app.services.email_providers.base import EmailEnvelope, EmailProvider, ProviderError, SendResult
from app.services.email_rendering import RenderedEmail
from app.services.secret_store import SecretStoreError, secret_store

VERIFICATION_SENDER_NAME = "BreachSim"
VERIFICATION_SUBJECT = "BreachSim delivery verification"
VERIFICATION_BODY = "This is a BreachSim verification message. Opening the test page records this exercise in your risk profile."
VERIFICATION_CTA = "Open the verification page"


def smtp_secret_ref(connection_id: UUID) -> str:
    return f"kv://business-smtp-{connection_id.hex}"


def allowed_smtp_host(value: str | None) -> bool:
    allowed = {name.strip().casefold() for name in settings.business_smtp_allowed_hosts.split(",") if name.strip()}
    return bool(value and value in allowed)


def _verification_host(url: str, route: str, suffix: str = "") -> str:
    parsed = urlsplit(url)
    path = rf"(?:/api/v1/public)?/{route}/[A-Za-z0-9_-]{{8,32}}\.[A-Za-z0-9_-]{{20,128}}{re.escape(suffix)}"
    if (
        parsed.scheme != "https" or not parsed.hostname or parsed.netloc != parsed.hostname
        or parsed.query or parsed.fragment or not re.fullmatch(path, parsed.path)
    ):
        raise ValueError("Invalid verification destination")
    return parsed.hostname


def verification_content(landing_url: str | None = None, qr_image_url: str | None = None) -> RenderedEmail:
    if landing_url is None:
        if qr_image_url is not None:
            raise ValueError("A QR verification requires a landing URL")
        body = "This message verifies your business mailbox connection to BreachSim."
        return RenderedEmail("BreachSim email connection verification", body, f"<p>{body}</p>")

    hostname = _verification_host(landing_url, "q" if qr_image_url is not None else "l")
    link = f'<a href="{escape(landing_url, quote=True)}">{VERIFICATION_CTA}</a>'
    image = ""
    if qr_image_url is not None:
        if _verification_host(qr_image_url, "qr-assets", ".png") != hostname:
            raise ValueError("The QR image and landing page must use the same domain")
        image = (
            f'<p><img src="{escape(qr_image_url, quote=True)}" width="320" '
            'alt="QR code for the BreachSim verification page"></p>'
        )
    return RenderedEmail(
        VERIFICATION_SUBJECT,
        f"{VERIFICATION_BODY}\n\n{VERIFICATION_CTA}: {landing_url}",
        f"<p>{VERIFICATION_BODY}</p>{image}<p>{link}</p>",
    )


class BusinessSmtpProvider(EmailProvider):
    @contextmanager
    def _session(self):
        connection = self.connection
        if (
            connection.provider != EmailProviderKind.BUSINESS_SMTP
            or connection.revoked_at is not None or connection.status == ConnectionStatus.REVOKED
            or not allowed_smtp_host(connection.smtp_host)
        ):
            raise ProviderError("SMTP connection is unavailable", code="smtp_unavailable", retryable=False)
        if is_production_environment(settings.environment) or connection.credential_secret_ref:
            reference = smtp_secret_ref(connection.id)
            if connection.credential_secret_ref != reference:
                raise ProviderError("Reconnect this SMTP mailbox to provision its Key Vault credential", code="smtp_vault_reference_missing", retryable=False)
            try:
                password = secret_store.get(reference, fresh=True)
            except SecretStoreError:
                raise ProviderError(
                    "Could not read the SMTP password from Key Vault. Check the displayed secret name and vault access.",
                    code="smtp_vault_unavailable", retryable=True,
                ) from None
        else:
            password = connection.smtp_password
        if not password:
            raise ProviderError("SMTP credential is unavailable", code="smtp_unavailable", retryable=False)
        client = None
        try:
            client = smtplib.SMTP(connection.smtp_host, 587, timeout=settings.email_provider_timeout_seconds)
            client.starttls(context=ssl.create_default_context())
            client.login(connection.sender_email, password)
            yield client
        except ssl.SSLError:
            raise ProviderError("SMTP TLS verification failed", code="smtp_tls_failed", retryable=False) from None
        except smtplib.SMTPResponseException as exc:
            raise ProviderError(
                "SMTP server rejected the request", code=f"smtp_{exc.smtp_code}", retryable=400 <= exc.smtp_code < 500,
            ) from None
        except smtplib.SMTPNotSupportedError:
            raise ProviderError(
                "SMTP requires STARTTLS and authentication", code="smtp_unsupported", retryable=False,
            ) from None
        except UnicodeError:
            raise ProviderError("SMTP credentials could not be encoded", code="smtp_auth_encoding", retryable=False) from None
        except (OSError, smtplib.SMTPException):
            raise ProviderError("Could not establish the SMTP session", code="smtp_connect_failed", retryable=True) from None
        finally:
            if client is not None:
                # A disconnect after the final DATA reply does not undo acceptance.
                with suppress(OSError):
                    client.close()

    def health_check(self) -> None:
        with self._session():
            pass

    def send(self, envelope: EmailEnvelope) -> SendResult:
        return self._submit(envelope)

    def send_verification(
        self, recipient: str, landing_url: str | None = None, qr_image_url: str | None = None,
    ) -> SendResult:
        try:
            recipient = validate_email(recipient, check_deliverability=False, allow_smtputf8=False).normalized
            content = verification_content(landing_url, qr_image_url)
        except ValueError:
            raise ProviderError("Invalid SMTP verification message", code="smtp_invalid_verification", retryable=False) from None
        return self._submit(
            EmailEnvelope(
                recipient=recipient, sender_email=self.connection.sender_email,
                sender_name=VERIFICATION_SENDER_NAME, subject=content.subject,
                text_body=content.text_body, html_body=content.html_body, idempotency_key="verification",
            )
        )

    def _submit(self, envelope: EmailEnvelope) -> SendResult:
        try:
            recipient = validate_email(
                envelope.recipient, check_deliverability=False, allow_smtputf8=False,
            ).normalized
        except ValueError:
            raise ProviderError("Invalid SMTP recipient", code="smtp_invalid_recipient", retryable=False) from None
        message = EmailMessage()
        sender = envelope.sender_email
        message["From"] = formataddr((envelope.sender_name, sender))
        message["To"] = recipient
        message["Subject"] = envelope.subject
        message["Date"] = formatdate(localtime=False)
        message["Message-ID"] = make_msgid(domain=sender.rpartition("@")[2])
        for name, value in envelope.headers.items():
            message[name] = value
        message.set_content(envelope.text_body)
        message.add_alternative(envelope.html_body, subtype="html")
        with self._session() as client:
            try:
                client.send_message(message, from_addr=sender, to_addrs=[recipient])
            except smtplib.SMTPRecipientsRefused as exc:
                code, _ = next(iter(exc.recipients.values()), (550, b""))
                raise ProviderError("SMTP recipient was refused", code=f"smtp_{code}", retryable=400 <= code < 500) from None
            except smtplib.SMTPResponseException:
                # A negative reply confirms rejection.
                raise
            except (OSError, smtplib.SMTPServerDisconnected):
                raise ProviderError(
                    "SMTP submission outcome is unknown", code="smtp_submission_unknown", retryable=False, outcome_unknown=True,
                ) from None
        return SendResult(accepted=True, provider_message_id=str(message["Message-ID"]))
