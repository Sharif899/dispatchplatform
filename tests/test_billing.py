"""Billing tests: invoice generation, QuickBooks file export, sync, RBAC, audit."""

from datetime import datetime

import pytest

import dispatchplatform.billing as billing_module
from dispatchplatform.app import routers as app_routers
from dispatchplatform.auth import create_access_token, hash_password
from dispatchplatform.billing import router as billing_router
from dispatchplatform.billing.invoices import (
    QUICKBOOKS_COLUMNS,
    generate_invoice_for_load,
    generate_invoices_for_delivered,
    invoice_number,
    quickbooks_csv_header,
    read_quickbooks_export,
    sync_invoice_to_quickbooks,
)
from dispatchplatform.edi import router as edi_router
from dispatchplatform.models import AuditLog, Carrier, Invoice, Load, User

# Wire the EDI and billing routers into the app the repo fixture builds.
# The coordinator mounts them in app.py at integration; this keeps the
# repo TestClient fixture usable for these tests until then.
for _router in (edi_router, billing_router):
    if _router not in app_routers:
        app_routers.append(_router)

PASSWORD = "supersecretpw"


@pytest.fixture(autouse=True)
def outbox(tmp_path, monkeypatch):
    """Point the EDI outbox at a temp dir for every test in this module."""
    from dispatchplatform.config import get_settings

    settings = get_settings()
    monkeypatch.setattr(settings, "edi_outbox_dir", str(tmp_path / "edi"))
    return tmp_path / "edi"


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


@pytest.fixture()
def dispatcher(db_session):
    """A dispatcher user for authenticated calls."""
    return make_user(db_session, username="disp", email="disp@example.com", role="dispatcher")


@pytest.fixture()
def driver_user(db_session):
    """A driver user, who must get 403 on every billing endpoint."""
    return make_user(db_session, username="drv", email="drv@example.com", role="driver")


@pytest.fixture()
def disp_headers(dispatcher):
    """Auth headers for the dispatcher fixture."""
    return auth_headers(token_for(dispatcher))


@pytest.fixture()
def driver_headers(driver_user):
    """Auth headers for the driver fixture."""
    return auth_headers(token_for(driver_user))


def make_load(db_session, reference="LD-900001", status="delivered", rate=1500.0):
    """Create a load row directly in the test database."""
    load = Load(
        reference=reference, origin="Chicago, IL", destination="St Louis, MO",
        lane="CHI to STL", weight_lbs=20000, rate_usd=rate, status=status,
        pickup_at=datetime(2026, 12, 5, 8, 0),
    )
    db_session.add(load)
    db_session.commit()
    db_session.refresh(load)
    return load


def make_carrier(db_session, name="Test Carrier", mc_number="MC100001"):
    """Create a carrier row directly in the test database."""
    carrier = Carrier(
        name=name, mc_number=mc_number, lanes="CHI to STL",
        capacity_trucks=10, rate_per_mile=2.5,
    )
    db_session.add(carrier)
    db_session.commit()
    db_session.refresh(carrier)
    return carrier


def export_path(outbox):
    """Return the QuickBooks export file path for the temp outbox."""
    return outbox / "quickbooks" / "quickbooks_export.csv"


def test_public_exports():
    assert billing_module.router is billing_router
    assert billing_module.generate_invoice_for_load is generate_invoice_for_load
    assert billing_module.generate_invoices_for_delivered is generate_invoices_for_delivered
    assert billing_module.sync_invoice_to_quickbooks is sync_invoice_to_quickbooks
    assert billing_module.quickbooks_csv_header is quickbooks_csv_header
    assert billing_module.read_quickbooks_export is read_quickbooks_export
    assert billing_module.invoice_number is invoice_number
    assert billing_module.QUICKBOOKS_COLUMNS is QUICKBOOKS_COLUMNS


def test_quickbooks_csv_header():
    assert quickbooks_csv_header() == "invoice number,load reference,amount,date,customer"
    assert QUICKBOOKS_COLUMNS == [
        "invoice number", "load reference", "amount", "date", "customer",
    ]


