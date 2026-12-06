from datetime import datetime, timedelta, timezone

from app.core.config import settings
from app.core.security import decode_access_token
from app.db.session import SessionLocal
from app.models.entities import AuthSession


def _login(client, *, bearer=False):
    response = client.post(
        "/api/v1/auth/login",
        json={"email": "admin@breachsim-lab.com", "password": "Admin123!"},
        headers={"X-BreachSim-API-Client": "bearer"} if bearer else {},
    )
    assert response.status_code == 200, response.text
    return response.json(), client.cookies[settings.session_cookie_name], client.cookies[settings.csrf_cookie_name]


def _cookie(session, csrf):
    return {"Cookie": f"{settings.session_cookie_name}={session}; {settings.csrf_cookie_name}={csrf}"}


def _session(db, jwt):
    return db.query(AuthSession).filter_by(token_jti=decode_access_token(jwt)["jti"]).one()


def test_reported_token_lifetime_does_not_expose_browser_cookie_as_bearer(client, monkeypatch):
    monkeypatch.setattr(settings, "access_token_expire_minutes", 30)
    payload, jwt, _ = _login(client)
    assert payload["access_token"] is None
    assert 1790 <= payload["access_token_expires_in_seconds"] <= 1800
    cookie_mode = client.get("/api/v1/auth/me", headers={"X-BreachSim-API-Client": "bearer"})
    assert cookie_mode.status_code == 200
    assert cookie_mode.json()["access_token"] is None
    assert 1790 <= cookie_mode.json()["access_token_expires_in_seconds"] <= 1800
    assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {jwt}"}).status_code == 401

    payload, api_token, _ = _login(client, bearer=True)
    assert payload["access_token"] == api_token
    direct = client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {api_token}", "X-BreachSim-API-Client": "bearer"},
    )
    assert direct.json()["access_token"] == api_token


def test_refresh_keeps_original_deadlines_and_preserves_another_login(client, monkeypatch):
    monkeypatch.setattr(settings, "access_token_expire_minutes", 30)
    _, first, first_csrf = _login(client)
    _, other, other_csrf = _login(client)
    now = datetime.now(timezone.utc)
    with SessionLocal() as db:
        row = _session(db, first)
        row.last_seen_at = now - timedelta(minutes=5)
        row.idle_expires_at = now + timedelta(minutes=3)
        row.expires_at = now + timedelta(minutes=5)
        db.commit()
        expected = (row.last_seen_at, row.idle_expires_at, row.expires_at, row.csrf_token_hash)
    headers = _cookie(first, first_csrf)
    assert client.post("/api/v1/auth/refresh", headers=headers).status_code == 403
    renewed = client.post(
        "/api/v1/auth/refresh",
        headers={**headers, "X-CSRF-Token": first_csrf, "X-BreachSim-API-Client": "bearer"},
    )
    assert renewed.status_code == 200, renewed.text
    assert renewed.json()["access_token"] is None
    assert 290 <= renewed.json()["access_token_expires_in_seconds"] <= 300
    assert renewed.cookies[settings.csrf_cookie_name] == first_csrf
    with SessionLocal() as db:
        assert _session(db, first).revoked_at is not None
        assert _session(db, other).revoked_at is None
        current = _session(db, renewed.cookies[settings.session_cookie_name])
        assert (current.last_seen_at, current.idle_expires_at, current.expires_at, current.csrf_token_hash) == expected
    assert client.get("/api/v1/auth/me", headers=_cookie(other, other_csrf)).status_code == 200
    assert client.post("/api/v1/auth/refresh", headers={**headers, "X-CSRF-Token": first_csrf}).status_code == 401


def test_me_does_not_extend_idle_but_authenticated_activity_is_persisted(client, monkeypatch):
    monkeypatch.setattr(settings, "session_idle_minutes", 30)
    _, jwt, csrf = _login(client)
    now = datetime.now(timezone.utc)
    with SessionLocal() as db:
        row = _session(db, jwt)
        row.last_seen_at = now - timedelta(minutes=29)
        row.idle_expires_at = now + timedelta(minutes=1)
        db.commit()
        prior = row.idle_expires_at

    assert client.get("/api/v1/auth/me").status_code == 200
    assert client.post("/api/v1/auth/activity").status_code == 403
    with SessionLocal() as db:
        assert _session(db, jwt).idle_expires_at == prior
    assert client.post("/api/v1/auth/activity", headers={"X-CSRF-Token": csrf}).status_code == 204
    with SessionLocal() as db:
        row = _session(db, jwt)
        assert row.idle_expires_at > prior + timedelta(minutes=25)
        row.last_seen_at = now - timedelta(minutes=2)
        db.commit()
        prior_activity = row.last_seen_at
    assert client.get("/api/v1/campaigns").status_code == 200
    with SessionLocal() as db:
        row = _session(db, jwt)
        assert row.last_seen_at > prior_activity
        row.idle_expires_at = now - timedelta(seconds=1)
        db.commit()
    assert client.post("/api/v1/auth/refresh", headers={"X-CSRF-Token": csrf}).status_code == 401
