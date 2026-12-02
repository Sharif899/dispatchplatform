"""Migration tests: validation, dry run, run, rollback, list runs, RBAC."""

import csv
import io
import json
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

import dispatchplatform.migration as migration_module
from dispatchplatform.app import create_app
from dispatchplatform.auth import create_access_token, hash_password
from dispatchplatform.db import get_session
from dispatchplatform.migration import router as migration_router
from dispatchplatform.migration.plan import (
    dry_run,
    list_runs,
    rollback_run,
    run_migration,
)
from dispatchplatform.migration.router import _parse_csv
from dispatchplatform.migration.validate import validate_rows
from dispatchplatform.models import AuditLog, Carrier, Driver, Hub, Load, Truck, User

PASSWORD = "supersecretpw"
COLUMNS = [
    "legacy_id",
    "record_type",
    "unit_number",
    "carrier_mc",
    "hub_code",
    "status",
    "name",
    "mc_number",
    "lanes",
    "capacity_trucks",
    "rate_per_mile",
    "compliance_status",
    "reference",
    "origin",
    "destination",
    "lane",
    "weight_lbs",
    "rate_usd",
    "phone",
    "truck_unit",
]
SAMPLE_PATH = Path(__file__).resolve().parents[1] / "data" / "legacy_sample.csv"


def make_user(db_session, username="admin", email="admin@example.com",
              password=PASSWORD, role="admin", driver_id=None):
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
    return create_access_token({"sub": user.username, "role": user.role})


def auth_headers(token):
    return {"Authorization": f"Bearer {token}"}


def admin_headers(db_session):
    admin = make_user(db_session)
    return auth_headers(token_for(admin))


def dispatcher_headers(db_session):
    user = make_user(
        db_session, username="disp", email="disp@example.com", role="dispatcher"
    )
    return auth_headers(token_for(user))


def driver_headers(db_session):
    user = make_user(
        db_session, username="drv", email="drv@example.com", role="driver"
    )
    return auth_headers(token_for(user))


@pytest.fixture()
def mig_client(db_session, tmp_path, monkeypatch):
    monkeypatch.setattr(
        "dispatchplatform.migration.plan.get_settings",
        lambda: SimpleNamespace(pod_dir=str(tmp_path / "pod")),
    )
    app = create_app()
    app.include_router(migration_router)

    def override_get_session():
        try:
            yield db_session
        finally:
            pass

    app.dependency_overrides[get_session] = override_get_session
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


@pytest.fixture()
def runs_dir(tmp_path):
    return tmp_path / "runs"


def carrier_row(**overrides):
    row = {
        "legacy_id": "C001",
        "record_type": "carrier",
        "name": "Sample Carrier 01",
        "mc_number": "MC100001",
        "lanes": "CHI-DAL; DAL-HOU",
        "capacity_trucks": "12",
        "rate_per_mile": "2.45",
        "compliance_status": "compliant",
    }
    row.update(overrides)
    return row


def truck_row(**overrides):
    row = {
        "legacy_id": "T001",
        "record_type": "truck",
        "unit_number": "SCT1001",
        "carrier_mc": "MC100001",
        "hub_code": "JOL",
        "status": "available",
    }
    row.update(overrides)
    return row


def driver_row(**overrides):
    row = {
        "legacy_id": "D001",
        "record_type": "driver",
        "name": "Sample Driver 01",
        "phone": "+13125550101",
        "carrier_mc": "MC100001",
        "truck_unit": "SCT1001",
        "status": "available",
    }
    row.update(overrides)
    return row


def load_row(**overrides):
    row = {
        "legacy_id": "L001",
        "record_type": "load",
        "reference": "SAMPLE-LD-001",
        "origin": "Chicago, IL",
        "destination": "Dallas, TX",
        "lane": "CHI-DAL",
        "weight_lbs": "20000",
        "rate_usd": "1500.00",
        "status": "posted",
    }
    row.update(overrides)
    return row


