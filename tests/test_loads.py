"""Loads tests: create, list, read, update, cancel, status machine, RBAC, audit."""

import pytest

import dispatchplatform.loads as loads_module
from dispatchplatform.auth import create_access_token, hash_password
from dispatchplatform.loads import router as loads_router
from dispatchplatform.loads.service import (
    STATUS_FLOW,
    cancel_load,
    change_status,
    create_load,
    get_load,
    list_loads,
    update_load,
)
from dispatchplatform.models import AuditLog, Carrier, Load, User

PASSWORD = "supersecretpw"


def make_user(db_session, username="admin", email="admin@example.com",
              password=PASSWORD, role="admin", driver_id=None):
    """Create a user row directly in the test database."""
    user = User(
        username=username,
        email=email,
        hashed_password=hash_password(password),
        role=role,
        driver_id=driver_id,
    )
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    return user


def token_for(user):
    """Build a token for a user without going through login."""
    return create_access_token({"sub": user.username, "role": user.role})


def auth_headers(token):
    """Build an Authorization header for a token."""
    return {"Authorization": f"Bearer {token}"}


def make_carrier(db_session, mc_number="MC100001"):
    """Create a carrier row directly in the test database."""
    carrier = Carrier(
        name="Test Carrier", mc_number=mc_number, lanes="CHI to STL",
        capacity_trucks=10, rate_per_mile=2.5,
    )
    db_session.add(carrier)
    db_session.commit()
    db_session.refresh(carrier)
    return carrier


def payload(**overrides):
    """Build a valid load create body, with optional overrides."""
    body = {
        "origin": "Chicago, IL",
        "destination": "St Louis, MO",
        "lane": "CHI to STL",
        "weight_lbs": 20000,
        "rate_usd": 1500.0,
    }
    body.update(overrides)
    return body


def create_via_api(client, headers, **overrides):
    """Create a load through the API and return the response."""
    return client.post("/loads", json=payload(**overrides), headers=headers)


def move_to(client, headers, load_id, status):
    """Move a load to a status through the API and return the response."""
    return client.post(
        f"/loads/{load_id}/status", json={"status": status}, headers=headers
    )


def test_public_exports():
    assert loads_module.router is loads_router
    assert loads_module.STATUS_FLOW is STATUS_FLOW
    assert loads_module.create_load is create_load
    assert loads_module.get_load is get_load
    assert loads_module.list_loads is list_loads
    assert loads_module.update_load is update_load
    assert loads_module.change_status is change_status
    assert loads_module.cancel_load is cancel_load


def test_status_flow_shape():
    assert STATUS_FLOW["posted"] == ["assigned", "cancelled"]
    assert STATUS_FLOW["assigned"] == ["picked_up", "cancelled"]
    assert STATUS_FLOW["picked_up"] == ["in_transit"]
    assert STATUS_FLOW["in_transit"] == ["delivered"]
    assert STATUS_FLOW["delivered"] == ["invoiced"]
    assert STATUS_FLOW["invoiced"] == []
    assert STATUS_FLOW["cancelled"] == []


def test_create_load_valid_returns_201(client, db_session):
    dispatcher = make_user(
        db_session, username="disp", email="disp@example.com", role="dispatcher"
    )
    response = create_via_api(client, auth_headers(token_for(dispatcher)))
    assert response.status_code == 201
    body = response.json()
    assert body["reference"] == "LD-000001"
    assert body["status"] == "posted"
    assert body["origin"] == "Chicago, IL"
    assert body["destination"] == "St Louis, MO"
    assert body["lane"] == "CHI to STL"
    assert body["weight_lbs"] == 20000
    assert body["rate_usd"] == 1500.0
    assert body["idempotency_key"] is None
    assert body["created_at"] is not None
    saved = db_session.query(Load).filter_by(reference="LD-000001").one()
    assert saved.status == "posted"
    audit = db_session.query(AuditLog).filter_by(action="load.create").one()
    assert audit.user_id == dispatcher.id
    assert audit.resource == "load"
    assert audit.resource_id == saved.id


