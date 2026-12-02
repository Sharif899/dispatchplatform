"""Dashboard tests: page, summary, map, load board, RBAC, measurement."""

import time
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import dispatchplatform.dashboard as dashboard_module
from dispatchplatform.app import create_app
from dispatchplatform.auth import create_access_token, hash_password
from dispatchplatform.dashboard import service as dashboard_service
from dispatchplatform.dashboard.router import router as dashboard_router
from dispatchplatform.dashboard.service import (
    get_load_board,
    get_map_data,
    get_summary,
)
from dispatchplatform.db import get_session
from dispatchplatform.gps.simulator import HUBS, generate_fleet
from dispatchplatform.loads.service import create_load
from dispatchplatform.models import (
    Assignment,
    AuditLog,
    Base,
    Carrier,
    Driver,
    Hub,
    Load,
    Truck,
    User,
)

PASSWORD = "supersecretpw"
HASHED = hash_password(PASSWORD)


@pytest.fixture()
def client(db_session):
    """Provide a TestClient with the dashboard router mounted."""
    app = create_app()
    if not any(
        getattr(route, "path", "").startswith("/dashboard")
        for route in app.routes
    ):
        app.include_router(dashboard_router)

    def override_get_session():
        try:
            yield db_session
        finally:
            pass

    app.dependency_overrides[get_session] = override_get_session
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


def make_user(db_session, username="disp", email="disp@example.com", role="dispatcher"):
    """Create a user row directly, reusing one precomputed hash."""
    user = User(
        username=username,
        email=email,
        hashed_password=HASHED,
        role=role,
        is_active=True,
    )
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    return user


def auth_headers(user):
    """Build an Authorization header for a user."""
    token = create_access_token({"sub": user.username, "role": user.role})
    return {"Authorization": f"Bearer {token}"}


def make_carrier(db_session, name="Carrier 01", mc="MC-100001"):
    """Create one carrier directly in the test database."""
    carrier = Carrier(
        name=name,
        mc_number=mc,
        lanes='["CHI-JOL"]',
        equipment='["dry_van"]',
        capacity_trucks=200,
        rate_per_mile=2.50,
        compliance_status="compliant",
        active=True,
    )
    db_session.add(carrier)
    db_session.commit()
    db_session.refresh(carrier)
    return carrier


def make_driver(db_session, carrier, name="James Carter", truck_id=None):
    """Create one driver directly in the test database."""
    driver = Driver(
        name=name,
        phone="+13125551000",
        carrier_id=carrier.id,
        truck_id=truck_id,
        status="available",
    )
    db_session.add(driver)
    db_session.commit()
    db_session.refresh(driver)
    return driver


def make_load(db_session, reference, status="posted", carrier=None, driver=None):
    """Create one load with the given status, carrier and driver."""
    load = Load(
        reference=reference,
        origin="Chicago",
        destination="Joliet",
        lane="CHI-JOL",
        weight_lbs=20000,
        rate_usd=1200.0,
        status=status,
        carrier_id=carrier.id if carrier else None,
        driver_id=driver.id if driver else None,
        created_at=datetime.utcnow(),
    )
    db_session.add(load)
    db_session.commit()
    db_session.refresh(load)
    return load


def seed_mixed_loads(db_session):
    """Create loads in mixed statuses for summary and board tests."""
    carrier = make_carrier(db_session, name="Carrier 99", mc="MC-999001")
    driver = make_driver(db_session, carrier)
    loads = []
    loads.append(make_load(db_session, "LD-000001", "posted"))
    loads.append(make_load(db_session, "LD-000002", "posted"))
    assigned = make_load(db_session, "LD-000003", "assigned", carrier, driver)
    loads.append(assigned)
    db_session.add(
        Assignment(
            load_id=assigned.id,
            carrier_id=carrier.id,
            driver_id=driver.id,
            matched_by="auto",
            match_score=0.95,
        )
    )
    db_session.commit()
    matched_posted = make_load(db_session, "LD-000004", "posted", carrier, driver)
    loads.append(matched_posted)
    db_session.add(
        Assignment(
            load_id=matched_posted.id,
            carrier_id=carrier.id,
            driver_id=driver.id,
            matched_by="auto",
            match_score=0.90,
        )
    )
    db_session.commit()
    loads.append(make_load(db_session, "LD-000005", "in_transit", carrier, driver))
    loads.append(make_load(db_session, "LD-000006", "delivered", carrier, driver))
    loads.append(make_load(db_session, "LD-000007", "cancelled"))
    return carrier, driver, loads