def valid_set():
    return [
        carrier_row(),
        truck_row(),
        driver_row(),
        load_row(),
    ]


def csv_bytes(rows):
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=COLUMNS)
    writer.writeheader()
    for row in rows:
        writer.writerow({col: row.get(col, "") for col in COLUMNS})
    return buffer.getvalue().encode("utf-8")


def sample_rows():
    text = SAMPLE_PATH.read_text(encoding="utf-8")
    return _parse_csv(text.encode("utf-8"))


def valid_sample_rows():
    rows = sample_rows()
    report = validate_rows(rows)
    bad = {error["row"] for error in report["errors"]}
    return [row for index, row in enumerate(rows, start=1) if index not in bad]


def test_public_exports():
    assert migration_module.router is migration_router
    assert migration_module.validate_rows is validate_rows
    assert migration_module.dry_run is dry_run
    assert migration_module.run_migration is run_migration
    assert migration_module.rollback_run is rollback_run
    assert migration_module.list_runs is list_runs


def test_validate_valid_rows_pass():
    report = validate_rows(valid_set())
    assert report["total"] == 4
    assert report["valid"] == 4
    assert report["invalid"] == 0
    assert report["errors"] == []


def test_validate_empty_list():
    report = validate_rows([])
    assert report == {"total": 0, "valid": 0, "invalid": 0, "errors": []}


def test_validate_missing_legacy_id():
    report = validate_rows([carrier_row(legacy_id="")])
    assert report["invalid"] == 1
    assert report["errors"][0]["field"] == "legacy_id"
    assert report["errors"][0]["row"] == 1
    assert report["errors"][0]["legacy_id"] == ""


def test_validate_duplicate_legacy_id():
    rows = [carrier_row(), carrier_row(legacy_id="C001", mc_number="MC100002")]
    report = validate_rows(rows)
    assert report["total"] == 2
    assert report["valid"] == 1
    assert report["invalid"] == 1
    assert len(report["errors"]) == 1
    assert report["errors"][0]["field"] == "legacy_id"
    assert "Duplicate" in report["errors"][0]["message"]


def test_validate_unknown_record_type():
    report = validate_rows([{"legacy_id": "X001", "record_type": "hub"}])
    assert report["invalid"] == 1
    assert report["errors"][0]["field"] == "record_type"


def test_validate_missing_record_type():
    report = validate_rows([{"legacy_id": "X001"}])
    assert report["invalid"] == 1
    assert report["errors"][0]["field"] == "record_type"


def test_validate_missing_required_field_per_type():
    cases = [
        (truck_row(unit_number=""), "unit_number"),
        (truck_row(carrier_mc=""), "carrier_mc"),
        (truck_row(hub_code=""), "hub_code"),
        (truck_row(status=""), "status"),
        (carrier_row(name=""), "name"),
        (carrier_row(mc_number=""), "mc_number"),
        (carrier_row(lanes=""), "lanes"),
        (carrier_row(capacity_trucks=""), "capacity_trucks"),
        (carrier_row(rate_per_mile=""), "rate_per_mile"),
        (carrier_row(compliance_status=""), "compliance_status"),
        (load_row(reference=""), "reference"),
        (load_row(origin=""), "origin"),
        (load_row(destination=""), "destination"),
        (load_row(lane=""), "lane"),
        (load_row(weight_lbs=""), "weight_lbs"),
        (load_row(rate_usd=""), "rate_usd"),
        (driver_row(name=""), "name"),
        (driver_row(phone=""), "phone"),
        (driver_row(carrier_mc=""), "carrier_mc"),
        (driver_row(truck_unit=""), "truck_unit"),
    ]
    for row, field in cases:
        report = validate_rows([row])
        assert report["invalid"] == 1, (row, field)
        fields = [error["field"] for error in report["errors"]]
        assert field in fields, (row, field)