def test_create_load_with_explicit_reference(client, db_session):
    dispatcher = make_user(
        db_session, username="disp", email="disp@example.com", role="dispatcher"
    )
    response = create_via_api(
        client, auth_headers(token_for(dispatcher)), reference="LD-CUSTOM-1"
    )
    assert response.status_code == 201
    assert response.json()["reference"] == "LD-CUSTOM-1"


def test_create_load_auto_reference_increments(client, db_session):
    dispatcher = make_user(
        db_session, username="disp", email="disp@example.com", role="dispatcher"
    )
    headers = auth_headers(token_for(dispatcher))
    first = create_via_api(client, headers)
    second = create_via_api(client, headers)
    assert first.json()["reference"] == "LD-000001"
    assert second.json()["reference"] == "LD-000002"


def test_create_load_invalid_weight_returns_422(client, db_session):
    dispatcher = make_user(
        db_session, username="disp", email="disp@example.com", role="dispatcher"
    )
    headers = auth_headers(token_for(dispatcher))
    for bad_weight in (0, -500):
        response = create_via_api(client, headers, weight_lbs=bad_weight)
        assert response.status_code == 422
    assert db_session.query(Load).count() == 0


def test_create_load_invalid_rate_returns_422(client, db_session):
    dispatcher = make_user(
        db_session, username="disp", email="disp@example.com", role="dispatcher"
    )
    response = create_via_api(
        client, auth_headers(token_for(dispatcher)), rate_usd=-1.0
    )
    assert response.status_code == 422
    assert db_session.query(Load).count() == 0


def test_create_load_zero_rate_is_allowed(client, db_session):
    dispatcher = make_user(
        db_session, username="disp", email="disp@example.com", role="dispatcher"
    )
    response = create_via_api(
        client, auth_headers(token_for(dispatcher)), rate_usd=0.0
    )
    assert response.status_code == 201
    assert response.json()["rate_usd"] == 0.0


def test_create_load_missing_field_returns_422(client, db_session):
    dispatcher = make_user(
        db_session, username="disp", email="disp@example.com", role="dispatcher"
    )
    body = payload()
    del body["lane"]
    response = client.post(
        "/loads", json=body, headers=auth_headers(token_for(dispatcher))
    )
    assert response.status_code == 422


def test_create_load_duplicate_idempotency_key_returns_same_load(client, db_session):
    dispatcher = make_user(
        db_session, username="disp", email="disp@example.com", role="dispatcher"
    )
    headers = auth_headers(token_for(dispatcher))
    headers["Idempotency-Key"] = "key-123"
    first = create_via_api(client, headers)
    assert first.status_code == 201
    second = create_via_api(client, headers)
    assert second.status_code == 200
    assert second.json()["id"] == first.json()["id"]
    assert second.json()["reference"] == first.json()["reference"]
    assert db_session.query(Load).count() == 1
    assert db_session.query(AuditLog).filter_by(action="load.create").count() == 1


def test_create_load_different_idempotency_key_creates_new_load(client, db_session):
    dispatcher = make_user(
        db_session, username="disp", email="disp@example.com", role="dispatcher"
    )
    headers = auth_headers(token_for(dispatcher))
    headers["Idempotency-Key"] = "key-1"
    first = create_via_api(client, headers)
    headers["Idempotency-Key"] = "key-2"
    second = create_via_api(client, headers)
    assert first.status_code == 201
    assert second.status_code == 201
    assert first.json()["id"] != second.json()["id"]
    assert db_session.query(Load).count() == 2


