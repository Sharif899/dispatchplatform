"""Driver tests: my loads, accept, status updates, POD upload, RBAC, audit."""

from pathlib import Path

import pytest

import dispatchplatform.drivers as drivers_module
from dispatchplatform.auth import create_access_token, hash_password
from dispatchplatform.config import get_settings
from dispatchplatform.drivers import router as drivers_router
from dispatchplatform.drivers.service import (
    accept_load,
    get_my_loads,
    update_my_load_status,
    upload_pod,
)
from dispatchplatform.loads.service import create_load
from dispatchplatform.models import (
    Assignment,
    AuditLog,
    Carrier,
    Driver,
    Load,
    ProofOfDelivery,
    User,
)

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


def make_driver_record(db_session, carrier, name="Dan Driver", phone="555-0100"):
    """Create a Driver row directly in the test database."""
    driver = Driver(name=name, phone=phone, carrier_id=carrier.id)
    db_session.add(driver)
    db_session.commit()
    db_session.refresh(driver)
    return driver


def make_driver_user(db_session, driver, username="drv", email="drv@example.com"):
    """Create a driver role user linked to a Driver record."""
    return make_user(
        db_session, username=username, email=email, role="driver",
        driver_id=driver.id,
    )


def make_load(db_session, **overrides):
    """Create a load through the service and return it."""
    data = {
        "origin": "Chicago, IL",
        "destination": "St Louis, MO",
        "lane": "CHI to STL",
        "weight_lbs": 20000,
        "rate_usd": 1500.0,
    }
    data.update(overrides)
    return create_load(db_session, data)


def assign_load(db_session, load, driver, carrier, status="assigned"):
    """Assign a load to a driver, with an Assignment row, in the given status."""
    load.driver_id = driver.id
    load.carrier_id = carrier.id
    load.status = status
    db_session.add(Assignment(
        load_id=load.id,
        carrier_id=carrier.id,
        driver_id=driver.id,
        matched_by="manual",
        match_score=0.9,
    ))
    db_session.commit()
    db_session.refresh(load)
    return load


def setup_driver(db_session, username="drv", email="drv@example.com"):
    """Create a carrier, a driver record and a linked driver user."""
    carrier = make_carrier(db_session)
    driver = make_driver_record(db_session, carrier)
    user = make_driver_user(db_session, driver, username, email)
    return carrier, driver, user


def setup_pod_dir(monkeypatch, tmp_path):
    """Point the pod directory at a temp dir and return its path."""
    pod_dir = tmp_path / "pod"
    monkeypatch.setattr(get_settings(), "pod_dir", str(pod_dir))
    return pod_dir


def pod_files(filename="pod.jpg", content=b"fake image bytes"):
    """Build a multipart files payload for a POD upload."""
    return {"file": (filename, content, "image/jpeg")}


def pod_data(signed_by="Jane Receiver", note="Left at dock"):
    """Build the form fields for a POD upload."""
    return {"signed_by": signed_by, "note": note}


def test_public_exports():
    assert drivers_module.router is drivers_router
    assert drivers_module.accept_load is accept_load
    assert drivers_module.get_my_loads is get_my_loads
    assert drivers_module.update_my_load_status is update_my_load_status
    assert drivers_module.upload_pod is upload_pod


def test_my_loads_returns_only_mine(client, db_session):
    carrier, driver, user = setup_driver(db_session)
    other_carrier = make_carrier(db_session, mc_number="MC100002")
    other_driver = make_driver_record(
        db_session, other_carrier, name="Ollie Other", phone="555-0200"
    )
    mine = make_load(db_session)
    assign_load(db_session, mine, driver, carrier)
    theirs = make_load(db_session)
    assign_load(db_session, theirs, other_driver, other_carrier)
    unassigned = make_load(db_session)
    headers = auth_headers(token_for(user))
    response = client.get("/drivers/me/loads", headers=headers)
    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 1
    assert len(body["loads"]) == 1
    assert body["loads"][0]["id"] == mine.id
    assert body["loads"][0]["reference"] == mine.reference


def test_my_loads_empty_when_none_assigned(client, db_session):
    _, _, user = setup_driver(db_session)
    body = client.get(
        "/drivers/me/loads", headers=auth_headers(token_for(user))
    ).json()
    assert body["total"] == 0
    assert body["loads"] == []


