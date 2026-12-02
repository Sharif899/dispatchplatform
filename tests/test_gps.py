"""GPS tests: ingestion, batch, reads, stats, simulator, seed, tick."""

import json
from datetime import datetime, timedelta

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import dispatchplatform.gps as gps_module
from dispatchplatform.auth import create_access_token, hash_password, limiter
from dispatchplatform.gps import service as gps_service
from dispatchplatform.gps.router import router as gps_router
from dispatchplatform.gps.service import reset_stats
from dispatchplatform.gps.simulator import (
    HUBS,
    LANES,
    generate_fleet,
    step_fleet,
)
from dispatchplatform.models import (
    AuditLog,
    Base,
    Carrier,
    Driver,
    Hub,
    Position,
    Truck,
    User,
)

PASSWORD = "supersecretpw"
HASHED = hash_password(PASSWORD)


@pytest.fixture(autouse=True)
def _reset_state():
    """Reset rate limit storage and GPS stats before each test."""
    limiter._storage.reset()
    reset_stats()
    yield
    limiter._storage.reset()


def make_user(db_session, username="admin", email="admin@example.com", role="admin"):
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


def token_for(user):
    """Build a token for a user without going through login."""
    return create_access_token({"sub": user.username, "role": user.role})


def auth_headers(user):
    """Build an Authorization header for a user."""
    return {"Authorization": f"Bearer {token_for(user)}"}


def make_carrier_truck(db_session, unit="UNIT-00001"):
    """Create one carrier and one truck directly in the test database."""
    carrier = Carrier(
        name="Carrier 01",
        mc_number="MC-100001",
        lanes=json.dumps(["CHI-JOL", "JOL-CHI"]),
        equipment=json.dumps(["dry_van"]),
        capacity_trucks=200,
        rate_per_mile=2.50,
        compliance_status="compliant",
        active=True,
    )
    db_session.add(carrier)
    db_session.commit()
    db_session.refresh(carrier)
    truck = Truck(
        unit_number=unit,
        carrier_id=carrier.id,
        status="available",
        lat=41.8781,
        lng=-87.6298,
        speed_mph=60.0,
        heading=180.0,
        last_update=datetime.utcnow(),
    )
    db_session.add(truck)
    db_session.commit()
    db_session.refresh(truck)
    return carrier, truck


def fresh_session():
    """Build a second independent in memory session, for determinism."""
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    factory = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    return factory()


def fix_body(truck_id, recorded_at=None, **overrides):
    """Build a valid fix body, with overrides for negative tests."""
    body = {
        "truck_id": truck_id,
        "lat": 41.9,
        "lng": -87.7,
        "speed_mph": 60.0,
        "heading": 90.0,
    }
    if recorded_at is not None:
        body["recorded_at"] = recorded_at
    body.update(overrides)
    return body


def test_gps_exports():
    assert gps_module.router is gps_router
    assert gps_module.ingest_fix is gps_service.ingest_fix
    assert gps_module.ingest_batch is gps_service.ingest_batch
    assert gps_module.get_latest_position is gps_service.get_latest_position
    assert gps_module.get_all_latest_positions is gps_service.get_all_latest_positions
    assert gps_module.get_ingestion_stats is gps_service.get_ingestion_stats
    assert gps_module.reset_stats is gps_service.reset_stats
    assert gps_module.generate_fleet is generate_fleet
    assert gps_module.step_fleet is step_fleet
    assert len(HUBS) == 6
    assert len(LANES) == 10


