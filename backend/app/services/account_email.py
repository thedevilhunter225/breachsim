from __future__ import annotations

import re
import smtplib
import ssl
from contextlib import suppress
from email.errors import HeaderParseError
from email.headerregistry import Address
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
from ipaddress import ip_address
from urllib.parse import urlsplit

from app.core.config import is_loopback_or_test_host, settings

_SMTP_TIMEOUT_SECONDS = 8
_DNS_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", re.IGNORECASE)
_INVITE_TOKEN = re.compile(r"[A-Za-z0-9_-]{8,32}\.[A-Za-z0-9_-]{20,128}")


def _invite_url_prefix() -> str | None:
    base_url = settings.frontend_base_url.rstrip("/")
    if any(ord(char) <= 32 or ord(char) == 127 for char in base_url) or any(char in base_url for char in "?#\\"):
        return None
    try:
        url = urlsplit(base_url)
        hostname = url.hostname
        port = url.port
    except ValueError:
        return None
    if (
        url.scheme != "https"
        or not hostname
        or url.username is not None
        or url.password is not None
        or url.path
        or port == 0
        or url.netloc.endswith(":")
        or is_loopback_or_test_host(hostname)
    ):
        return None

    try:
        address = ip_address(hostname)
    except ValueError:
        try:
            labels = hostname.rstrip(".").encode("idna").decode("ascii").split(".")
        except UnicodeError:
            return None
        if len(labels) < 2 or labels[-1] in {"example", "home", "internal", "invalid", "local", "test"}:
            return None
        if labels[-1].isdigit() or any(_DNS_LABEL.fullmatch(label) is None for label in labels):
            return None
    else:
        if not address.is_global:
            return None

    return f"{base_url}/accept-invite?token="


def invite_email_available() -> bool:
    return bool(
        settings.account_email_smtp_host.strip()
        and 0 < settings.account_email_smtp_port <= 65535
        and settings.account_email_smtp_username.strip()
        and settings.account_email_smtp_password
        and settings.account_email_smtp_password.get_secret_value()
        and settings.account_email_from.strip()
        and _invite_url_prefix()
    )


def send_account_invitation(*, recipient: str, invite_url: str) -> None:
    if not invite_email_available():
        raise ValueError("Account invitation email settings are incomplete or invalid")

    prefix = _invite_url_prefix()
    if not prefix or not invite_url.startswith(prefix) or not _INVITE_TOKEN.fullmatch(invite_url[len(prefix) :]):
        raise ValueError("The account invitation URL does not match the configured BreachSim site")

    try:
        sender = Address(display_name="BreachSim", addr_spec=settings.account_email_from)
        addressee = Address(addr_spec=recipient)
    except (HeaderParseError, ValueError):
        raise ValueError("The account invitation sender or recipient is invalid") from None

    message = EmailMessage()
    message["Subject"] = "Your BreachSim administrator invitation"
    message["From"] = sender
    message["To"] = addressee
    message["Date"] = formatdate(usegmt=True)
    message["Message-ID"] = make_msgid(domain=sender.domain)
    message.set_content(
        "A BreachSim platform operator invited you to set up an organization administrator account.\n\n"
        f"Accept your invitation: {invite_url}\n\n"
        "The invitation expires after 72 hours. If you did not expect this email, you can ignore it.\n"
    )

    password = settings.account_email_smtp_password
    if password is None:
        raise ValueError("The account invitation SMTP password is missing")

    server = smtplib.SMTP_SSL(
        settings.account_email_smtp_host,
        settings.account_email_smtp_port,
        context=ssl.create_default_context(),
        timeout=_SMTP_TIMEOUT_SECONDS,
    )
    try:
        server.login(settings.account_email_smtp_username, password.get_secret_value())
        server.send_message(message, from_addr=sender.addr_spec, to_addrs=[addressee.addr_spec])
    finally:
        # A failure closing the socket must not turn an already accepted message into a send failure.
        with suppress(OSError):
            server.close()
