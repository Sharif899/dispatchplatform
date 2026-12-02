"""Health, import, config and database foundation tests."""

from datetime import datetime

from fastapi import FastAPI

from dispatchplatform.app import app as module_app, create_app
from dispatchplatform.config import get_settings
from dispatchplatform.db import get_engine, get_session, init_db
from dispatchplatform.models import (
    Assignment,
    AuditLog,
    Carrier,
    Driver,
    EDIMessage,
    Hub,
    Invoice,
    Load,
    Position,
    ProofOfDelivery,
    Truck,
    User,
)


def test_health_returns_ok(client):
    response = client.get("/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["service"] == "dispatchplatform"
    assert body["version"] == "0.1.0"


def test_unknown_route_returns_404(client):
    response = client.get("/no-such-route")
    assert response.status_code == 404


def test_app_imports_and_create_app_returns_fastapi():
    assert isinstance(module_app, FastAPI)
    assert isinstance(create_app(), FastAPI)
    assert create_app().title == "Dispatch Platform"


def test_settings_defaults():
    settings = get_settings()
    assert settings.app_version == "0.1.0"
    assert settings.simulated_trucks_default == 8000
    assert settings.pod_dir == "./data/pod"
    assert settings.edi_outbox_dir == "./data/edi"
    assert settings.jwt_secret_key == "dev-only-change-me"
    assert settings.jwt_algorithm == "HS256"
    assert settings.jwt_expire_minutes == 60
    assert settings.rate_limit_per_minute == 60
    assert settings.bcrypt_rounds == 12


def test_get_session_yields_and_closes():
    generator = get_session()
    session = next(generator)
    assert session is not None
    try:
        next(generator)
    except StopIteration:
        pass


def test_init_db_creates_tables(db_session):
    init_db()
    hub = Hub(code="JOL", name="Joliet Hub", city="Joliet", state="IL")
    db_session.add(hub)
    db_session.commit()
    assert db_session.query(Hub).filter_by(code="JOL").one().city == "Joliet"


def test_database_roundtrip_all_models(db_session):
    hub = Hub(code="JOL", name="Joliet Hub", city="Joliet", state="IL", is_pilot=True)
    carrier = Carrier(
        name="Prairie Haul",
        mc_number="MC123456",
        lanes='["CHI-JOL"]',
        capacity_trucks=10,
        rate_per_mile=2.5,
    )
    db_session.add_all([hub, carrier])
    db_session.commit()

    truck = Truck(unit_number="TRK-0001", carrier_id=carrier.id, hub_id=hub.id, lat=41.5, lng=-88.1)
    driver = Driver(name="Ada Driver", phone="5550100", carrier_id=carrier.id)
    db_session.add_all([truck, driver])
    db_session.commit()

    position = Position(truck_id=truck.id, lat=41.5, lng=-88.1, speed_mph=55.0, heading=90.0)
    load = Load(
        reference="LD-1001",
        origin="Chicago",
        destination="Joliet",
        lane="CHI-JOL",
        weight_lbs=20000,
        rate_usd=850.0,
        carrier_id=carrier.id,
        truck_id=truck.id,
        driver_id=driver.id,
    )
    db_session.add_all([position, load])
    db_session.commit()

    assignment = Assignment(
        load_id=load.id,
        carrier_id=carrier.id,
        truck_id=truck.id,
        driver_id=driver.id,
        matched_by="auto",
        match_score=0.92,
    )
    proof = ProofOfDelivery(
        load_id=load.id, driver_id=driver.id, signed_by="Receiver", note="Left at dock"
    )
    edi = EDIMessage(
        msg_type="214", direction="outbound", payload="status update", load_id=load.id
    )
    invoice = Invoice(load_id=load.id, amount_usd=850.0)
    db_session.add_all([assignment, proof, edi, invoice])
    db_session.commit()

    assert db_session.query(Truck).filter_by(unit_number="TRK-0001").one().status == "available"
    assert db_session.query(Load).filter_by(reference="LD-1001").one().weight_lbs == 20000
    assert db_session.query(Assignment).one().matched_by == "auto"
    assert db_session.query(ProofOfDelivery).one().signed_by == "Receiver"
    assert db_session.query(EDIMessage).one().msg_type == "214"
    assert db_session.query(Invoice).one().amount_usd == 850.0
    assert db_session.query(Position).one().speed_mph == 55.0
    assert db_session.query(Driver).one().name == "Ada Driver"

    assert "JOL" in repr(hub)
    assert "Prairie Haul" in repr(carrier)
    assert "TRK-0001" in repr(truck)
    assert str(position.truck_id) in repr(position)
    assert "Ada Driver" in repr(driver)
    assert "LD-1001" in repr(load)
    assert str(load.id) in repr(assignment)
    assert str(load.id) in repr(proof)
    assert "214" in repr(edi)
    assert str(load.id) in repr(invoice)
    assert isinstance(load.created_at, datetime)


def test_user_and_audit_log_tables_exist(db_session):
    user = User(
        username="ada",
        email="ada@example.com",
        hashed_password="hashed-placeholder",
        role="dispatcher",
    )
    db_session.add(user)
    db_session.commit()

    audit = AuditLog(
        user_id=user.id,
        action="auth.login",
        resource="user",
        resource_id=user.id,
        ip_address="127.0.0.1",
        details='{"result": "ok"}',
    )
    system_audit = AuditLog(
        user_id=None,
        action="matching.run",
        resource="load",
        resource_id=None,
        ip_address=None,
        details=None,
    )
    db_session.add_all([audit, system_audit])
    db_session.commit()

    saved_user = db_session.query(User).filter_by(username="ada").one()
    assert saved_user.email == "ada@example.com"
    assert saved_user.role == "dispatcher"
    assert saved_user.is_active is True
    assert saved_user.last_login is None
    assert isinstance(saved_user.created_at, datetime)

    saved_audit = db_session.query(AuditLog).filter_by(action="auth.login").one()
    assert saved_audit.user_id == user.id
    assert saved_audit.resource == "user"
    assert saved_audit.ip_address == "127.0.0.1"
    assert db_session.query(AuditLog).filter_by(user_id=None).one().action == "matching.run"

    assert "ada" in repr(saved_user)
    assert "auth.login" in repr(saved_audit)


def test_get_engine_postgres_branch(monkeypatch):
    from dispatchplatform import db as db_module

    class FakeSettings:
        database_url = "postgresql://dispatch:dispatch@localhost:5432/dispatch"

    calls = {}

    def fake_create_engine(url, **kwargs):
        calls["url"] = url
        calls["kwargs"] = kwargs
        return "fake-engine"

    monkeypatch.setattr(db_module, "get_settings", lambda: FakeSettings())
    monkeypatch.setattr(db_module, "create_engine", fake_create_engine)
    engine = get_engine()
    assert engine == "fake-engine"
    assert calls["url"].startswith("postgresql://")
    assert calls["kwargs"] == {}


def test_create_app_mounts_routers():
    from fastapi import APIRouter
    from fastapi.testclient import TestClient

    import dispatchplatform.app as app_module

    router = APIRouter()

    @router.get("/probe")
    def probe():
        return {"probe": "ok"}

    app_module.routers.append(router)
    try:
        application = create_app()
        with TestClient(application) as test_client:
            assert test_client.get("/probe").json() == {"probe": "ok"}
            assert test_client.get("/health").status_code == 200
    finally:
        app_module.routers.remove(router)