def test_single_ingestion_valid(client, db_session):
    dispatcher = make_user(
        db_session, username="disp", email="disp@example.com", role="dispatcher"
    )
    _, truck = make_carrier_truck(db_session)
    response = client.post(
        "/gps/positions",
        json=fix_body(truck.id),
        headers=auth_headers(dispatcher),
    )
    assert response.status_code == 200
    body = response.json()
    assert body["truck_id"] == truck.id
    assert body["unit_number"] == "UNIT-00001"
    assert body["lat"] == 41.9
    assert body["lng"] == -87.7
    assert body["speed_mph"] == 60.0
    assert body["heading"] == 90.0
    assert body["recorded_at"] is not None
    assert body["simulated"] is True
    assert body["processing_ms"] >= 0
    assert db_session.query(Position).count() == 1
    saved = db_session.query(Truck).filter_by(id=truck.id).one()
    assert saved.lat == 41.9
    assert saved.lng == -87.7
    assert saved.last_update is not None


@pytest.mark.parametrize(
    "overrides",
    [
        {"lat": 91.0},
        {"lat": -91.0},
        {"lng": 181.0},
        {"lng": -181.0},
        {"speed_mph": -1.0},
        {"heading": 361.0},
        {"heading": -1.0},
    ],
)
def test_single_ingestion_invalid_values(client, db_session, overrides):
    dispatcher = make_user(
        db_session, username="disp", email="disp@example.com", role="dispatcher"
    )
    _, truck = make_carrier_truck(db_session)
    response = client.post(
        "/gps/positions",
        json=fix_body(truck.id, **overrides),
        headers=auth_headers(dispatcher),
    )
    assert response.status_code == 422
    assert db_session.query(Position).count() == 0


def test_single_ingestion_unknown_truck_404(client, db_session):
    dispatcher = make_user(
        db_session, username="disp", email="disp@example.com", role="dispatcher"
    )
    response = client.post(
        "/gps/positions",
        json=fix_body(9999),
        headers=auth_headers(dispatcher),
    )
    assert response.status_code == 404
    assert response.json()["detail"] == "Truck not found"


def test_single_ingestion_by_driver_returns_403(client, db_session):
    driver = make_user(
        db_session, username="drv", email="drv@example.com", role="driver"
    )
    _, truck = make_carrier_truck(db_session)
    response = client.post(
        "/gps/positions",
        json=fix_body(truck.id),
        headers=auth_headers(driver),
    )
    assert response.status_code == 403
    assert db_session.query(Position).count() == 0


def test_single_ingestion_without_token_returns_401(client, db_session):
    _, truck = make_carrier_truck(db_session)
    response = client.post("/gps/positions", json=fix_body(truck.id))
    assert response.status_code == 401


def test_single_ingestion_service_value_error_returns_400(
    client, db_session, monkeypatch
):
    dispatcher = make_user(
        db_session, username="disp", email="disp@example.com", role="dispatcher"
    )
    _, truck = make_carrier_truck(db_session)

    def boom(*args, **kwargs):
        raise ValueError("Speed must be zero or more")

    monkeypatch.setattr(gps_service, "ingest_fix", boom)
    response = client.post(
        "/gps/positions",
        json=fix_body(truck.id),
        headers=auth_headers(dispatcher),
    )
    assert response.status_code == 400
    assert response.json()["detail"] == "Speed must be zero or more"


def test_batch_mixed_valid_and_invalid(client, db_session):
    dispatcher = make_user(
        db_session, username="disp", email="disp@example.com", role="dispatcher"
    )
    _, truck = make_carrier_truck(db_session)
    stamp = datetime(2026, 12, 2, 10, 0, 0).isoformat()
    fixes = [
        fix_body(truck.id, recorded_at=stamp),
        fix_body(9999, recorded_at=datetime(2026, 12, 2, 10, 1, 0).isoformat()),
    ]
    response = client.post(
        "/gps/positions/batch", json=fixes, headers=auth_headers(dispatcher)
    )
    assert response.status_code == 200
    body = response.json()
    assert body["accepted"] == 1
    assert body["rejected"] == 1
    assert len(body["errors"]) == 1
    assert body["errors"][0]["index"] == 1
    assert "Truck not found" in body["errors"][0]["reason"]
    assert body["processing_ms"] >= 0
    assert body["simulated"] is True
    assert db_session.query(Position).count() == 1


