import smtplib
import uuid
from unittest.mock import Mock

import pytest

from app.db.session import SessionLocal
from app.models.entities import EmailConnection
from app.models.enums import ConnectionStatus, EmailProviderKind
from app.services.email_providers import ProviderError
from app.services.email_providers.business_smtp import BusinessSmtpProvider, smtp_secret_ref
from app.services.secret_store import SecretStore, SecretStoreError


def test_production_smtp_provisions_only_a_connection_scoped_reference(client, admin_headers, monkeypatch):
    monkeypatch.setattr("app.api.routes.enterprise.is_production_environment", lambda _: True)
    options = client.get("/api/v1/email-connections/setup-options", headers=admin_headers)
    assert options.json() == {"business_smtp_credential_mode": "key_vault"}
    config = {
        "provider": "business_smtp", "display_name": "Business mailbox", "sender_name": "BreachSim",
        "sender_email": f"training-{uuid.uuid4().hex[:8]}@example.org", "smtp_host": "smtp.hostinger.com",
    }
    rejected = client.post("/api/v1/email-connections", headers=admin_headers, json={**config, "smtp_password": "test-secret"})
    assert rejected.status_code == 422 and "test-secret" not in rejected.text
    response = client.post("/api/v1/email-connections", headers=admin_headers, json={
        **config, "credential_secret_ref": "kv://unrelated", "smtp_credential_ref": "kv://unrelated",
    })
    assert response.status_code == 201
    connection_id = uuid.UUID(response.json()["id"])
    assert response.json()["smtp_credential_ref"] == smtp_secret_ref(connection_id)
    assert "smtp_password" not in response.json()
    with SessionLocal() as db:
        connection = db.get(EmailConnection, connection_id)
        assert connection.smtp_password is None
        assert connection.credential_secret_ref == smtp_secret_ref(connection_id)


def test_vault_rotation_and_access_errors_apply_before_smtp(monkeypatch):
    monkeypatch.setattr("app.services.email_providers.business_smtp.is_production_environment", lambda _: True)
    connection = EmailConnection(
        id=uuid.uuid4(), provider=EmailProviderKind.BUSINESS_SMTP, status=ConnectionStatus.HEALTHY,
        smtp_host="smtp.hostinger.com", sender_email="training@example.org", smtp_password="stale-local-value",
    )
    connection.credential_secret_ref = smtp_secret_ref(connection.id)
    provider = BusinessSmtpProvider(connection)
    lookup = Mock(side_effect=["vault-version-one", "vault-version-two", SecretStoreError("test-secret")])
    monkeypatch.setattr(SecretStore, "_read_key_vault_secret", staticmethod(lookup))
    smtp = Mock(spec=smtplib.SMTP)
    transport = Mock(return_value=smtp)
    monkeypatch.setattr(smtplib, "SMTP", transport)
    provider.health_check()
    provider.send_verification("hello@example.org")
    assert [call.args[1] for call in smtp.login.call_args_list] == ["vault-version-one", "vault-version-two"]
    with pytest.raises(ProviderError, match="Key Vault") as error:
        provider.health_check()
    assert error.value.code == "smtp_vault_unavailable" and "test-secret" not in str(error.value)
    assert lookup.call_count == 3
    assert all(call.args == (connection.credential_secret_ref.removeprefix("kv://"),) for call in lookup.call_args_list)
    for forbidden in (None, "env://UNRELATED", "kv://unrelated"):
        connection.credential_secret_ref = forbidden
        with pytest.raises(ProviderError) as error:
            provider.health_check()
        assert error.value.code == "smtp_vault_reference_missing"
    assert transport.call_count == 2
