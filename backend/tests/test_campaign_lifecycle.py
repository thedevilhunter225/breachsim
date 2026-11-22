from __future__ import annotations

import uuid


def _approved_scenario(client, manager_headers, admin_headers) -> tuple[str, str]:
    employee = client.get("/api/v1/employees", headers=manager_headers).json()[0]
    scenario = client.post(
        "/api/v1/scenarios/generate",
        json={"employee_id": employee["id"], "channel": "email", "theme": "document review", "difficulty_level": "low"},
        headers=manager_headers,
    ).json()
    assert client.post(f"/api/v1/scenarios/{scenario['id']}/approve", headers=admin_headers).status_code == 200
    return employee["id"], scenario["id"]


def _campaign(client, manager_headers, employee_id: str, scenario_id: str, *, second_approval: bool) -> dict:
    response = client.post(
        "/api/v1/campaigns",
        json={
            "name": f"Lifecycle {uuid.uuid4().hex[:6]}",
            "channel": "email",
            "target_employee_ids": [employee_id],
            "scenario_ids": [scenario_id],
            "requires_second_approval": second_approval,
        },
        headers=manager_headers,
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_active_campaign_can_be_completed_and_not_relaunched(client, admin_headers, manager_headers, auditor_headers):
    employee_id, scenario_id = _approved_scenario(client, manager_headers, admin_headers)
    campaign = _campaign(client, manager_headers, employee_id, scenario_id, second_approval=False)
    campaign_id = campaign["id"]

    early = client.post(f"/api/v1/campaigns/{campaign_id}/complete", headers=manager_headers)
    assert early.status_code == 409, "a draft cannot be completed"

    client.post(f"/api/v1/campaigns/{campaign_id}/request-approval", headers=manager_headers)
    client.post(f"/api/v1/campaigns/{campaign_id}/approve", headers=admin_headers)
    assert client.post(f"/api/v1/campaigns/{campaign_id}/launch-sandbox", headers=manager_headers).status_code == 200

    assert client.post(f"/api/v1/campaigns/{campaign_id}/complete", headers=auditor_headers).status_code == 403

    completed = client.post(f"/api/v1/campaigns/{campaign_id}/complete", headers=manager_headers)
    assert completed.status_code == 200, completed.text
    assert completed.json()["status"] == "completed"

    relaunch = client.post(f"/api/v1/campaigns/{campaign_id}/launch-sandbox", headers=manager_headers)
    assert relaunch.status_code == 400


def test_first_approval_is_visible_until_a_second_admin_approves(
    client, admin_headers, manager_headers, reviewer_headers
):
    employee_id, scenario_id = _approved_scenario(client, manager_headers, admin_headers)
    campaign = _campaign(client, manager_headers, employee_id, scenario_id, second_approval=True)
    campaign_id = campaign["id"]
    client.post(f"/api/v1/campaigns/{campaign_id}/request-approval", headers=manager_headers)

    first = client.post(f"/api/v1/campaigns/{campaign_id}/approve", headers=admin_headers).json()
    assert first["status"] == "pending_approval"
    assert first["approved_by_user_id"] is not None
    assert first["second_approved_by_user_id"] is None

    second = client.post(f"/api/v1/campaigns/{campaign_id}/approve", headers=reviewer_headers).json()
    assert second["status"] == "approved"
    assert second["second_approved_by_user_id"] is not None


def test_live_campaign_requires_an_independent_admin_even_if_scenario_author_approves(
    client, admin_headers, reviewer_headers
):
    employee = client.get("/api/v1/employees", headers=admin_headers).json()[0]
    scenario_response = client.post(
        "/api/v1/scenarios/generate",
        json={"employee_id": employee["id"], "channel": "email", "theme": "document review", "difficulty_level": "low"},
        headers=admin_headers,
    )
    assert scenario_response.status_code == 201, scenario_response.text
    scenario_id = scenario_response.json()["id"]
    self_approval = client.post(f"/api/v1/scenarios/{scenario_id}/approve", headers=admin_headers)
    assert self_approval.status_code == 200, self_approval.text

    created = client.post(
        "/api/v1/campaigns",
        json={
            "name": f"Live approval {uuid.uuid4().hex[:6]}",
            "channel": "email",
            "target_employee_ids": [employee["id"]],
            "scenario_ids": [scenario_id],
            "sandbox_mode": False,
            "requires_second_approval": False,
        },
        headers=admin_headers,
    )
    assert created.status_code == 201, created.text
    assert created.json()["requires_second_approval"] is True
    campaign_id = created.json()["id"]
    assert client.post(f"/api/v1/campaigns/{campaign_id}/request-approval", headers=admin_headers).status_code == 200
    first = client.post(f"/api/v1/campaigns/{campaign_id}/approve", headers=admin_headers)
    assert first.status_code == 200 and first.json()["status"] == "pending_approval"
    assert client.post(f"/api/v1/campaigns/{campaign_id}/approve", headers=admin_headers).status_code == 400
    premature = client.post(
        f"/api/v1/campaigns/{campaign_id}/runs",
        json={},
        headers={**admin_headers, "Idempotency-Key": f"premature-{uuid.uuid4()}"},
    )
    assert premature.status_code == 409

    second = client.post(f"/api/v1/campaigns/{campaign_id}/approve", headers=reviewer_headers)
    assert second.status_code == 200 and second.json()["status"] == "approved"
    checked = client.post(
        f"/api/v1/campaigns/{campaign_id}/runs",
        json={},
        headers={**admin_headers, "Idempotency-Key": f"checked-{uuid.uuid4()}"},
    )
    assert checked.status_code == 409
    assert "healthy email connection" in checked.json()["detail"]


def test_lab_adapter_refuses_outbound_without_an_independent_campaign_approval(
    client, admin_headers, reviewer_headers, monkeypatch
):
    from app.services import delivery

    department = client.get("/api/v1/departments", headers=admin_headers).json()[0]
    employee_response = client.post(
        "/api/v1/employees",
        json={
            "employee_id": f"LAB-{uuid.uuid4().hex[:6]}",
            "full_name": "Lab Approval Probe",
            "email": f"lab-{uuid.uuid4().hex[:6]}@example.com",
            "role_title": "Analyst",
            "department_id": department["id"],
            "consent_status": "consented",
        },
        headers=admin_headers,
    )
    assert employee_response.status_code == 201, employee_response.text
    employee = employee_response.json()
    scenario = client.post(
        "/api/v1/scenarios/generate",
        json={"employee_id": employee["id"], "channel": "email", "theme": "document review", "difficulty_level": "low"},
        headers=admin_headers,
    ).json()
    assert client.post(f"/api/v1/scenarios/{scenario['id']}/approve", headers=admin_headers).status_code == 200
    campaign = client.post(
        "/api/v1/campaigns",
        json={
            "name": f"Lab adapter {uuid.uuid4().hex[:6]}",
            "channel": "email",
            "target_employee_ids": [employee["id"]],
            "scenario_ids": [scenario["id"]],
            "sandbox_mode": True,
            "requires_second_approval": False,
        },
        headers=admin_headers,
    ).json()
    campaign_id = campaign["id"]
    assert client.post(f"/api/v1/campaigns/{campaign_id}/request-approval", headers=admin_headers).status_code == 200
    assert client.post(f"/api/v1/campaigns/{campaign_id}/approve", headers=admin_headers).status_code == 200

    sent = []
    monkeypatch.setattr(delivery, "_outbound_available", lambda channel, organization: True)
    monkeypatch.setattr(delivery, "send_lab_email", lambda **kwargs: sent.append(kwargs))
    blocked = client.post(f"/api/v1/campaigns/{campaign_id}/deliver", headers=admin_headers)
    assert blocked.status_code == 409
    assert "two different administrators" in blocked.json()["detail"]
    assert sent == []

    updated = client.patch(
        f"/api/v1/campaigns/{campaign_id}", json={"requires_second_approval": True}, headers=admin_headers
    )
    assert updated.status_code == 200, updated.text
    second = client.post(f"/api/v1/campaigns/{campaign_id}/approve", headers=reviewer_headers)
    assert second.status_code == 200 and second.json()["second_approved_by_user_id"] is not None
    delivered = client.post(f"/api/v1/campaigns/{campaign_id}/deliver", headers=admin_headers)
    assert delivered.status_code == 200, delivered.text
    assert len(sent) == 1


def test_switching_an_approved_sandbox_campaign_to_live_requires_fresh_review(
    client, admin_headers, manager_headers, reviewer_headers
):
    employee_id, scenario_id = _approved_scenario(client, manager_headers, admin_headers)
    campaign = _campaign(client, manager_headers, employee_id, scenario_id, second_approval=False)
    campaign_id = campaign["id"]
    assert client.post(f"/api/v1/campaigns/{campaign_id}/request-approval", headers=manager_headers).status_code == 200
    approved = client.post(f"/api/v1/campaigns/{campaign_id}/approve", headers=admin_headers)
    assert approved.status_code == 200 and approved.json()["status"] == "approved"

    switched = client.patch(
        f"/api/v1/campaigns/{campaign_id}",
        json={"sandbox_mode": False, "requires_second_approval": False},
        headers=manager_headers,
    )
    assert switched.status_code == 200, switched.text
    assert switched.json()["requires_second_approval"] is True
    assert switched.json()["status"] == "pending_approval"
    assert switched.json()["approved_by_user_id"] is None

    first = client.post(f"/api/v1/campaigns/{campaign_id}/approve", headers=admin_headers)
    assert first.status_code == 200 and first.json()["status"] == "pending_approval"
    second = client.post(f"/api/v1/campaigns/{campaign_id}/approve", headers=reviewer_headers)
    assert second.status_code == 200 and second.json()["status"] == "approved"


def test_editing_approved_scenario_resets_linked_live_campaign_approvals(
    client, admin_headers, reviewer_headers
):
    employee = client.get("/api/v1/employees", headers=admin_headers).json()[0]
    generated = client.post(
        "/api/v1/scenarios/generate",
        json={"employee_id": employee["id"], "channel": "email", "theme": "document review", "difficulty_level": "low"},
        headers=admin_headers,
    )
    assert generated.status_code == 201, generated.text
    scenario_id = generated.json()["id"]
    assert client.post(f"/api/v1/scenarios/{scenario_id}/approve", headers=admin_headers).status_code == 200
    created = client.post(
        "/api/v1/campaigns",
        json={
            "name": f"Edit reset {uuid.uuid4().hex[:6]}",
            "channel": "email",
            "target_employee_ids": [employee["id"]],
            "scenario_ids": [scenario_id],
            "sandbox_mode": False,
        },
        headers=admin_headers,
    )
    assert created.status_code == 201, created.text
    campaign_id = created.json()["id"]
    assert client.post(f"/api/v1/campaigns/{campaign_id}/request-approval", headers=admin_headers).status_code == 200
    assert client.post(f"/api/v1/campaigns/{campaign_id}/approve", headers=admin_headers).status_code == 200
    approved = client.post(f"/api/v1/campaigns/{campaign_id}/approve", headers=reviewer_headers)
    assert approved.status_code == 200 and approved.json()["status"] == "approved"

    edited = client.patch(
        f"/api/v1/scenarios/{scenario_id}",
        json={
            "subject": "Updated document review request",
            "body_copy": "Please review the updated document in the approved training workflow.",
            "cta_text": "Review document",
            "landing_page_copy": "Training page for the updated document review scenario.",
        },
        headers=admin_headers,
    )
    assert edited.status_code == 200, edited.text
    assert edited.json()["status"] == "pending_approval"
    campaign = client.get(f"/api/v1/campaigns/{campaign_id}", headers=admin_headers).json()
    assert campaign["status"] == "pending_approval"
    assert campaign["approved_by_user_id"] is None
    assert campaign["second_approved_by_user_id"] is None
    blocked = client.post(
        f"/api/v1/campaigns/{campaign_id}/runs",
        json={},
        headers={**admin_headers, "Idempotency-Key": f"edited-{uuid.uuid4()}"},
    )
    assert blocked.status_code == 409