def test_list_loads_returns_all_newest_first(client, db_session):
    dispatcher = make_user(
        db_session, username="disp", email="disp@example.com", role="dispatcher"
    )
    headers = auth_headers(token_for(dispatcher))
    for _ in range(3):
        assert create_via_api(client, headers).status_code == 201
    response = client.get("/loads", headers=headers)
    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 3
    assert body["limit"] == 100
    assert body["offset"] == 0
    refs = [item["reference"] for item in body["loads"]]
    assert refs == ["LD-000003", "LD-000002", "LD-000001"]


def test_list_loads_pagination(client, db_session):
    dispatcher = make_user(
        db_session, username="disp", email="disp@example.com", role="dispatcher"
    )
    headers = auth_headers(token_for(dispatcher))
    for _ in range(5):
        assert create_via_api(client, headers).status_code == 201
    page = client.get("/loads?limit=2&offset=0", headers=headers).json()
    assert page["total"] == 5
    assert len(page["loads"]) == 2
    assert page["loads"][0]["reference"] == "LD-000005"
    page2 = client.get("/loads?limit=2&offset=2", headers=headers).json()
    assert len(page2["loads"]) == 2
    assert page2["loads"][0]["reference"] == "LD-000003"
    page3 = client.get("/loads?limit=2&offset=4", headers=headers).json()
    assert len(page3["loads"]) == 1


def test_list_loads_filter_by_status(client, db_session):
    dispatcher = make_user(
        db_session, username="disp", email="disp@example.com", role="dispatcher"
    )
    headers = auth_headers(token_for(dispatcher))
    first = create_via_api(client, headers).json()
    create_via_api(client, headers)
    assert move_to(client, headers, first["id"], "cancelled").status_code == 200
    body = client.get("/loads?status=cancelled", headers=headers).json()
    assert body["total"] == 1
    assert body["loads"][0]["id"] == first["id"]
    body = client.get("/loads?status=posted", headers=headers).json()
    assert body["total"] == 1


def test_list_loads_filter_by_lane(client, db_session):
    dispatcher = make_user(
        db_session, username="disp", email="disp@example.com", role="dispatcher"
    )
    headers = auth_headers(token_for(dispatcher))
    create_via_api(client, headers, lane="CHI to STL")
    create_via_api(client, headers, lane="DAL to HOU")
    body = client.get("/loads?lane=DAL%20to%20HOU", headers=headers).json()
    assert body["total"] == 1
    assert body["loads"][0]["lane"] == "DAL to HOU"


def test_list_loads_filter_by_carrier(client, db_session):
    dispatcher = make_user(
        db_session, username="disp", email="disp@example.com", role="dispatcher"
    )
    carrier = make_carrier(db_session)
    headers = auth_headers(token_for(dispatcher))
    first = create_via_api(client, headers).json()
    create_via_api(client, headers)
    saved = db_session.query(Load).filter_by(id=first["id"]).one()
    saved.carrier_id = carrier.id
    db_session.commit()
    body = client.get(f"/loads?carrier_id={carrier.id}", headers=headers).json()
    assert body["total"] == 1
    assert body["loads"][0]["id"] == first["id"]


def test_get_load_returns_load(client, db_session):
    dispatcher = make_user(
        db_session, username="disp", email="disp@example.com", role="dispatcher"
    )
    created = create_via_api(
        client, auth_headers(token_for(dispatcher))
    ).json()
    response = client.get(
        f"/loads/{created['id']}", headers=auth_headers(token_for(dispatcher))
    )
    assert response.status_code == 200
    assert response.json()["reference"] == "LD-000001"


def test_get_load_missing_returns_404(client, db_session):
    dispatcher = make_user(
        db_session, username="disp", email="disp@example.com", role="dispatcher"
    )
    response = client.get("/loads/999", headers=auth_headers(token_for(dispatcher)))
    assert response.status_code == 404
    assert response.json()["detail"] == "Load not found"