def test_invoice_number():
    invoice = Invoice(id=42, load_id=1, amount_usd=100.0, status="issued")
    assert invoice_number(invoice) == "INV000042"


def test_service_generate_invoice_for_delivered_load(db_session):
    load = make_load(db_session, rate=1500.0)
    invoice = generate_invoice_for_load(db_session, load)
    assert invoice.load_id == load.id
    assert invoice.amount_usd == 1500.0
    assert invoice.status == "issued"
    assert invoice.quickbooks_ref is None
    assert invoice.issued_at is not None
    assert invoice_number(invoice) == f"INV{invoice.id:06d}"
    audit = db_session.query(AuditLog).filter_by(action="billing.invoice").all()
    assert len(audit) == 1
    assert audit[0].resource == "invoice"
    assert audit[0].resource_id == invoice.id


def test_service_generate_invoice_duplicate_returns_same(db_session):
    load = make_load(db_session)
    first = generate_invoice_for_load(db_session, load)
    second = generate_invoice_for_load(db_session, load)
    assert second.id == first.id
    assert db_session.query(Invoice).count() == 1
    assert db_session.query(AuditLog).filter_by(action="billing.invoice").count() == 1


def test_service_generate_invoice_posted_load_raises(db_session):
    load = make_load(db_session, status="posted")
    with pytest.raises(ValueError, match="Load must be delivered to invoice"):
        generate_invoice_for_load(db_session, load)
    assert db_session.query(Invoice).count() == 0


def test_service_generate_invoices_for_delivered(db_session):
    first = make_load(db_session, reference="LD-900001", rate=1500.0)
    second = make_load(db_session, reference="LD-900002", rate=2200.0)
    make_load(db_session, reference="LD-900003", status="posted", rate=900.0)
    existing = generate_invoice_for_load(db_session, first)
    created, count = generate_invoices_for_delivered(db_session)
    assert count == 1
    assert len(created) == 1
    assert created[0].load_id == second.id
    assert created[0].amount_usd == 2200.0
    assert db_session.query(Invoice).count() == 2
    created, count = generate_invoices_for_delivered(db_session)
    assert count == 0
    assert created == []
    assert existing.amount_usd == 1500.0


def test_service_sync_writes_csv_row(db_session, outbox):
    load = make_load(db_session, rate=1500.0)
    invoice = generate_invoice_for_load(db_session, load)
    synced = sync_invoice_to_quickbooks(db_session, invoice.id)
    assert synced.status == "synced"
    assert synced.quickbooks_ref == f"QB-{invoice.id}"
    path = export_path(outbox)
    assert path.exists()
    lines = path.read_text(encoding="utf-8").strip().split("\n")
    assert lines[0] == "invoice number,load reference,amount,date,customer"
    assert len(lines) == 2
    fields = lines[1].split(",")
    assert fields[0] == f"INV{invoice.id:06d}"
    assert fields[1] == "LD-900001"
    assert fields[2] == "1500.00"
    assert fields[4] == "Direct"
    audit = db_session.query(AuditLog).filter_by(action="billing.sync").all()
    assert len(audit) == 1
    assert audit[0].resource_id == invoice.id


def test_service_sync_uses_carrier_name_as_customer(db_session, outbox):
    carrier = make_carrier(db_session)
    load = make_load(db_session, rate=1500.0)
    load.carrier_id = carrier.id
    db_session.commit()
    invoice = generate_invoice_for_load(db_session, load)
    sync_invoice_to_quickbooks(db_session, invoice.id)
    lines = export_path(outbox).read_text(encoding="utf-8").strip().split("\n")
    assert lines[1].split(",")[4] == "Test Carrier"


def test_service_sync_is_idempotent(db_session, outbox):
    load = make_load(db_session)
    invoice = generate_invoice_for_load(db_session, load)
    first = sync_invoice_to_quickbooks(db_session, invoice.id)
    second = sync_invoice_to_quickbooks(db_session, invoice.id)
    assert second.id == first.id
    lines = export_path(outbox).read_text(encoding="utf-8").strip().split("\n")
    assert len(lines) == 2
    assert db_session.query(AuditLog).filter_by(action="billing.sync").count() == 1