def test_validate_bad_weight():
    for bad in ("0", "-500", "abc", "20.5", ""):
        if bad == "":
            continue
        report = validate_rows([load_row(weight_lbs=bad)])
        assert report["invalid"] == 1, bad
        assert report["errors"][0]["field"] == "weight_lbs"
    report = validate_rows([load_row(weight_lbs=20000)])
    assert report["valid"] == 1
    report = validate_rows([load_row(weight_lbs=20000.0)])
    assert report["valid"] == 1
    report = validate_rows([load_row(weight_lbs=20.5)])
    assert report["invalid"] == 1


def test_validate_bad_rate():
    report = validate_rows([load_row(rate_usd="-1")])
    assert report["invalid"] == 1
    assert report["errors"][0]["field"] == "rate_usd"
    report = validate_rows([load_row(rate_usd="abc")])
    assert report["invalid"] == 1
    report = validate_rows([load_row(rate_usd="0")])
    assert report["valid"] == 1
    report = validate_rows([carrier_row(rate_per_mile="-0.5")])
    assert report["invalid"] == 1
    assert report["errors"][0]["field"] == "rate_per_mile"
    report = validate_rows([carrier_row(rate_per_mile="xyz")])
    assert report["invalid"] == 1


def test_validate_bad_capacity():
    report = validate_rows([carrier_row(capacity_trucks="-1")])
    assert report["invalid"] == 1
    assert report["errors"][0]["field"] == "capacity_trucks"
    report = validate_rows([carrier_row(capacity_trucks="ten")])
    assert report["invalid"] == 1
    report = validate_rows([carrier_row(capacity_trucks="0")])
    assert report["valid"] == 1


def test_validate_bad_status():
    assert validate_rows([truck_row(status="flying")])["invalid"] == 1
    assert validate_rows([load_row(status="flying")])["invalid"] == 1
    assert validate_rows([driver_row(status="flying")])["invalid"] == 1
    assert validate_rows([truck_row(status="maintenance")])["valid"] == 1
    assert validate_rows([load_row(status="invoiced")])["valid"] == 1
    assert validate_rows([driver_row(status="off_duty")])["valid"] == 1


def test_validate_bad_lane():
    for bad in ("CHI", "CHI-DAL-EXTRA", "chi-dal", "CH1-DAL", "CHI DAL"):
        report = validate_rows([load_row(lane=bad)])
        assert report["invalid"] == 1, bad
        assert report["errors"][0]["field"] == "lane"
    assert validate_rows([load_row(lane="CHI-DAL")])["valid"] == 1


def test_validate_mc_number_required():
    report = validate_rows([carrier_row(mc_number="   ")])
    fields = [error["field"] for error in report["errors"]]
    assert "mc_number" in fields


def test_validate_blank_row_and_none_values():
    report = validate_rows([{}])
    assert report["invalid"] == 1
    report = validate_rows([{"legacy_id": None, "record_type": None}])
    assert report["invalid"] == 1


def test_validate_bool_numeric_is_invalid():
    report = validate_rows([load_row(weight_lbs=True)])
    assert report["invalid"] == 1
    report = validate_rows([load_row(rate_usd=True)])
    assert report["invalid"] == 1


def test_dry_run_would_create_and_writes_nothing(db_session):
    report = dry_run(db_session, valid_set())
    assert report["total"] == 4
    assert report["valid"] == 4
    assert report["invalid"] == 0
    assert report["errors"] == []
    assert report["referential_errors"] == []
    assert report["would_create"] == {
        "carrier": 1, "truck": 1, "driver": 1, "load": 1,
    }
    assert report["would_skip"] == {
        "carrier": 0, "truck": 0, "driver": 0, "load": 0,
    }
    assert db_session.query(Carrier).count() == 0
    assert db_session.query(Truck).count() == 0
    assert db_session.query(Driver).count() == 0
    assert db_session.query(Load).count() == 0