def test_create_load_duplicate_reference_returns_422(client, db_session):
    dispatcher = make_user(
        db_session, username="disp", email="disp@example.com", role="dispatcher"
    )
    headers = auth_headers(token_for(dispatcher))
    assert create_via_api(client, headers, reference="LD-DUP-1").status_code == 201
    response = create_via_api(client, headers, reference="LD-DUP-1")
    assert response.status_code == 422
    assert "already exists" in response.json()["detail"]
    assert db_session.query(Load).count() == 1


def test_update_load_pickup_at(client, db_session):
    dispatcher = make_user(
        db_session, username="disp", email="disp@example.com", role="dispatcher"
    )
    headers = auth_headers(token_for(dispatcher))
    created = create_via_api(client, headers).json()
    response = client.patch(
        f"/loads/{created['id']}",
        json={"pickup_at": "2026-12-05T09:00:00"},
        headers=headers,
    )
    assert response.status_code == 200
    assert response.json()["pickup_at"] == "2026-12-05T09:00:00"


def test_service_auto_reference_skips_taken_number(db_session):
    create_load(db_session, payload(reference="LD-000002"))
    load = create_load(db_session, payload())
    assert load.reference == "LD-000003"


def test_update_load_while_posted(client, db_session):
    dispatcher = make_user(
        db_session, username="disp", email="disp@example.com", role="dispatcher"
    )
    headers = auth_headers(token_for(dispatcher))
    created = create_via_api(client, headers).json()
    response = client.patch(
        f"/loads/{created['id']}",
        json={"origin": "Joliet, IL", "weight_lbs": 30000, "rate_usd": 1800.0},
        headers=headers,
    )
    assert response.status_code == 200
    body = response.json()
    assert body["origin"] == "Joliet, IL"
    assert body["weight_lbs"] == 30000
    assert body["rate_usd"] == 1800.0
    assert body["destination"] == "St Louis, MO"
    audit = db_session.query(AuditLog).filter_by(action="load.update").one()
    assert audit.user_id == dispatcher.id
    assert audit.resource_id == created["id"]


def test_update_load_while_assigned_is_allowed(client, db_session):
    dispatcher = make_user(
        db_session, username="disp", email="disp@example.com", role="dispatcher"
    )
    headers = auth_headers(token_for(dispatcher))
    created = create_via_api(client, headers).json()
    assert move_to(client, headers, created["id"], "assigned").status_code == 200
    response = client.patch(
        f"/loads/{created['id']}", json={"destination": "Memphis, TN"}, headers=headers
    )
    assert response.status_code == 200
    assert response.json()["destination"] == "Memphis, TN"


def test_update_load_while_in_transit_returns_422(client, db_session):
    dispatcher = make_user(
        db_session, username="disp", email="disp@example.com", role="dispatcher"
    )
    headers = auth_headers(token_for(dispatcher))
    created = create_via_api(client, headers).json()
    for status in ("assigned", "picked_up", "in_transit"):
        assert move_to(client, headers, created["id"], status).status_code == 200
    response = client.patch(
        f"/loads/{created['id']}", json={"origin": "Joliet, IL"}, headers=headers
    )
    assert response.status_code == 422
    assert "in_transit" in response.json()["detail"]


def test_update_load_invalid_weight_returns_422(client, db_session):
    dispatcher = make_user(
        db_session, username="disp", email="disp@example.com", role="dispatcher"
    )
    headers = auth_headers(token_for(dispatcher))
    created = create_via_api(client, headers).json()
    response = client.patch(
        f"/loads/{created['id']}", json={"weight_lbs": 0}, headers=headers
    )
    assert response.status_code == 422


def test_update_load_missing_returns_404(client, db_session):
    dispatcher = make_user(
        db_session, username="disp", email="disp@example.com", role="dispatcher"
    )
    response = client.patch(
        "/loads/999",
        json={"origin": "Joliet, IL"},
        headers=auth_headers(token_for(dispatcher)),
    )
    assert response.status_code == 404