def test_dashboard_exports():
    assert dashboard_module.router is dashboard_router
    assert dashboard_module.get_summary is get_summary
    assert dashboard_module.get_map_data is get_map_data
    assert dashboard_module.get_load_board is get_load_board
    assert dashboard_module.service is dashboard_service


def test_page_loads(client, db_session):
    dispatcher = make_user(db_session)
    response = client.get("/dashboard", headers=auth_headers(dispatcher))
    assert response.status_code == 200
    assert "text/html" in response.headers["content-type"]
    html = response.text
    assert "Dispatch Platform" in html
    assert "Simulated data" in html
    assert "<canvas" in html
    assert "Fleet size" in html
    assert "Open loads" in html
    assert "In transit" in html
    assert "Unmatched loads" in html
    assert "Stale GPS" in html
    assert "Load board" in html
    assert "Schematic map" in html


def test_page_has_no_external_urls(client, db_session):
    dispatcher = make_user(db_session)
    html = client.get("/dashboard", headers=auth_headers(dispatcher)).text
    assert "http://" not in html
    assert "https://" not in html
    assert "src=\"http" not in html
    assert "href=\"http" not in html
    assert "leaflet" not in html.lower()
    assert "openstreetmap" not in html.lower()


def test_page_visible_text_has_no_hyphens(client, db_session):
    import re

    dispatcher = make_user(db_session)
    html = client.get("/dashboard", headers=auth_headers(dispatcher)).text
    text = re.sub(r"<style.*?</style>", "", html, flags=re.S)
    text = re.sub(r"<script.*?</script>", "", text, flags=re.S)
    text = re.sub(r"<[^>]+>", " ", text)
    assert "-" not in text


def test_summary_empty_database(client, db_session):
    dispatcher = make_user(db_session)
    response = client.get("/dashboard/summary", headers=auth_headers(dispatcher))
    assert response.status_code == 200
    body = response.json()
    assert body["fleet_size"] == 0
    assert body["trucks_by_status"] == {}
    assert body["loads_by_status"] == {}
    assert body["open_loads"] == 0
    assert body["assigned_loads"] == 0
    assert body["in_transit_loads"] == 0
    assert body["delivered_loads"] == 0
    assert body["unmatched_loads"] == 0
    assert body["stale_gps_count"] == 0
    assert body["carriers_active"] == 0
    assert body["drivers_available"] == 0
    assert body["recent_audit"] == []
    assert body["simulated"] is True


def test_summary_real_counts_with_small_fleet(client, db_session):
    dispatcher = make_user(db_session)
    generate_fleet(db_session, n=10, seed=3)
    carrier, driver, loads = seed_mixed_loads(db_session)
    db_session.add(
        AuditLog(
            user_id=dispatcher.id,
            action="load.create",
            resource="load",
            resource_id=loads[0].id,
            created_at=datetime.utcnow(),
        )
    )
    db_session.add(
        AuditLog(
            user_id=None,
            action="gps.seed",
            resource="gps",
            created_at=datetime.utcnow(),
        )
    )
    db_session.commit()
    response = client.get("/dashboard/summary", headers=auth_headers(dispatcher))
    assert response.status_code == 200
    body = response.json()
    assert body["fleet_size"] == 10
    assert body["trucks_by_status"] == {
        status: db_session.query(Truck).filter_by(status=status).count()
        for status in ("available", "on_load")
        if db_session.query(Truck).filter_by(status=status).count()
    }
    assert body["loads_by_status"]["posted"] == 3
    assert body["loads_by_status"]["assigned"] == 1
    assert body["loads_by_status"]["in_transit"] == 1
    assert body["loads_by_status"]["delivered"] == 1
    assert body["loads_by_status"]["cancelled"] == 1
    assert body["open_loads"] == 3
    assert body["assigned_loads"] == 1
    assert body["in_transit_loads"] == 1
    assert body["delivered_loads"] == 1
    assert body["unmatched_loads"] == 2
    assert body["stale_gps_count"] == 0
    assert body["carriers_active"] == 41
    assert body["drivers_available"] == db_session.query(Driver).filter_by(status="available").count()
    assert len(body["recent_audit"]) == 2
    assert body["recent_audit"][0]["action"] == "gps.seed"
    assert body["recent_audit"][0]["user"] is None
    assert body["recent_audit"][1]["action"] == "load.create"
    assert body["recent_audit"][1]["user"] == "disp"