def test_batch_idempotency_same_fix_twice_stores_one_row(client, db_session):
    dispatcher = make_user(
        db_session, username="disp", email="disp@example.com", role="dispatcher"
    )
    _, truck = make_carrier_truck(db_session)
    stamp = datetime(2026, 12, 2, 10, 0, 0).isoformat()
    fixes = [fix_body(truck.id, recorded_at=stamp)]
    first = client.post(
        "/gps/positions/batch", json=fixes, headers=auth_headers(dispatcher)
    )
    assert first.status_code == 200
    assert first.json()["accepted"] == 1
    second = client.post(
        "/gps/positions/batch", json=fixes, headers=auth_headers(dispatcher)
    )
    assert second.status_code == 200
    assert second.json()["accepted"] == 1
    assert db_session.query(Position).count() == 1


def test_batch_over_1000_rejected(client, db_session):
    dispatcher = make_user(
        db_session, username="disp", email="disp@example.com", role="dispatcher"
    )
    _, truck = make_carrier_truck(db_session)
    fixes = [
        fix_body(truck.id, recorded_at=(datetime(2026, 12, 2) + timedelta(seconds=i)).isoformat())
        for i in range(1001)
    ]
    response = client.post(
        "/gps/positions/batch", json=fixes, headers=auth_headers(dispatcher)
    )
    assert response.status_code == 422
    assert db_session.query(Position).count() == 0


def test_batch_service_rejects_bad_fixes_one_by_one(db_session):
    _, truck = make_carrier_truck(db_session)
    fixes = [
        {"truck_id": truck.id, "lat": 41.9, "lng": -87.7,
         "speed_mph": 60.0, "heading": 90.0},
        {"truck_id": truck.id, "lat": 500.0, "lng": -87.7,
         "speed_mph": 60.0, "heading": 90.0},
        {"truck_id": truck.id, "lat": 41.9, "lng": -87.7,
         "speed_mph": 60.0},
        {"truck_id": 9999, "lat": 41.9, "lng": -87.7,
         "speed_mph": 60.0, "heading": 90.0},
    ]
    result = gps_service.ingest_batch(db_session, fixes)
    assert result["accepted"] == 1
    assert result["rejected"] == 3
    assert [error["index"] for error in result["errors"]] == [1, 2, 3]
    assert "Latitude out of range" in result["errors"][0]["reason"]
    assert "Missing field in fix" in result["errors"][1]["reason"]
    assert "Truck not found" in result["errors"][2]["reason"]
    assert db_session.query(Position).count() == 1


def test_batch_service_over_1000_raises_value_error(db_session):
    with pytest.raises(ValueError, match="more than 1000"):
        gps_service.ingest_batch(db_session, [{}] * 1001)


def test_batch_service_value_error_returns_400(client, db_session, monkeypatch):
    dispatcher = make_user(
        db_session, username="disp", email="disp@example.com", role="dispatcher"
    )
    _, truck = make_carrier_truck(db_session)

    def boom(*args, **kwargs):
        raise ValueError("Batch has more than 1000 fixes")

    monkeypatch.setattr(gps_service, "ingest_batch", boom)
    response = client.post(
        "/gps/positions/batch",
        json=[fix_body(truck.id)],
        headers=auth_headers(dispatcher),
    )
    assert response.status_code == 400
    assert response.json()["detail"] == "Batch has more than 1000 fixes"