def test_cancel_load_from_posted(client, db_session):
    dispatcher = make_user(
        db_session, username="disp", email="disp@example.com", role="dispatcher"
    )
    headers = auth_headers(token_for(dispatcher))
    created = create_via_api(client, headers).json()
    response = client.post(f"/loads/{created['id']}/cancel", headers=headers)
    assert response.status_code == 200
    assert response.json()["status"] == "cancelled"
    audit = db_session.query(AuditLog).filter_by(action="load.cancel").one()
    assert audit.user_id == dispatcher.id
    assert audit.resource_id == created["id"]
    assert db_session.query(AuditLog).filter_by(action="load.status").count() == 1


def test_cancel_load_from_assigned(client, db_session):
    dispatcher = make_user(
        db_session, username="disp", email="disp@example.com", role="dispatcher"
    )
    headers = auth_headers(token_for(dispatcher))
    created = create_via_api(client, headers).json()
    assert move_to(client, headers, created["id"], "assigned").status_code == 200
    response = client.post(f"/loads/{created['id']}/cancel", headers=headers)
    assert response.status_code == 200
    assert response.json()["status"] == "cancelled"


def test_cancel_delivered_load_returns_422(client, db_session):
    dispatcher = make_user(
        db_session, username="disp", email="disp@example.com", role="dispatcher"
    )
    headers = auth_headers(token_for(dispatcher))
    created = create_via_api(client, headers).json()
    for status in ("assigned", "picked_up", "in_transit", "delivered"):
        assert move_to(client, headers, created["id"], status).status_code == 200
    response = client.post(f"/loads/{created['id']}/cancel", headers=headers)
    assert response.status_code == 422


def test_cancel_missing_load_returns_404(client, db_session):
    dispatcher = make_user(
        db_session, username="disp", email="disp@example.com", role="dispatcher"
    )
    response = client.post(
        "/loads/999/cancel", headers=auth_headers(token_for(dispatcher))
    )
    assert response.status_code == 404


def test_status_full_legal_chain(client, db_session):
    dispatcher = make_user(
        db_session, username="disp", email="disp@example.com", role="dispatcher"
    )
    headers = auth_headers(token_for(dispatcher))
    created = create_via_api(client, headers).json()
    load_id = created["id"]
    for status in ("assigned", "picked_up", "in_transit", "delivered", "invoiced"):
        response = move_to(client, headers, load_id, status)
        assert response.status_code == 200, status
        assert response.json()["status"] == status
    body = client.get(f"/loads/{load_id}", headers=headers).json()
    assert body["pickup_at"] is not None
    assert body["delivery_at"] is not None
    audits = (
        db_session.query(AuditLog).filter_by(action="load.status").all()
    )
    assert len(audits) == 5
    assert audits[0].user_id == dispatcher.id


def test_status_illegal_transitions_return_422(client, db_session):
    dispatcher = make_user(
        db_session, username="disp", email="disp@example.com", role="dispatcher"
    )
    headers = auth_headers(token_for(dispatcher))
    created = create_via_api(client, headers).json()
    load_id = created["id"]
    for bad in ("picked_up", "in_transit", "delivered", "invoiced"):
        response = move_to(client, headers, load_id, bad)
        assert response.status_code == 422, bad
        assert "not allowed" in response.json()["detail"]
    assert move_to(client, headers, load_id, "assigned").status_code == 200
    response = move_to(client, headers, load_id, "delivered")
    assert response.status_code == 422
    assert move_to(client, headers, load_id, "cancelled").status_code == 200
    response = move_to(client, headers, load_id, "assigned")
    assert response.status_code == 422


def test_status_unknown_status_returns_422(client, db_session):
    dispatcher = make_user(
        db_session, username="disp", email="disp@example.com", role="dispatcher"
    )
    headers = auth_headers(token_for(dispatcher))
    created = create_via_api(client, headers).json()
    response = move_to(client, headers, created["id"], "flying")
    assert response.status_code == 422