def test_my_loads_status_filter_and_pagination(client, db_session):
    carrier, driver, user = setup_driver(db_session)
    headers = auth_headers(token_for(user))
    first = make_load(db_session)
    assign_load(db_session, first, driver, carrier, status="assigned")
    second = make_load(db_session)
    assign_load(db_session, second, driver, carrier, status="picked_up")
    third = make_load(db_session)
    assign_load(db_session, third, driver, carrier, status="assigned")
    body = client.get("/drivers/me/loads?status=assigned", headers=headers).json()
    assert body["total"] == 2
    page = client.get("/drivers/me/loads?limit=1&offset=1", headers=headers).json()
    assert page["total"] == 3
    assert len(page["loads"]) == 1


def test_my_loads_unlinked_driver_returns_403(client, db_session):
    user = make_user(
        db_session, username="drv", email="drv@example.com", role="driver"
    )
    response = client.get(
        "/drivers/me/loads", headers=auth_headers(token_for(user))
    )
    assert response.status_code == 403
    assert "not linked" in response.json()["detail"]


def test_my_loads_unauthenticated_returns_401(client, db_session):
    assert client.get("/drivers/me/loads").status_code == 401


def test_accept_assigned_load(client, db_session):
    carrier, driver, user = setup_driver(db_session)
    load = make_load(db_session)
    assign_load(db_session, load, driver, carrier)
    response = client.post(
        f"/drivers/me/loads/{load.id}/accept",
        headers=auth_headers(token_for(user)),
    )
    assert response.status_code == 200
    assert response.json()["status"] == "assigned"
    assignment = (
        db_session.query(Assignment)
        .filter_by(load_id=load.id, driver_id=driver.id)
        .one()
    )
    assert assignment.accepted_at is not None
    audit = db_session.query(AuditLog).filter_by(action="driver.accept").one()
    assert audit.user_id == user.id
    assert audit.resource_id == load.id


def test_accept_load_not_mine_returns_403(client, db_session):
    carrier, driver, user = setup_driver(db_session)
    other_carrier = make_carrier(db_session, mc_number="MC100002")
    other_driver = make_driver_record(
        db_session, other_carrier, name="Ollie Other", phone="555-0200"
    )
    load = make_load(db_session)
    assign_load(db_session, load, other_driver, other_carrier)
    response = client.post(
        f"/drivers/me/loads/{load.id}/accept",
        headers=auth_headers(token_for(user)),
    )
    assert response.status_code == 403


def test_accept_unassigned_load_returns_403(client, db_session):
    _, _, user = setup_driver(db_session)
    load = make_load(db_session)
    response = client.post(
        f"/drivers/me/loads/{load.id}/accept",
        headers=auth_headers(token_for(user)),
    )
    assert response.status_code == 403


def test_accept_missing_load_returns_404(client, db_session):
    _, _, user = setup_driver(db_session)
    response = client.post(
        "/drivers/me/loads/999/accept", headers=auth_headers(token_for(user))
    )
    assert response.status_code == 404


def test_accept_already_picked_up_returns_422(client, db_session):
    carrier, driver, user = setup_driver(db_session)
    load = make_load(db_session)
    assign_load(db_session, load, driver, carrier, status="picked_up")
    response = client.post(
        f"/drivers/me/loads/{load.id}/accept",
        headers=auth_headers(token_for(user)),
    )
    assert response.status_code == 422
    assert "assigned" in response.json()["detail"]


def test_driver_status_legal_chain(client, db_session):
    carrier, driver, user = setup_driver(db_session)
    headers = auth_headers(token_for(user))
    load = make_load(db_session)
    assign_load(db_session, load, driver, carrier, status="assigned")
    for status in ("picked_up", "in_transit", "delivered"):
        response = client.post(
            f"/drivers/me/loads/{load.id}/status",
            json={"status": status},
            headers=headers,
        )
        assert response.status_code == 200, status
        assert response.json()["status"] == status
    body = response.json()
    assert body["pickup_at"] is not None
    assert body["delivery_at"] is not None
    audits = db_session.query(AuditLog).filter_by(action="driver.status").all()
    assert len(audits) == 3
    assert audits[0].user_id == user.id