def test_dry_run_truck_missing_carrier(db_session):
    report = dry_run(db_session, [truck_row()])
    assert report["invalid"] == 1
    assert report["valid"] == 0
    assert len(report["referential_errors"]) == 1
    assert report["referential_errors"][0]["field"] == "carrier_mc"
    assert report["would_create"]["truck"] == 0
    assert db_session.query(Truck).count() == 0


def test_dry_run_driver_missing_carrier_and_truck(db_session):
    report = dry_run(db_session, [driver_row()])
    assert report["invalid"] == 1
    assert len(report["referential_errors"]) == 2
    fields = [error["field"] for error in report["referential_errors"]]
    assert "carrier_mc" in fields
    assert "truck_unit" in fields


def test_dry_run_carrier_in_file_satisfies_truck(db_session):
    report = dry_run(db_session, [carrier_row(), truck_row()])
    assert report["invalid"] == 0
    assert report["would_create"]["truck"] == 1


def test_dry_run_would_skip_existing(db_session, runs_dir):
    run_migration(db_session, valid_set(), runs_dir=runs_dir)
    report = dry_run(db_session, valid_set())
    assert report["would_create"] == {
        "carrier": 0, "truck": 0, "driver": 0, "load": 0,
    }
    assert report["would_skip"] == {
        "carrier": 1, "truck": 1, "driver": 1, "load": 1,
    }


def test_run_creates_rows_and_links_hub(db_session, runs_dir):
    hub = Hub(code="JOL", name="Joliet Hub", city="Joliet", state="IL")
    db_session.add(hub)
    db_session.commit()
    report = run_migration(db_session, valid_set(), user_id=1, ip="127.0.0.1", runs_dir=runs_dir)
    assert report["run_id"] == "MIG-000001"
    assert report["total"] == 4
    assert report["created"] == {
        "carrier": 1, "truck": 1, "driver": 1, "load": 1,
    }
    assert report["skipped"] == {
        "carrier": 0, "truck": 0, "driver": 0, "load": 0,
    }
    assert report["rolled_back"] is False
    carrier = db_session.query(Carrier).filter_by(mc_number="MC100001").one()
    truck = db_session.query(Truck).filter_by(unit_number="SCT1001").one()
    assert truck.carrier_id == carrier.id
    assert truck.hub_id == hub.id
    driver = db_session.query(Driver).filter_by(phone="+13125550101").one()
    assert driver.carrier_id == carrier.id
    assert driver.truck_id == truck.id
    load = db_session.query(Load).filter_by(reference="SAMPLE-LD-001").one()
    assert load.weight_lbs == 20000
    assert load.rate_usd == 1500.0
    audit = db_session.query(AuditLog).filter_by(action="migration.run").one()
    assert audit.details is not None
    assert "MIG-000001" in audit.details
    snapshot_file = runs_dir / "MIG-000001.snapshot.json"
    assert snapshot_file.is_file()
    snapshot = json.loads(snapshot_file.read_text(encoding="utf-8"))
    assert snapshot["run_id"] == "MIG-000001"
    assert snapshot["created"]["carrier"] == [carrier.id]
    assert len(snapshot["tables"]["hubs"]) == 1
    report_file = runs_dir / "MIG-000001.json"
    assert report_file.is_file()


def test_run_skips_duplicates_on_second_run(db_session, runs_dir):
    first = run_migration(db_session, valid_set(), runs_dir=runs_dir)
    second = run_migration(db_session, valid_set(), runs_dir=runs_dir)
    assert first["run_id"] == "MIG-000001"
    assert second["run_id"] == "MIG-000002"
    assert second["created"] == {
        "carrier": 0, "truck": 0, "driver": 0, "load": 0,
    }
    assert second["skipped"] == {
        "carrier": 1, "truck": 1, "driver": 1, "load": 1,
    }
    assert db_session.query(Carrier).count() == 1
    assert db_session.query(Truck).count() == 1
    assert db_session.query(Driver).count() == 1
    assert db_session.query(Load).count() == 1