def test_ingest_fix_service_validation(db_session):
    _, truck = make_carrier_truck(db_session)
    with pytest.raises(ValueError, match="Latitude out of range"):
        gps_service.ingest_fix(db_session, truck.id, 91.0, 0.0, 60.0, 90.0)
    with pytest.raises(ValueError, match="Longitude out of range"):
        gps_service.ingest_fix(db_session, truck.id, 0.0, 200.0, 60.0, 90.0)
    with pytest.raises(ValueError, match="Speed must be zero or more"):
        gps_service.ingest_fix(db_session, truck.id, 0.0, 0.0, -5.0, 90.0)
    with pytest.raises(ValueError, match="Heading out of range"):
        gps_service.ingest_fix(db_session, truck.id, 0.0, 0.0, 60.0, 400.0)
    with pytest.raises(ValueError, match="Latitude out of range"):
        gps_service.ingest_fix(db_session, truck.id, "north", 0.0, 60.0, 90.0)
    with pytest.raises(ValueError, match="Longitude out of range"):
        gps_service.ingest_fix(db_session, truck.id, 0.0, "west", 60.0, 90.0)
    with pytest.raises(ValueError, match="Speed must be zero or more"):
        gps_service.ingest_fix(db_session, truck.id, 0.0, 0.0, "fast", 90.0)
    with pytest.raises(ValueError, match="Heading out of range"):
        gps_service.ingest_fix(db_session, truck.id, 0.0, 0.0, 60.0, "north")
    with pytest.raises(LookupError, match="Truck not found"):
        gps_service.ingest_fix(db_session, 9999, 0.0, 0.0, 60.0, 90.0)
    assert db_session.query(Position).count() == 0


def test_ingest_fix_accepts_iso_string_recorded_at(db_session):
    _, truck = make_carrier_truck(db_session)
    position = gps_service.ingest_fix(
        db_session, truck.id, 41.9, -87.7, 60.0, 90.0, "2026-12-02T10:00:00"
    )
    assert position.recorded_at == datetime(2026, 12, 2, 10, 0, 0)
    assert db_session.query(Position).count() == 1


def test_ingest_fix_service_idempotent(db_session):
    _, truck = make_carrier_truck(db_session)
    stamp = datetime(2026, 12, 2, 10, 0, 0)
    first = gps_service.ingest_fix(
        db_session, truck.id, 41.9, -87.7, 60.0, 90.0, stamp
    )
    second = gps_service.ingest_fix(
        db_session, truck.id, 42.0, -88.0, 55.0, 180.0, stamp
    )
    assert first.id == second.id
    assert db_session.query(Position).count() == 1
    assert gps_service.get_ingestion_stats()["total_fixes_ingested"] == 1


def test_latest_position_query(client, db_session):
    dispatcher = make_user(
        db_session, username="disp", email="disp@example.com", role="dispatcher"
    )
    _, truck = make_carrier_truck(db_session)
    response = client.get(
        f"/gps/trucks/{truck.id}/position", headers=auth_headers(dispatcher)
    )
    assert response.status_code == 200
    body = response.json()
    assert body["truck_id"] == truck.id
    assert body["unit_number"] == "UNIT-00001"
    assert body["carrier"] == "Carrier 01"
    assert body["lat"] == 41.8781
    assert body["lng"] == -87.6298
    assert body["status"] == "available"
    assert body["simulated"] is True


def test_latest_position_unknown_truck_404(client, db_session):
    dispatcher = make_user(
        db_session, username="disp", email="disp@example.com", role="dispatcher"
    )
    response = client.get(
        "/gps/trucks/9999/position", headers=auth_headers(dispatcher)
    )
    assert response.status_code == 404
    assert response.json()["detail"] == "Truck not found"


def test_latest_position_by_driver_returns_403(client, db_session):
    driver = make_user(
        db_session, username="drv", email="drv@example.com", role="driver"
    )
    _, truck = make_carrier_truck(db_session)
    response = client.get(
        f"/gps/trucks/{truck.id}/position", headers=auth_headers(driver)
    )
    assert response.status_code == 403


def test_get_latest_position_service_raises_for_unknown(db_session):
    with pytest.raises(LookupError, match="Truck not found"):
        gps_service.get_latest_position(db_session, 9999)