def test_driver_status_illegal_transition_returns_422(client, db_session):
    carrier, driver, user = setup_driver(db_session)
    headers = auth_headers(token_for(user))
    load = make_load(db_session)
    assign_load(db_session, load, driver, carrier, status="assigned")
    response = client.post(
        f"/drivers/me/loads/{load.id}/status",
        json={"status": "delivered"},
        headers=headers,
    )
    assert response.status_code == 422
    assert "not allowed" in response.json()["detail"]
    response = client.post(
        f"/drivers/me/loads/{load.id}/status",
        json={"status": "in_transit"},
        headers=headers,
    )
    assert response.status_code == 422


def test_driver_status_invalid_value_returns_422(client, db_session):
    carrier, driver, user = setup_driver(db_session)
    load = make_load(db_session)
    assign_load(db_session, load, driver, carrier, status="assigned")
    response = client.post(
        f"/drivers/me/loads/{load.id}/status",
        json={"status": "cancelled"},
        headers=auth_headers(token_for(user)),
    )
    assert response.status_code == 422


def test_driver_status_not_mine_returns_403(client, db_session):
    carrier, driver, user = setup_driver(db_session)
    other_carrier = make_carrier(db_session, mc_number="MC100002")
    other_driver = make_driver_record(
        db_session, other_carrier, name="Ollie Other", phone="555-0200"
    )
    load = make_load(db_session)
    assign_load(db_session, load, other_driver, other_carrier, status="assigned")
    response = client.post(
        f"/drivers/me/loads/{load.id}/status",
        json={"status": "picked_up"},
        headers=auth_headers(token_for(user)),
    )
    assert response.status_code == 403


def test_driver_status_missing_load_returns_404(client, db_session):
    _, _, user = setup_driver(db_session)
    response = client.post(
        "/drivers/me/loads/999/status",
        json={"status": "picked_up"},
        headers=auth_headers(token_for(user)),
    )
    assert response.status_code == 404


def test_pod_upload_in_transit_delivers_load(client, db_session, monkeypatch, tmp_path):
    pod_dir = setup_pod_dir(monkeypatch, tmp_path)
    carrier, driver, user = setup_driver(db_session)
    load = make_load(db_session)
    assign_load(db_session, load, driver, carrier, status="in_transit")
    response = client.post(
        f"/drivers/me/loads/{load.id}/pod",
        files=pod_files(),
        data=pod_data(),
        headers=auth_headers(token_for(user)),
    )
    assert response.status_code == 201
    body = response.json()
    assert body["load_id"] == load.id
    assert body["driver_id"] == driver.id
    assert body["signed_by"] == "Jane Receiver"
    assert body["note"] == "Left at dock"
    assert body["delivered_at"] is not None
    saved_path = Path(body["file_path"])
    assert saved_path.parent == pod_dir
    assert saved_path.exists()
    assert saved_path.read_bytes() == b"fake image bytes"
    assert load.reference in saved_path.name
    saved_load = db_session.query(Load).filter_by(id=load.id).one()
    assert saved_load.status == "delivered"
    assert saved_load.delivery_at is not None
    pod = db_session.query(ProofOfDelivery).filter_by(load_id=load.id).one()
    assert pod.signed_by == "Jane Receiver"
    assert pod.file_path == str(saved_path)
    audit = db_session.query(AuditLog).filter_by(action="driver.pod").one()
    assert audit.user_id == user.id
    assert audit.resource_id == load.id


def test_pod_upload_already_delivered_load(client, db_session, monkeypatch, tmp_path):
    setup_pod_dir(monkeypatch, tmp_path)
    carrier, driver, user = setup_driver(db_session)
    load = make_load(db_session)
    assign_load(db_session, load, driver, carrier, status="delivered")
    response = client.post(
        f"/drivers/me/loads/{load.id}/pod",
        files=pod_files(),
        data=pod_data(),
        headers=auth_headers(token_for(user)),
    )
    assert response.status_code == 201
    saved_load = db_session.query(Load).filter_by(id=load.id).one()
    assert saved_load.status == "delivered"


def test_pod_upload_missing_file_returns_422(client, db_session, monkeypatch, tmp_path):
    setup_pod_dir(monkeypatch, tmp_path)
    carrier, driver, user = setup_driver(db_session)
    load = make_load(db_session)
    assign_load(db_session, load, driver, carrier, status="in_transit")
    response = client.post(
        f"/drivers/me/loads/{load.id}/pod",
        data=pod_data(),
        headers=auth_headers(token_for(user)),
    )
    assert response.status_code == 422
    assert db_session.query(ProofOfDelivery).count() == 0