def test_run_invalid_file_writes_nothing(db_session, runs_dir):
    rows = valid_set() + [load_row(legacy_id="L002", weight_lbs="-5")]
    with pytest.raises(ValueError, match="Migration validation failed with 1 errors"):
        run_migration(db_session, rows, runs_dir=runs_dir)
    assert db_session.query(Carrier).count() == 0
    assert db_session.query(Truck).count() == 0
    assert db_session.query(Load).count() == 0
    assert list_runs(runs_dir) == []
    assert not (runs_dir / "MIG-000001.json").exists()


def test_run_referential_failure_writes_nothing(db_session, runs_dir):
    with pytest.raises(ValueError, match="Migration validation failed"):
        run_migration(db_session, [truck_row()], runs_dir=runs_dir)
    assert db_session.query(Truck).count() == 0
    assert list_runs(runs_dir) == []


def test_rollback_deletes_created_rows(db_session, runs_dir):
    report = run_migration(db_session, valid_set(), user_id=1, runs_dir=runs_dir)
    result = rollback_run(db_session, report["run_id"], user_id=1, runs_dir=runs_dir)
    assert result["run_id"] == report["run_id"]
    assert result["deleted"] == {
        "carrier": 1, "truck": 1, "driver": 1, "load": 1,
    }
    assert result["total_deleted"] == 4
    assert result["rolled_back"] is True
    assert db_session.query(Carrier).count() == 0
    assert db_session.query(Truck).count() == 0
    assert db_session.query(Driver).count() == 0
    assert db_session.query(Load).count() == 0
    audit = db_session.query(AuditLog).filter_by(action="migration.rollback").one()
    assert report["run_id"] in audit.details
    runs = list_runs(runs_dir)
    assert runs[0]["rolled_back"] is True


def test_rollback_second_time_raises(db_session, runs_dir):
    report = run_migration(db_session, valid_set(), runs_dir=runs_dir)
    rollback_run(db_session, report["run_id"], runs_dir=runs_dir)
    with pytest.raises(ValueError, match="already rolled back"):
        rollback_run(db_session, report["run_id"], runs_dir=runs_dir)


def test_rollback_unknown_run_raises(db_session, runs_dir):
    with pytest.raises(LookupError, match="Migration run not found"):
        rollback_run(db_session, "MIG-999999", runs_dir=runs_dir)
    with pytest.raises(LookupError, match="Migration run not found"):
        rollback_run(db_session, "../MIG-000001", runs_dir=runs_dir)
    with pytest.raises(LookupError, match="Migration run not found"):
        rollback_run(db_session, "", runs_dir=runs_dir)


def test_rollback_missing_snapshot_raises(db_session, runs_dir):
    report = run_migration(db_session, valid_set(), runs_dir=runs_dir)
    (runs_dir / "MIG-000001.snapshot.json").unlink()
    with pytest.raises(LookupError, match="Migration run not found"):
        rollback_run(db_session, report["run_id"], runs_dir=runs_dir)


def test_list_runs_empty_and_newest_first(db_session, runs_dir):
    assert list_runs(runs_dir) == []
    first = run_migration(db_session, valid_set(), runs_dir=runs_dir)
    second = run_migration(db_session, valid_set(), runs_dir=runs_dir)
    runs = list_runs(runs_dir)
    assert [run["run_id"] for run in runs] == [second["run_id"], first["run_id"]]


def test_list_runs_skips_corrupt_file(runs_dir):
    runs_dir.mkdir(parents=True, exist_ok=True)
    (runs_dir / "MIG-000001.json").write_text("not json", encoding="utf-8")
    (runs_dir / "notes.txt").write_text("hello", encoding="utf-8")
    assert list_runs(runs_dir) == []


