from __future__ import annotations

from uuid import UUID

from app.db.session import SessionLocal
from app.models.entities import AuditLog, PolicyVersion


def test_policy_ignores_retired_approval_setting(client, admin_headers):
    path = "/api/v1/policies/current"
    retired_field = "second_approval_required"
    response = client.get(path, headers=admin_headers)
    assert response.status_code == 200, response.text
    current = response.json()
    assert retired_field not in current

    with SessionLocal() as db:
        versions = db.query(PolicyVersion).filter_by(policy_id=UUID(current["id"]))
        previous_ids = [version.id for version in versions]

    updated = client.put(path, headers=admin_headers, json={**current, retired_field: False})
    assert updated.status_code == 200, updated.text
    assert updated.json() == current

    with SessionLocal() as db:
        version = (
            db.query(PolicyVersion)
            .filter(PolicyVersion.policy_id == UUID(current["id"]), PolicyVersion.id.not_in(previous_ids))
            .one()
        )
        entry = (
            db.query(AuditLog)
            .filter_by(action="policy.update", resource_id=current["id"])
            .order_by(AuditLog.occurred_at.desc())
            .first()
        )
        assert retired_field not in version.snapshot
        assert entry is not None and retired_field not in entry.details