def test_pod_upload_empty_file_returns_422(client, db_session, monkeypatch, tmp_path):
    setup_pod_dir(monkeypatch, tmp_path)
    carrier, driver, user = setup_driver(db_session)
    load = make_load(db_session)
    assign_load(db_session, load, driver, carrier, status="in_transit")
    response = client.post(
        f"/drivers/me/loads/{load.id}/pod",
        files=pod_files(content=b""),
        data=pod_data(),
        headers=auth_headers(token_for(user)),
    )
    assert response.status_code == 422


def test_pod_upload_wrong_status_returns_422(client, db_session, monkeypatch, tmp_path):
    setup_pod_dir(monkeypatch, tmp_path)
    carrier, driver, user = setup_driver(db_session)
    load = make_load(db_session)
    assign_load(db_session, load, driver, carrier, status="assigned")
    response = client.post(
        f"/drivers/me/loads/{load.id}/pod",
        files=pod_files(),
        data=pod_data(),
        headers=auth_headers(token_for(user)),
    )
    assert response.status_code == 422
    assert db_session.query(ProofOfDelivery).count() == 0


def test_pod_upload_not_mine_returns_403(client, db_session, monkeypatch, tmp_path):
    setup_pod_dir(monkeypatch, tmp_path)
    carrier, driver, user = setup_driver(db_session)
    other_carrier = make_carrier(db_session, mc_number="MC100002")
    other_driver = make_driver_record(
        db_session, other_carrier, name="Ollie Other", phone="555-0200"
    )
    load = make_load(db_session)
    assign_load(db_session, load, other_driver, other_carrier, status="in_transit")
    response = client.post(
        f"/drivers/me/loads/{load.id}/pod",
        files=pod_files(),
        data=pod_data(),
        headers=auth_headers(token_for(user)),
    )
    assert response.status_code == 403
    assert db_session.query(ProofOfDelivery).count() == 0


def test_pod_upload_missing_load_returns_404(client, db_session, monkeypatch, tmp_path):
    setup_pod_dir(monkeypatch, tmp_path)
    _, _, user = setup_driver(db_session)
    response = client.post(
        "/drivers/me/loads/999/pod",
        files=pod_files(),
        data=pod_data(),
        headers=auth_headers(token_for(user)),
    )
    assert response.status_code == 404


def test_pod_upload_missing_signer_returns_422(client, db_session, monkeypatch, tmp_path):
    setup_pod_dir(monkeypatch, tmp_path)
    carrier, driver, user = setup_driver(db_session)
    load = make_load(db_session)
    assign_load(db_session, load, driver, carrier, status="in_transit")
    response = client.post(
        f"/drivers/me/loads/{load.id}/pod",
        files=pod_files(),
        data={"note": "Left at dock"},
        headers=auth_headers(token_for(user)),
    )
    assert response.status_code == 422


def test_pod_upload_strips_path_traversal(client, db_session, monkeypatch, tmp_path):
    pod_dir = setup_pod_dir(monkeypatch, tmp_path)
    carrier, driver, user = setup_driver(db_session)
    load = make_load(db_session)
    assign_load(db_session, load, driver, carrier, status="in_transit")
    response = client.post(
        f"/drivers/me/loads/{load.id}/pod",
        files=pod_files(filename="../../evil.txt"),
        data=pod_data(),
        headers=auth_headers(token_for(user)),
    )
    assert response.status_code == 201
    saved_path = Path(response.json()["file_path"])
    assert saved_path.parent == pod_dir
    assert saved_path.resolve().parent == pod_dir.resolve()
    assert (tmp_path / "evil.txt").exists() is False


def test_dispatcher_cannot_use_driver_endpoints(client, db_session):
    dispatcher = make_user(
        db_session, username="disp", email="disp@example.com", role="dispatcher"
    )
    headers = auth_headers(token_for(dispatcher))
    assert client.get("/drivers/me/loads", headers=headers).status_code == 403
    assert client.post("/drivers/me/loads/1/accept", headers=headers).status_code == 403
    assert client.post(
        "/drivers/me/loads/1/status", json={"status": "picked_up"}, headers=headers
    ).status_code == 403