def test_service_sync_missing_invoice_raises(db_session):
    with pytest.raises(LookupError, match="Invoice not found"):
        sync_invoice_to_quickbooks(db_session, 9999)


def test_service_sync_appends_second_row_with_one_header(db_session, outbox):
    first_load = make_load(db_session, reference="LD-900001", rate=1500.0)
    second_load = make_load(db_session, reference="LD-900002", rate=2200.0)
    first = generate_invoice_for_load(db_session, first_load)
    second = generate_invoice_for_load(db_session, second_load)
    sync_invoice_to_quickbooks(db_session, first.id)
    sync_invoice_to_quickbooks(db_session, second.id)
    lines = export_path(outbox).read_text(encoding="utf-8").strip().split("\n")
    assert len(lines) == 3
    assert lines[0] == quickbooks_csv_header()
    assert lines[1].split(",")[1] == "LD-900001"
    assert lines[2].split(",")[1] == "LD-900002"


def test_service_read_export_empty_returns_header_only(outbox):
    assert read_quickbooks_export() == "invoice number,load reference,amount,date,customer\n"


def test_api_generate_all_invoices(client, db_session, disp_headers):
    make_load(db_session, reference="LD-900001", rate=1500.0)
    make_load(db_session, reference="LD-900002", rate=2200.0)
    make_load(db_session, reference="LD-900003", status="posted", rate=900.0)
    response = client.post("/billing/invoices", headers=disp_headers)
    assert response.status_code == 200
    body = response.json()
    assert body["created"] == 2
    assert len(body["invoices"]) == 2
    amounts = sorted(inv["amount_usd"] for inv in body["invoices"])
    assert amounts == [1500.0, 2200.0]
    assert body["invoices"][0]["status"] == "issued"
    assert body["invoices"][0]["quickbooks_ref"] is None
    assert body["invoices"][0]["invoice_number"].startswith("INV")
    second = client.post("/billing/invoices", headers=disp_headers)
    assert second.json()["created"] == 0
    assert second.json()["invoices"] == []


def test_api_generate_one_invoice(client, db_session, disp_headers):
    load = make_load(db_session, rate=1500.0)
    response = client.post(f"/billing/invoices/{load.id}", headers=disp_headers)
    assert response.status_code == 201
    body = response.json()
    assert body["load_id"] == load.id
    assert body["amount_usd"] == 1500.0
    assert body["status"] == "issued"
    assert body["load_reference"] == "LD-900001"
    again = client.post(f"/billing/invoices/{load.id}", headers=disp_headers)
    assert again.status_code == 200
    assert again.json()["id"] == body["id"]
    assert db_session.query(Invoice).count() == 1


def test_api_generate_one_invoice_errors(client, db_session, disp_headers):
    posted = make_load(db_session, reference="LD-900001", status="posted")
    response = client.post(f"/billing/invoices/{posted.id}", headers=disp_headers)
    assert response.status_code == 422
    assert "Load must be delivered to invoice" in response.json()["detail"]
    response = client.post("/billing/invoices/9999", headers=disp_headers)
    assert response.status_code == 404


def test_api_list_invoices(client, db_session, disp_headers):
    first = make_load(db_session, reference="LD-900001", rate=1500.0)
    second = make_load(db_session, reference="LD-900002", rate=2200.0)
    client.post("/billing/invoices", headers=disp_headers)
    invoice = db_session.query(Invoice).filter_by(load_id=first.id).first()
    client.post(f"/billing/invoices/{invoice.id}/sync", headers=disp_headers)
    response = client.get("/billing/invoices", headers=disp_headers)
    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 2
    assert body["limit"] == 100
    assert body["offset"] == 0
    assert len(body["invoices"]) == 2
    issued = client.get(
        "/billing/invoices", params={"status": "issued"}, headers=disp_headers
    )
    assert issued.json()["total"] == 1
    assert issued.json()["invoices"][0]["load_id"] == second.id
    synced = client.get(
        "/billing/invoices", params={"status": "synced"}, headers=disp_headers
    )
    assert synced.json()["total"] == 1
    assert synced.json()["invoices"][0]["load_id"] == first.id
    page = client.get(
        "/billing/invoices", params={"limit": 1, "offset": 1}, headers=disp_headers
    )
    assert len(page.json()["invoices"]) == 1
    bad = client.get(
        "/billing/invoices", params={"status": "paid"}, headers=disp_headers
    )
    assert bad.status_code == 422