def test_parse_csv_skips_comments_and_blank_lines():
    text = (
        "# SAMPLE DATA FOR TESTING ONLY\n"
        "\n"
        "legacy_id,record_type,name,mc_number,lanes,capacity_trucks,rate_per_mile,compliance_status\n"
        "C001,carrier,Sample Carrier 01,MC100001,CHI-DAL,12,2.45,compliant\n"
        "\n"
    )
    rows = _parse_csv(text.encode("utf-8"))
    assert len(rows) == 1
    assert rows[0]["legacy_id"] == "C001"


def test_parse_csv_no_header_raises():
    with pytest.raises(Exception):
        _parse_csv(b"just some text with no commas\nmore text\n")


def test_api_dry_run_dispatcher(mig_client, db_session):
    headers = dispatcher_headers(db_session)
    response = mig_client.post(
        "/migration/dry-run",
        files={"file": ("legacy.csv", csv_bytes(valid_set()), "text/csv")},
        headers=headers,
    )
    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 4
    assert body["valid"] == 4
    assert body["would_create"]["carrier"] == 1
    assert db_session.query(Carrier).count() == 0


def test_api_dry_run_admin_ok_driver_forbidden(mig_client, db_session):
    headers = admin_headers(db_session)
    response = mig_client.post(
        "/migration/dry-run",
        files={"file": ("legacy.csv", csv_bytes(valid_set()), "text/csv")},
        headers=headers,
    )
    assert response.status_code == 200
    headers = driver_headers(db_session)
    response = mig_client.post(
        "/migration/dry-run",
        files={"file": ("legacy.csv", csv_bytes(valid_set()), "text/csv")},
        headers=headers,
    )
    assert response.status_code == 403


def test_api_dry_run_unauthenticated(mig_client):
    response = mig_client.post(
        "/migration/dry-run",
        files={"file": ("legacy.csv", csv_bytes(valid_set()), "text/csv")},
    )
    assert response.status_code == 401


def test_api_dry_run_missing_file(mig_client, db_session):
    headers = dispatcher_headers(db_session)
    response = mig_client.post("/migration/dry-run", headers=headers)
    assert response.status_code == 422


def test_api_dry_run_not_csv(mig_client, db_session):
    headers = dispatcher_headers(db_session)
    response = mig_client.post(
        "/migration/dry-run",
        files={"file": ("legacy.txt", b"hello", "text/plain")},
        headers=headers,
    )
    assert response.status_code == 422
    assert response.json()["detail"] == "File must be a CSV file"


def test_api_dry_run_no_header(mig_client, db_session):
    headers = dispatcher_headers(db_session)
    response = mig_client.post(
        "/migration/dry-run",
        files={"file": ("legacy.csv", b"one,two,three\n1,2,3\n", "text/csv")},
        headers=headers,
    )
    assert response.status_code == 422


def test_api_dry_run_empty_file(mig_client, db_session):
    headers = dispatcher_headers(db_session)
    response = mig_client.post(
        "/migration/dry-run",
        files={"file": ("legacy.csv", b"", "text/csv")},
        headers=headers,
    )
    assert response.status_code == 422


def test_api_dry_run_non_utf8(mig_client, db_session):
    headers = dispatcher_headers(db_session)
    response = mig_client.post(
        "/migration/dry-run",
        files={"file": ("legacy.csv", b"\xff\xfe\x00bad", "text/csv")},
        headers=headers,
    )
    assert response.status_code == 422


def test_api_run_admin_creates(mig_client, db_session):
    headers = admin_headers(db_session)
    response = mig_client.post(
        "/migration/run",
        files={"file": ("legacy.csv", csv_bytes(valid_set()), "text/csv")},
        headers=headers,
    )
    assert response.status_code == 200
    body = response.json()
    assert body["run_id"] == "MIG-000001"
    assert body["created"]["carrier"] == 1
    assert db_session.query(Carrier).count() == 1
    assert db_session.query(AuditLog).filter_by(action="migration.run").count() == 1