def test_driver_cannot_create_loads(client, db_session):
    _, _, user = setup_driver(db_session)
    response = client.post(
        "/loads",
        json={
            "origin": "Chicago, IL",
            "destination": "St Louis, MO",
            "lane": "CHI to STL",
            "weight_lbs": 20000,
            "rate_usd": 1500.0,
        },
        headers=auth_headers(token_for(user)),
    )
    assert response.status_code == 403


def test_pod_upload_blank_signer_returns_422(client, db_session, monkeypatch, tmp_path):
    setup_pod_dir(monkeypatch, tmp_path)
    carrier, driver, user = setup_driver(db_session)
    load = make_load(db_session)
    assign_load(db_session, load, driver, carrier, status="in_transit")
    response = client.post(
        f"/drivers/me/loads/{load.id}/pod",
        files=pod_files(),
        data={"signed_by": "   ", "note": "Left at dock"},
        headers=auth_headers(token_for(user)),
    )
    assert response.status_code == 422
    assert db_session.query(ProofOfDelivery).count() == 0


def test_service_get_my_loads_missing_driver_record_raises(db_session):
    user = make_user(
        db_session, username="drv", email="drv@example.com", role="driver",
        driver_id=999,
    )
    with pytest.raises(PermissionError, match="not linked"):
        get_my_loads(db_session, user)


def test_service_get_my_loads_unlinked_raises(db_session):
    user = make_user(
        db_session, username="drv", email="drv@example.com", role="driver"
    )
    with pytest.raises(PermissionError, match="not linked"):
        get_my_loads(db_session, user)


def test_service_accept_without_assignment_raises_lookup(db_session):
    carrier, driver, user = setup_driver(db_session)
    load = make_load(db_session)
    load.driver_id = driver.id
    load.status = "assigned"
    db_session.commit()
    with pytest.raises(LookupError, match="Assignment not found"):
        accept_load(db_session, user, load.id)


def test_service_accept_unassigned_raises_permission(db_session):
    _, _, user = setup_driver(db_session)
    load = make_load(db_session)
    with pytest.raises(PermissionError, match="not assigned"):
        accept_load(db_session, user, load.id)


def test_service_status_bad_value_raises(db_session):
    carrier, driver, user = setup_driver(db_session)
    load = make_load(db_session)
    assign_load(db_session, load, driver, carrier, status="assigned")
    with pytest.raises(ValueError, match="Driver status must be"):
        update_my_load_status(db_session, user, load.id, "cancelled")


def test_service_status_illegal_transition_raises(db_session):
    carrier, driver, user = setup_driver(db_session)
    load = make_load(db_session)
    assign_load(db_session, load, driver, carrier, status="assigned")
    with pytest.raises(ValueError, match="not allowed"):
        update_my_load_status(db_session, user, load.id, "delivered")


def test_service_pod_wrong_status_raises(db_session, monkeypatch, tmp_path):
    setup_pod_dir(monkeypatch, tmp_path)
    carrier, driver, user = setup_driver(db_session)
    load = make_load(db_session)
    assign_load(db_session, load, driver, carrier, status="picked_up")
    with pytest.raises(ValueError, match="in transit or delivered"):
        upload_pod(db_session, user, load.id, b"bytes", "pod.jpg", "Jane Receiver")


def test_service_pod_empty_file_raises(db_session, monkeypatch, tmp_path):
    setup_pod_dir(monkeypatch, tmp_path)
    carrier, driver, user = setup_driver(db_session)
    load = make_load(db_session)
    assign_load(db_session, load, driver, carrier, status="in_transit")
    with pytest.raises(ValueError, match="file is empty"):
        upload_pod(db_session, user, load.id, b"", "pod.jpg", "Jane Receiver")


def test_service_pod_unlinked_driver_raises(db_session, monkeypatch, tmp_path):
    setup_pod_dir(monkeypatch, tmp_path)
    user = make_user(
        db_session, username="drv", email="drv@example.com", role="driver"
    )
    load = make_load(db_session)
    with pytest.raises(PermissionError, match="not linked"):
        upload_pod(db_session, user, load.id, b"bytes", "pod.jpg", "Jane Receiver")