def test_summary_stale_gps_counts_old_and_missing(client, db_session):
    dispatcher = make_user(db_session)
    carrier = make_carrier(db_session)
    now = datetime.utcnow()
    old = Truck(
        unit_number="UNIT-00001",
        carrier_id=carrier.id,
        status="available",
        lat=41.8781,
        lng=-87.6298,
        last_update=now - timedelta(minutes=10),
    )
    missing = Truck(
        unit_number="UNIT-00002",
        carrier_id=carrier.id,
        status="available",
        lat=41.8781,
        lng=-87.6298,
        last_update=None,
    )
    fresh = Truck(
        unit_number="UNIT-00003",
        carrier_id=carrier.id,
        status="available",
        lat=41.8781,
        lng=-87.6298,
        last_update=now,
    )
    db_session.add_all([old, missing, fresh])
    db_session.commit()
    body = client.get("/dashboard/summary", headers=auth_headers(dispatcher)).json()
    assert body["fleet_size"] == 3
    assert body["stale_gps_count"] == 2


def test_summary_admin_allowed(client, db_session):
    admin = make_user(db_session, username="admin", email="admin@example.com", role="admin")
    response = client.get("/dashboard/summary", headers=auth_headers(admin))
    assert response.status_code == 200


def test_map_returns_six_hubs_and_trucks(client, db_session):
    dispatcher = make_user(db_session)
    generate_fleet(db_session, n=10, seed=3)
    response = client.get("/dashboard/map", headers=auth_headers(dispatcher))
    assert response.status_code == 200
    body = response.json()
    assert len(body["hubs"]) == 6
    assert body["fallback_hubs"] is False
    assert body["simulated"] is True
    codes = {hub["code"] for hub in body["hubs"]}
    assert codes == set(HUBS.keys())
    for hub in body["hubs"]:
        assert hub["lat"] == HUBS[hub["code"]]["lat"]
        assert hub["lng"] == HUBS[hub["code"]]["lng"]
        assert hub["is_pilot"] == HUBS[hub["code"]]["is_pilot"]
        assert hub["fallback"] is False
    assert len(body["trucks"]) == 10
    for truck in body["trucks"]:
        assert truck["simulated"] is True
        assert truck["carrier"] is not None
        assert -90 <= truck["lat"] <= 90
        assert -180 <= truck["lng"] <= 180


def test_map_fallback_when_hub_table_empty(db_session):
    data = get_map_data(db_session)
    assert len(data["hubs"]) == 6
    assert data["fallback_hubs"] is True
    assert data["trucks"] == []
    for hub in data["hubs"]:
        assert hub["fallback"] is True
        assert hub["lat"] == HUBS[hub["code"]]["lat"]
        assert hub["lng"] == HUBS[hub["code"]]["lng"]


def test_map_unknown_hub_code_has_no_coordinates(db_session):
    db_session.add(
        Hub(code="XXX", name="Unknown Hub", city="Nowhere", state="Illinois")
    )
    db_session.commit()
    data = get_map_data(db_session)
    assert len(data["hubs"]) == 1
    assert data["hubs"][0]["lat"] is None
    assert data["hubs"][0]["lng"] is None
    assert data["fallback_hubs"] is False


def test_map_truck_without_last_update(db_session):
    carrier = make_carrier(db_session)
    db_session.add(
        Truck(
            unit_number="UNIT-00001",
            carrier_id=carrier.id,
            status="available",
            lat=41.8781,
            lng=-87.6298,
            last_update=None,
        )
    )
    db_session.commit()
    data = get_map_data(db_session)
    assert len(data["trucks"]) == 1
    assert data["trucks"][0]["last_update"] is None
    assert data["trucks"][0]["carrier"] == "Carrier 01"


def test_map_truck_without_position_is_excluded(db_session):
    carrier = make_carrier(db_session)
    db_session.add(Truck(unit_number="UNIT-00001", carrier_id=carrier.id))
    db_session.commit()
    data = get_map_data(db_session)
    assert data["trucks"] == []


def test_load_board_returns_created_loads(client, db_session):
    dispatcher = make_user(db_session)
    carrier, driver, loads = seed_mixed_loads(db_session)
    response = client.get("/dashboard/loads", headers=auth_headers(dispatcher))
    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 7
    assert body["limit"] == 100
    assert body["offset"] == 0
    assert len(body["loads"]) == 7
    assert len(body["list"]) == 7
    refs = [row["reference"] for row in body["loads"]]
    assert refs[0] == "LD-000007"
    assert set(refs) == {load.reference for load in loads}
    assigned = next(row for row in body["loads"] if row["reference"] == "LD-000003")
    assert assigned["carrier"] == "Carrier 99"
    assert assigned["carrier_name"] == "Carrier 99"
    assert assigned["driver"] == "James Carter"
    assert assigned["driver_name"] == "James Carter"
    assert assigned["weight"] == 20000
    assert assigned["weight_lbs"] == 20000
    assert assigned["rate"] == 1200.0
    assert assigned["rate_usd"] == 1200.0
    posted = next(row for row in body["loads"] if row["reference"] == "LD-000001")
    assert posted["carrier"] is None
    assert posted["driver"] is None