def test_list_positions_status_filter_and_pagination(client, db_session):
    dispatcher = make_user(
        db_session, username="disp", email="disp@example.com", role="dispatcher"
    )
    generate_fleet(db_session, n=10, seed=3)
    total_available = db_session.query(Truck).filter_by(status="available").count()
    assert total_available > 0
    response = client.get(
        "/gps/trucks?status=available&limit=3&offset=0",
        headers=auth_headers(dispatcher),
    )
    assert response.status_code == 200
    body = response.json()
    assert body["total"] == total_available
    assert body["limit"] == 3
    assert body["offset"] == 0
    assert len(body["trucks"]) == 3
    assert body["simulated"] is True
    assert all(item["status"] == "available" for item in body["trucks"])
    units_first = [item["unit_number"] for item in body["trucks"]]
    second = client.get(
        "/gps/trucks?status=available&limit=3&offset=3",
        headers=auth_headers(dispatcher),
    )
    assert second.status_code == 200
    units_second = [item["unit_number"] for item in second.json()["trucks"]]
    assert not set(units_first) & set(units_second)
    unfiltered = client.get("/gps/trucks", headers=auth_headers(dispatcher))
    assert unfiltered.json()["total"] == 10


def test_list_positions_service_direct(db_session):
    generate_fleet(db_session, n=6, seed=5)
    rows, total = gps_service.get_all_latest_positions(db_session, limit=2, offset=0)
    assert total == 6
    assert len(rows) == 2
    assert rows[0].unit_number < rows[1].unit_number
    rows_on_load, total_on_load = gps_service.get_all_latest_positions(
        db_session, status="on_load"
    )
    assert total_on_load == db_session.query(Truck).filter_by(status="on_load").count()
    assert all(row.status == "on_load" for row in rows_on_load)


def test_stats_returns_real_numbers_after_ingestion(client, db_session):
    dispatcher = make_user(
        db_session, username="disp", email="disp@example.com", role="dispatcher"
    )
    _, truck = make_carrier_truck(db_session)
    client.post(
        "/gps/positions",
        json=fix_body(truck.id),
        headers=auth_headers(dispatcher),
    )
    response = client.get("/gps/stats", headers=auth_headers(dispatcher))
    assert response.status_code == 200
    body = response.json()
    assert body["total_fixes_ingested"] == 1
    assert body["fleet_size"] == 1
    assert body["p50_ingest_ms"] is not None
    assert body["p50_ingest_ms"] > 0
    assert body["p95_ingest_ms"] is not None
    assert body["p50_query_ms"] is not None
    assert body["p50_query_ms"] >= 0
    assert body["p95_query_ms"] is not None
    assert body["last_ingestion_at"] is not None
    assert body["simulated"] is True


def test_stats_empty_returns_none_percentiles(client, db_session):
    dispatcher = make_user(
        db_session, username="disp", email="disp@example.com", role="dispatcher"
    )
    response = client.get("/gps/stats", headers=auth_headers(dispatcher))
    assert response.status_code == 200
    body = response.json()
    assert body["total_fixes_ingested"] == 0
    assert body["fleet_size"] == 0
    assert body["p50_ingest_ms"] is None
    assert body["p95_ingest_ms"] is None
    assert body["p50_query_ms"] is not None
    assert body["last_ingestion_at"] is None


def test_stats_service_reset(db_session):
    _, truck = make_carrier_truck(db_session)
    gps_service.ingest_fix(db_session, truck.id, 41.9, -87.7, 60.0, 90.0)
    assert gps_service.get_ingestion_stats(db_session)["total_fixes_ingested"] == 1
    reset_stats()
    stats = gps_service.get_ingestion_stats(db_session)
    assert stats["total_fixes_ingested"] == 0
    assert stats["p50_ingest_ms"] is None
    assert stats["p95_ingest_ms"] is None
    assert stats["p50_query_ms"] is None
    assert stats["fleet_size"] == 1
    assert stats["last_ingestion_at"] is None