def test_api_run_dispatcher_and_driver_forbidden(mig_client, db_session):
    headers = dispatcher_headers(db_session)
    response = mig_client.post(
        "/migration/run",
        files={"file": ("legacy.csv", csv_bytes(valid_set()), "text/csv")},
        headers=headers,
    )
    assert response.status_code == 403
    headers = driver_headers(db_session)
    response = mig_client.post(
        "/migration/run",
        files={"file": ("legacy.csv", csv_bytes(valid_set()), "text/csv")},
        headers=headers,
    )
    assert response.status_code == 403


def test_api_run_unauthenticated(mig_client):
    response = mig_client.post(
        "/migration/run",
        files={"file": ("legacy.csv", csv_bytes(valid_set()), "text/csv")},
    )
    assert response.status_code == 401


def test_api_run_invalid_returns_422_with_errors(mig_client, db_session):
    headers = admin_headers(db_session)
    rows = valid_set() + [load_row(legacy_id="L002", weight_lbs="-5")]
    response = mig_client.post(
        "/migration/run",
        files={"file": ("legacy.csv", csv_bytes(rows), "text/csv")},
        headers=headers,
    )
    assert response.status_code == 422
    detail = response.json()["detail"]
    assert detail["error_count"] == 1
    assert len(detail["errors"]) == 1
    assert detail["errors"][0]["field"] == "weight_lbs"
    assert db_session.query(Carrier).count() == 0
    assert db_session.query(Load).count() == 0


def test_api_run_missing_file_and_not_csv(mig_client, db_session):
    headers = admin_headers(db_session)
    assert mig_client.post("/migration/run", headers=headers).status_code == 422
    response = mig_client.post(
        "/migration/run",
        files={"file": ("legacy.txt", b"hello", "text/plain")},
        headers=headers,
    )
    assert response.status_code == 422


def test_api_rollback_flow(mig_client, db_session):
    admin = admin_headers(db_session)
    run = mig_client.post(
        "/migration/run",
        files={"file": ("legacy.csv", csv_bytes(valid_set()), "text/csv")},
        headers=admin,
    ).json()
    assert db_session.query(Carrier).count() == 1
    response = mig_client.post(
        f"/migration/rollback/{run['run_id']}", headers=admin
    )
    assert response.status_code == 200
    body = response.json()
    assert body["total_deleted"] == 4
    assert body["deleted"]["carrier"] == 1
    assert db_session.query(Carrier).count() == 0
    response = mig_client.post(
        f"/migration/rollback/{run['run_id']}", headers=admin
    )
    assert response.status_code == 422
    assert "already rolled back" in response.json()["detail"]


def test_api_rollback_unknown_404(mig_client, db_session):
    headers = admin_headers(db_session)
    response = mig_client.post("/migration/rollback/MIG-999999", headers=headers)
    assert response.status_code == 404
    assert response.json()["detail"] == "Migration run not found"


def test_api_rollback_dispatcher_forbidden(mig_client, db_session):
    admin = admin_headers(db_session)
    run = mig_client.post(
        "/migration/run",
        files={"file": ("legacy.csv", csv_bytes(valid_set()), "text/csv")},
        headers=admin,
    ).json()
    headers = dispatcher_headers(db_session)
    response = mig_client.post(
        f"/migration/rollback/{run['run_id']}", headers=headers
    )
    assert response.status_code == 403