def test_load_board_status_filter_and_pagination(client, db_session):
    dispatcher = make_user(db_session)
    seed_mixed_loads(db_session)
    headers = auth_headers(dispatcher)
    posted = client.get("/dashboard/loads?status=posted", headers=headers).json()
    assert posted["total"] == 3
    assert all(row["status"] == "posted" for row in posted["loads"])
    first = client.get("/dashboard/loads?limit=2&offset=0", headers=headers).json()
    assert first["total"] == 7
    assert len(first["loads"]) == 2
    second = client.get("/dashboard/loads?limit=2&offset=2", headers=headers).json()
    assert len(second["loads"]) == 2
    first_refs = {row["reference"] for row in first["loads"]}
    second_refs = {row["reference"] for row in second["loads"]}
    assert not first_refs & second_refs
    empty = client.get("/dashboard/loads?status=invoiced", headers=headers).json()
    assert empty["total"] == 0
    assert empty["loads"] == []


def test_load_board_validation(client, db_session):
    dispatcher = make_user(db_session)
    headers = auth_headers(dispatcher)
    assert client.get("/dashboard/loads?limit=0", headers=headers).status_code == 422
    assert client.get("/dashboard/loads?limit=1001", headers=headers).status_code == 422
    assert client.get("/dashboard/loads?offset=-1", headers=headers).status_code == 422


def test_load_board_service_clamps_limits(db_session):
    seed_mixed_loads(db_session)
    rows, total = get_load_board(db_session, limit=0, offset=-5)
    assert total == 7
    assert len(rows) == 1
    rows, total = get_load_board(db_session, limit=2000)
    assert len(rows) == 7
    rows, total = get_load_board(db_session, status="posted")
    assert total == 3


def test_rbac_driver_forbidden(client, db_session):
    driver = make_user(db_session, username="drv", email="drv@example.com", role="driver")
    headers = auth_headers(driver)
    assert client.get("/dashboard", headers=headers).status_code == 403
    assert client.get("/dashboard/summary", headers=headers).status_code == 403
    assert client.get("/dashboard/map", headers=headers).status_code == 403
    assert client.get("/dashboard/loads", headers=headers).status_code == 403


def test_rbac_unauthenticated(client, db_session):
    assert client.get("/dashboard").status_code == 401
    assert client.get("/dashboard/summary").status_code == 401
    assert client.get("/dashboard/map").status_code == 401
    assert client.get("/dashboard/loads").status_code == 401


def test_measurement_seed_8000_and_20_loads(client, db_session):
    """Measure the real summary numbers on the full seeded fleet."""
    dispatcher = make_user(db_session)
    generate_fleet(db_session, n=8000, seed=42)
    statuses = (
        ["posted"] * 8
        + ["assigned"] * 4
        + ["in_transit"] * 3
        + ["delivered"] * 3
        + ["cancelled"] * 2
    )
    for index, status in enumerate(statuses, start=1):
        load = create_load(
            db_session,
            {
                "reference": f"LD-{index:06d}",
                "origin": "Chicago",
                "destination": "Joliet",
                "lane": "CHI-JOL",
                "weight_lbs": 20000,
                "rate_usd": 1200.0,
            },
        )
        if status != "posted":
            load.status = status
            db_session.commit()
    start = time.perf_counter()
    response = client.get("/dashboard/summary", headers=auth_headers(dispatcher))
    elapsed_ms = (time.perf_counter() - start) * 1000.0
    assert response.status_code == 200
    body = response.json()
    assert body["fleet_size"] == 8000
    assert body["loads_by_status"] == {
        "posted": 8,
        "assigned": 4,
        "in_transit": 3,
        "delivered": 3,
        "cancelled": 2,
    }
    assert body["open_loads"] == 8
    assert body["assigned_loads"] == 4
    assert body["in_transit_loads"] == 3
    assert body["delivered_loads"] == 3
    assert body["unmatched_loads"] == 8
    assert body["stale_gps_count"] == 0
    assert elapsed_ms < 5000
    print(
        f"MEASURED fleet_size={body['fleet_size']} "
        f"loads_by_status={body['loads_by_status']} "
        f"stale_gps_count={body['stale_gps_count']} "
        f"summary_ms={elapsed_ms:.1f}"
    )