def test_status_missing_load_returns_404(client, db_session):
    dispatcher = make_user(
        db_session, username="disp", email="disp@example.com", role="dispatcher"
    )
    response = move_to(
        client, auth_headers(token_for(dispatcher)), 999, "assigned"
    )
    assert response.status_code == 404


def test_admin_can_create_and_list_loads(client, db_session):
    admin = make_user(db_session)
    headers = auth_headers(token_for(admin))
    assert create_via_api(client, headers).status_code == 201
    assert client.get("/loads", headers=headers).status_code == 200


def test_driver_cannot_create_list_or_update_loads(client, db_session):
    driver = make_user(
        db_session, username="drv", email="drv@example.com", role="driver"
    )
    headers = auth_headers(token_for(driver))
    assert create_via_api(client, headers).status_code == 403
    assert client.get("/loads", headers=headers).status_code == 403
    assert client.get("/loads/1", headers=headers).status_code == 403
    assert client.patch(
        "/loads/1", json={"origin": "Joliet, IL"}, headers=headers
    ).status_code == 403


def test_loads_unauthenticated_returns_401(client, db_session):
    assert client.get("/loads").status_code == 401
    assert create_via_api(client, {}).status_code == 401


def test_service_create_validates_weight_and_rate(db_session):
    with pytest.raises(ValueError, match="Weight must be greater than zero"):
        create_load(db_session, payload(weight_lbs=0))
    with pytest.raises(ValueError, match="Rate must be zero or more"):
        create_load(db_session, payload(rate_usd=-5.0))


def test_service_create_duplicate_reference_raises(db_session):
    create_load(db_session, payload(reference="LD-DUP-1"))
    with pytest.raises(ValueError, match="Reference already exists"):
        create_load(db_session, payload(reference="LD-DUP-1"))


def test_service_create_idempotent_by_key(db_session):
    first = create_load(db_session, payload(), idempotency_key="svc-key")
    second = create_load(db_session, payload(), idempotency_key="svc-key")
    assert second.id == first.id
    assert db_session.query(Load).count() == 1


def test_service_get_load_missing_returns_none(db_session):
    assert get_load(db_session, 999) is None


def test_service_list_loads_filters_and_total(db_session):
    create_load(db_session, payload(lane="CHI to STL"))
    create_load(db_session, payload(lane="DAL to HOU"))
    rows, total = list_loads(db_session, lane="DAL to HOU")
    assert total == 1
    assert rows[0].lane == "DAL to HOU"
    rows, total = list_loads(db_session, limit=1, offset=1)
    assert total == 2
    assert len(rows) == 1


def test_service_update_missing_raises_lookup(db_session):
    with pytest.raises(LookupError, match="Load not found"):
        update_load(db_session, 999, {"origin": "Joliet, IL"})


def test_service_update_bad_weight_raises(db_session):
    load = create_load(db_session, payload())
    with pytest.raises(ValueError, match="Weight must be greater than zero"):
        update_load(db_session, load.id, {"weight_lbs": -1})
    with pytest.raises(ValueError, match="Rate must be zero or more"):
        update_load(db_session, load.id, {"rate_usd": -1.0})


def test_service_change_status_missing_raises_lookup(db_session):
    with pytest.raises(LookupError, match="Load not found"):
        change_status(db_session, 999, "assigned")


def test_service_change_status_unknown_raises(db_session):
    load = create_load(db_session, payload())
    with pytest.raises(ValueError, match="Unknown status"):
        change_status(db_session, load.id, "flying")


def test_service_cancel_load(db_session):
    load = create_load(db_session, payload())
    cancelled = cancel_load(db_session, load.id)
    assert cancelled.status == "cancelled"
    audit = db_session.query(AuditLog).filter_by(action="load.status").one()
    assert audit.resource_id == load.id
