"""PATCH /me must refuse explicit nulls with 422, never a 500 (#549).

Every editable profile column except ``language`` is NOT NULL, and ``language``
can only be chosen, not cleared. ``ProfilePatch.no_explicit_nulls`` rejects a
null before the route writes anything, so the account stays as it was.
"""

import pytest
from conftest import register

FIELDS = ["name", "timezone", "personality", "companion_mode", "language"]


def auth(token):
    return {"Authorization": "Bearer " + token}


@pytest.mark.parametrize("field", FIELDS)
def test_null_profile_field_is_a_validation_error(client, field):
    token = register(client)["access_token"]
    before = client.get("/api/v1/me", headers=auth(token)).json()

    response = client.patch("/api/v1/me", headers=auth(token), json={field: None})

    assert response.status_code == 422, response.text
    assert client.get("/api/v1/me", headers=auth(token)).json() == before


def test_a_null_next_to_a_valid_change_writes_nothing(client):
    token = register(client)["access_token"]
    before = client.get("/api/v1/me", headers=auth(token)).json()

    response = client.patch(
        "/api/v1/me",
        headers=auth(token),
        json={"personality": "direct", "timezone": None},
    )

    assert response.status_code == 422, response.text
    assert client.get("/api/v1/me", headers=auth(token)).json() == before