def test_simulator_generate_counts_and_hubs(db_session):
    counts = generate_fleet(db_session, n=5, seed=1)
    assert counts == {
        "hubs_created": 6,
        "carriers_created": 40,
        "trucks_created": 5,
        "drivers_created": 5,
    }
    assert db_session.query(Hub).count() == 6
    assert db_session.query(Carrier).count() == 40
    assert db_session.query(Truck).count() == 5
    assert db_session.query(Driver).count() == 5
    joliet = db_session.query(Hub).filter_by(code="JOL").one()
    assert joliet.is_pilot is True
    assert joliet.city == "Joliet"
    assert HUBS["JOL"]["lat"] == 41.5250
    assert HUBS["JOL"]["lng"] == -88.0817
    others = db_session.query(Hub).filter(Hub.code != "JOL").all()
    assert all(hub.is_pilot is False for hub in others)
    carriers = db_session.query(Carrier).all()
    for carrier in carriers:
        lanes = json.loads(carrier.lanes)
        assert 2 <= len(lanes) <= 4
        assert all(lane in LANES for lane in lanes)
        equipment = json.loads(carrier.equipment)
        assert 1 <= len(equipment) <= 2
        assert 2.10 <= carrier.rate_per_mile <= 3.40
        assert carrier.compliance_status in ("compliant", "review")
    trucks = db_session.query(Truck).all()
    for truck in trucks:
        assert -90 <= truck.lat <= 90
        assert -180 <= truck.lng <= 180
        assert 55 <= truck.speed_mph <= 65
        assert 0 <= truck.heading <= 360
        assert truck.status in ("available", "on_load")
    assert db_session.query(Carrier).filter_by(compliance_status="review").count() == 4


def test_simulator_determinism_same_seed_same_fleet():
    first = fresh_session()
    second = fresh_session()
    generate_fleet(first, n=25, seed=42)
    generate_fleet(second, n=25, seed=42)
    rows_first = [
        (t.unit_number, t.lat, t.lng, t.speed_mph, t.heading, t.status)
        for t in first.query(Truck).order_by(Truck.unit_number).all()
    ]
    rows_second = [
        (t.unit_number, t.lat, t.lng, t.speed_mph, t.heading, t.status)
        for t in second.query(Truck).order_by(Truck.unit_number).all()
    ]
    assert rows_first == rows_second
    carriers_first = [
        (c.name, c.lanes, c.equipment, c.rate_per_mile)
        for c in first.query(Carrier).order_by(Carrier.id).all()
    ]
    carriers_second = [
        (c.name, c.lanes, c.equipment, c.rate_per_mile)
        for c in second.query(Carrier).order_by(Carrier.id).all()
    ]
    assert carriers_first == carriers_second
    third = fresh_session()
    generate_fleet(third, n=25, seed=7)
    rows_third = [
        (t.unit_number, t.lat, t.lng)
        for t in third.query(Truck).order_by(Truck.unit_number).all()
    ]
    assert rows_third != rows_first


def test_simulator_tick_moves_trucks(db_session):
    generate_fleet(db_session, n=50, seed=7)
    before = {
        truck.id: (truck.lat, truck.lng)
        for truck in db_session.query(Truck).all()
    }
    moved = step_fleet(db_session, 60)
    assert moved == 50
    after = db_session.query(Truck).all()
    changed = sum(
        1 for truck in after if (truck.lat, truck.lng) != before[truck.id]
    )
    assert changed == 50
    for truck in after:
        assert -90 <= truck.lat <= 90
        assert -180 <= truck.lng <= 180
        assert 50 <= truck.speed_mph <= 68
        assert 0 <= truck.heading <= 360
        assert truck.last_update is not None
    assert db_session.query(Position).count() == 50