def test_api_list_runs(mig_client, db_session):
    admin = admin_headers(db_session)
    dispatcher = dispatcher_headers(db_session)
    first = mig_client.post(
        "/migration/run",
        files={"file": ("legacy.csv", csv_bytes(valid_set()), "text/csv")},
        headers=admin,
    ).json()
    second = mig_client.post(
        "/migration/run",
        files={"file": ("legacy.csv", csv_bytes(valid_set()), "text/csv")},
        headers=admin,
    ).json()
    response = mig_client.get("/migration/runs", headers=dispatcher)
    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 2
    assert [run["run_id"] for run in body["runs"]] == [
        second["run_id"],
        first["run_id"],
    ]
    response = mig_client.get("/migration/runs", headers=driver_headers(db_session))
    assert response.status_code == 403
    assert mig_client.get("/migration/runs").status_code == 401


def test_sample_file_dry_run(mig_client, db_session):
    headers = dispatcher_headers(db_session)
    content = SAMPLE_PATH.read_bytes()
    response = mig_client.post(
        "/migration/dry-run",
        files={"file": ("legacy_sample.csv", content, "text/csv")},
        headers=headers,
    )
    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 20
    assert body["valid"] == 17
    assert body["invalid"] == 3
    assert len(body["errors"]) == 3
    assert body["would_create"] == {
        "carrier": 5, "truck": 7, "driver": 3, "load": 2,
    }
    assert db_session.query(Carrier).count() == 0


def test_sample_file_full_run_returns_422(mig_client, db_session):
    headers = admin_headers(db_session)
    content = SAMPLE_PATH.read_bytes()
    response = mig_client.post(
        "/migration/run",
        files={"file": ("legacy_sample.csv", content, "text/csv")},
        headers=headers,
    )
    assert response.status_code == 422
    assert response.json()["detail"]["error_count"] == 3
    assert db_session.query(Carrier).count() == 0


def test_sample_file_valid_rows_migrate_and_rollback(mig_client, db_session):
    headers = admin_headers(db_session)
    rows = valid_sample_rows()
    assert len(rows) == 17
    response = mig_client.post(
        "/migration/run",
        files={"file": ("legacy.csv", csv_bytes(rows), "text/csv")},
        headers=headers,
    )
    assert response.status_code == 200
    body = response.json()
    assert body["created"] == {
        "carrier": 5, "truck": 7, "driver": 3, "load": 2,
    }
    assert body["skipped"] == {
        "carrier": 0, "truck": 0, "driver": 0, "load": 0,
    }
    assert db_session.query(Carrier).count() == 5
    assert db_session.query(Truck).count() == 7
    assert db_session.query(Driver).count() == 3
    assert db_session.query(Load).count() == 2
    second = mig_client.post(
        "/migration/run",
        files={"file": ("legacy.csv", csv_bytes(rows), "text/csv")},
        headers=headers,
    ).json()
    assert second["created"] == {
        "carrier": 0, "truck": 0, "driver": 0, "load": 0,
    }
    assert second["skipped"] == {
        "carrier": 5, "truck": 7, "driver": 3, "load": 2,
    }
    rollback = mig_client.post(
        f"/migration/rollback/{body['run_id']}", headers=headers
    )
    assert rollback.status_code == 200
    assert rollback.json()["total_deleted"] == 17
    assert db_session.query(Carrier).count() == 0
    assert db_session.query(Truck).count() == 0
    assert db_session.query(Driver).count() == 0
    assert db_session.query(Load).count() == 0


def test_sample_migration_measures_wall_time(db_session, runs_dir):
    rows = sample_rows()
    dry = dry_run(db_session, rows)
    assert dry["total"] == 20
    assert dry["valid"] == 17
    assert dry["invalid"] == 3
    valid_rows = valid_sample_rows()
    start = time.perf_counter()
    report = run_migration(db_session, valid_rows, runs_dir=runs_dir)
    wall_ms = (time.perf_counter() - start) * 1000.0
    assert wall_ms > 0
    assert wall_ms < 5000
    assert report["total"] == 17
    assert report["created"] == {
        "carrier": 5, "truck": 7, "driver": 3, "load": 2,
    }
    assert report["skipped"] == {
        "carrier": 0, "truck": 0, "driver": 0, "load": 0,
    }
