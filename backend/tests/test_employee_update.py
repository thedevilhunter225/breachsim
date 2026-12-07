from __future__ import annotations

import uuid


def _create_employee(client, admin_headers):
    suffix = uuid.uuid4().hex[:10]
    response = client.post(
        "/api/v1/employees",
        headers=admin_headers,
        json={
            "employee_id": f"EMP-{suffix}",
            "full_name": "Employee ID Test",
            "email": f"employee-id-{suffix}@example.com",
            "role_title": "Analyst",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_employee_id_can_be_updated_in_place_and_remains_unique(client, admin_headers):
    employee = _create_employee(client, admin_headers)
    other = _create_employee(client, admin_headers)
    path = f"/api/v1/employees/{employee['id']}"
    updated_id = f"STAFF-{uuid.uuid4().hex[:10]}"

    response = client.patch(path, headers=admin_headers, json={"employee_id": f"  {updated_id}  "})
    assert response.status_code == 200, response.text
    assert response.json()["id"] == employee["id"]
    assert response.json()["employee_id"] == updated_id

    for invalid_id, expected_status in [(other["employee_id"], 409), ("   ", 422), ("x" * 65, 422)]:
        response = client.patch(path, headers=admin_headers, json={"employee_id": invalid_id})
        assert response.status_code == expected_status, response.text

    response = client.get(path, headers=admin_headers)
    assert response.status_code == 200, response.text
    assert response.json()["id"] == employee["id"]
    assert response.json()["employee_id"] == updated_id