def test_simulator_tick_arrival_starts_new_lane(db_session):
    generate_fleet(db_session, n=50, seed=7)
    moved = step_fleet(db_session, 10000)
    assert moved == 50
    for truck in db_session.query(Truck).all():
        assert -90 <= truck.lat <= 90
        assert -180 <= truck.lng <= 180
        assert truck.status in ("available", "on_load")
    assert db_session.query(Position).count() == 50


def test_simulator_tick_bad_seconds(db_session):
    generate_fleet(db_session, n=5, seed=1)
    with pytest.raises(ValueError, match="more than zero"):
        step_fleet(db_session, 0)


def test_simulator_generate_second_call_adds_only_missing(db_session):
    first = generate_fleet(db_session, n=5, seed=1)
    assert first["trucks_created"] == 5
    second = generate_fleet(db_session, n=10, seed=1)
    assert second == {
        "hubs_created": 0,
        "carriers_created": 0,
        "trucks_created": 5,
        "drivers_created": 5,
    }
    assert db_session.query(Truck).count() == 10
    assert db_session.query(Driver).count() == 10


def test_simulator_tick_skips_trucks_without_position(db_session):
    carrier = Carrier(
        name="Carrier 01",
        mc_number="MC-100001",
        lanes=json.dumps(["CHI-JOL"]),
        equipment=json.dumps(["dry_van"]),
        capacity_trucks=10,
        rate_per_mile=2.50,
        compliance_status="compliant",
        active=True,
    )
    db_session.add(carrier)
    db_session.commit()
    db_session.add(Truck(unit_number="UNIT-00001", carrier_id=carrier.id))
    db_session.commit()
    assert step_fleet(db_session, 60) == 0
    assert db_session.query(Position).count() == 0


def test_simulator_tick_skips_truck_with_no_carrier_or_no_lanes(db_session):
    db_session.add(
        Truck(
            unit_number="UNIT-00001",
            carrier_id=9999,
            lat=41.8781,
            lng=-87.6298,
            speed_mph=60.0,
            heading=180.0,
        )
    )
    empty_carrier = Carrier(
        name="Carrier 01",
        mc_number="MC-100001",
        lanes=json.dumps([]),
        equipment=json.dumps(["dry_van"]),
        capacity_trucks=10,
        rate_per_mile=2.50,
        compliance_status="compliant",
        active=True,
    )
    db_session.add(empty_carrier)
    db_session.commit()
    db_session.refresh(empty_carrier)
    db_session.add(
        Truck(
            unit_number="UNIT-00002",
            carrier_id=empty_carrier.id,
            lat=41.8781,
            lng=-87.6298,
            speed_mph=60.0,
            heading=180.0,
        )
    )
    db_session.commit()
    assert step_fleet(db_session, 60) == 0
    assert db_session.query(Position).count() == 0


def test_seed_endpoint_creates_8000_trucks(client, db_session):
    admin = make_user(db_session)
    response = client.post(
        "/gps/simulate/seed",
        json={"n_trucks": 8000, "seed": 42},
        headers=auth_headers(admin),
    )
    assert response.status_code == 200
    body = response.json()
    assert body["hubs_created"] == 6
    assert body["carriers_created"] == 40
    assert body["trucks_created"] == 8000
    assert body["drivers_created"] == 8000
    assert body["simulated"] is True
    assert db_session.query(Hub).count() == 6
    assert db_session.query(Carrier).count() == 40
    assert db_session.query(Truck).count() == 8000
    assert db_session.query(Driver).count() == 8000
    audit = db_session.query(AuditLog).filter_by(action="gps.seed").one()
    assert audit.user_id == admin.id
    assert audit.resource == "gps"