def test_api_sync_invoice(client, db_session, disp_headers, outbox):
    load = make_load(db_session, rate=1500.0)
    created = client.post(f"/billing/invoices/{load.id}", headers=disp_headers)
    invoice_id = created.json()["id"]
    response = client.post(
        f"/billing/invoices/{invoice_id}/sync", headers=disp_headers
    )
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "synced"
    assert body["quickbooks_ref"] == f"QB-{invoice_id}"
    lines = export_path(outbox).read_text(encoding="utf-8").strip().split("\n")
    assert len(lines) == 2
    assert lines[1].split(",")[0] == body["invoice_number"]
    assert lines[1].split(",")[2] == "1500.00"
    again = client.post(
        f"/billing/invoices/{invoice_id}/sync", headers=disp_headers
    )
    assert again.status_code == 200
    lines = export_path(outbox).read_text(encoding="utf-8").strip().split("\n")
    assert len(lines) == 2


def test_api_sync_missing_invoice_404(client, disp_headers):
    response = client.post("/billing/invoices/9999/sync", headers=disp_headers)
    assert response.status_code == 404


def test_api_export_empty_then_synced(client, db_session, disp_headers):
    response = client.get("/billing/export", headers=disp_headers)
    assert response.status_code == 200
    assert response.text == "invoice number,load reference,amount,date,customer\n"
    load = make_load(db_session, rate=1500.0)
    created = client.post(f"/billing/invoices/{load.id}", headers=disp_headers)
    client.post(
        f"/billing/invoices/{created.json()['id']}/sync", headers=disp_headers
    )
    response = client.get("/billing/export", headers=disp_headers)
    assert response.status_code == 200
    lines = response.text.strip().split("\n")
    assert len(lines) == 2
    assert lines[0] == "invoice number,load reference,amount,date,customer"
    assert lines[1].split(",")[1] == "LD-900001"


def test_api_rbac_driver_403(client, db_session, driver_headers):
    load = make_load(db_session)
    invoice = Invoice(
        load_id=load.id, amount_usd=1500.0, status="issued",
        issued_at=datetime(2026, 12, 6, 9, 0),
    )
    db_session.add(invoice)
    db_session.commit()
    db_session.refresh(invoice)
    calls = [
        ("post", "/billing/invoices", {"headers": driver_headers}),
        ("post", f"/billing/invoices/{load.id}", {"headers": driver_headers}),
        ("get", "/billing/invoices", {"headers": driver_headers}),
        ("post", f"/billing/invoices/{invoice.id}/sync", {"headers": driver_headers}),
        ("get", "/billing/export", {"headers": driver_headers}),
    ]
    for method, path, kwargs in calls:
        response = getattr(client, method)(path, **kwargs)
        assert response.status_code == 403, path


def test_api_unauthenticated_401(client, db_session):
    load = make_load(db_session)
    calls = [
        ("post", "/billing/invoices", {}),
        ("post", f"/billing/invoices/{load.id}", {}),
        ("get", "/billing/invoices", {}),
        ("post", "/billing/invoices/1/sync", {}),
        ("get", "/billing/export", {}),
    ]
    for method, path, kwargs in calls:
        response = getattr(client, method)(path, **kwargs)
        assert response.status_code == 401, path


def test_api_audit_rows(client, db_session, disp_headers):
    load = make_load(db_session, rate=1500.0)
    created = client.post(f"/billing/invoices/{load.id}", headers=disp_headers)
    client.post(
        f"/billing/invoices/{created.json()['id']}/sync", headers=disp_headers
    )
    actions = {
        row.action
        for row in db_session.query(AuditLog).filter(
            AuditLog.action.like("billing.%")
        ).all()
    }
    assert actions == {"billing.invoice", "billing.sync"}