def test_seed_endpoint_idempotent_without_force(client, db_session):
    admin = make_user(db_session)
    first = client.post(
        "/gps/simulate/seed",
        json={"n_trucks": 50, "seed": 42},
        headers=auth_headers(admin),
    )
    assert first.status_code == 200
    assert first.json()["trucks_created"] == 50
    second = client.post(
        "/gps/simulate/seed",
        json={"n_trucks": 50, "seed": 42},
        headers=auth_headers(admin),
    )
    assert second.status_code == 200
    assert second.json()["trucks_created"] == 50
    assert db_session.query(Truck).count() == 50
    assert db_session.query(Driver).count() == 50
    assert db_session.query(AuditLog).filter_by(action="gps.seed").count() == 2


def test_seed_endpoint_force_reseeds(client, db_session):
    admin = make_user(db_session)
    client.post(
        "/gps/simulate/seed",
        json={"n_trucks": 10, "seed": 42},
        headers=auth_headers(admin),
    )
    response = client.post(
        "/gps/simulate/seed",
        json={"n_trucks": 10, "seed": 7, "force": True},
        headers=auth_headers(admin),
    )
    assert response.status_code == 200
    assert response.json()["trucks_created"] == 10
    assert db_session.query(Truck).count() == 10
    assert db_session.query(Driver).count() == 10
    assert db_session.query(AuditLog).filter_by(action="gps.seed").count() == 2


def test_seed_by_dispatcher_returns_403(client, db_session):
    dispatcher = make_user(
        db_session, username="disp", email="disp@example.com", role="dispatcher"
    )
    response = client.post(
        "/gps/simulate/seed",
        json={"n_trucks": 10, "seed": 42},
        headers=auth_headers(dispatcher),
    )
    assert response.status_code == 403
    assert db_session.query(Truck).count() == 0


def test_seed_without_token_returns_401(client, db_session):
    response = client.post(
        "/gps/simulate/seed", json={"n_trucks": 10, "seed": 42}
    )
    assert response.status_code == 401


def test_tick_endpoint_moves_fleet_and_audits(client, db_session):
    admin = make_user(db_session)
    dispatcher = make_user(
        db_session, username="disp", email="disp@example.com", role="dispatcher"
    )
    client.post(
        "/gps/simulate/seed",
        json={"n_trucks": 20, "seed": 42},
        headers=auth_headers(admin),
    )
    before = {
        truck.id: (truck.lat, truck.lng)
        for truck in db_session.query(Truck).all()
    }
    response = client.post(
        "/gps/simulate/tick",
        json={"seconds": 60},
        headers=auth_headers(dispatcher),
    )
    assert response.status_code == 200
    body = response.json()
    assert body["trucks_moved"] == 20
    assert body["seconds"] == 60
    assert body["simulated"] is True
    after = db_session.query(Truck).all()
    assert all(
        (truck.lat, truck.lng) != before[truck.id] for truck in after
    )
    assert db_session.query(Position).count() == 20
    audit = db_session.query(AuditLog).filter_by(action="gps.tick").one()
    assert audit.user_id == dispatcher.id
    assert json.loads(audit.details)["trucks_moved"] == 20


def test_tick_by_driver_returns_403(client, db_session):
    driver = make_user(
        db_session, username="drv", email="drv@example.com", role="driver"
    )
    response = client.post(
        "/gps/simulate/tick", json={"seconds": 60}, headers=auth_headers(driver)
    )
    assert response.status_code == 403


def test_no_audit_row_per_fix(client, db_session):
    dispatcher = make_user(
        db_session, username="disp", email="disp@example.com", role="dispatcher"
    )
    _, truck = make_carrier_truck(db_session)
    client.post(
        "/gps/positions",
        json=fix_body(truck.id),
        headers=auth_headers(dispatcher),
    )
    client.post(
        "/gps/positions/batch",
        json=[fix_body(truck.id, recorded_at=datetime(2026, 12, 2, 11, 0, 0).isoformat())],
        headers=auth_headers(dispatcher),
    )
    assert db_session.query(AuditLog).filter(AuditLog.action.like("gps.%")).count() == 0
    assert db_session.query(Position).count() == 2
