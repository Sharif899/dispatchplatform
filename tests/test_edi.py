"""EDI tests: X12 parse and generate round trips, receive 204 214 210, send, list, RBAC, audit."""

from datetime import datetime

import pytest

import dispatchplatform.edi as edi_module
from dispatchplatform.app import routers as app_routers
from dispatchplatform.auth import create_access_token, hash_password
from dispatchplatform.billing import router as billing_router
from dispatchplatform.edi import router as edi_router
from dispatchplatform.edi.service import (
    MESSAGE_TYPES,
    STATUS_CODE_MAP,
    STATUS_TEXT_MAP,
    list_messages,
    receive_204,
    receive_210,
    receive_214,
    send_message,
)
from dispatchplatform.edi.x12 import (
    build_204,
    build_210,
    build_214,
    parse_204,
    parse_210,
    parse_214,
    parse_x12,
)
from dispatchplatform.models import AuditLog, EDIMessage, Invoice, Load, User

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
    """A driver user, who must get 403 on every EDI endpoint."""
    return make_user(db_session, username="drv", email="drv@example.com", role="driver")


@pytest.fixture()
def disp_headers(dispatcher):
    """Auth headers for the dispatcher fixture."""
    return auth_headers(token_for(dispatcher))


@pytest.fixture()
def driver_headers(driver_user):
    """Auth headers for the driver fixture."""
    return auth_headers(token_for(driver_user))


def make_load(db_session, reference="LD-900001", origin="Chicago, IL",
              destination="St Louis, MO", status="posted", rate=1500.0,
              weight=20000):
    """Create a load row directly in the test database."""
    load = Load(
        reference=reference, origin=origin, destination=destination,
        lane="CHI to STL", weight_lbs=weight, rate_usd=rate, status=status,
        pickup_at=datetime(2026, 12, 5, 8, 0),
    )
    db_session.add(load)
    db_session.commit()
    db_session.refresh(load)
    return load


def tender_load(reference="LD-900001", origin="Chicago, IL",
                destination="St Louis, MO", weight=20000, load_id=None):
    """Build a transient load row for X12 generation, not persisted."""
    load = Load(
        id=load_id, reference=reference, origin=origin, destination=destination,
        lane="CHI to STL", weight_lbs=weight, rate_usd=0.0, status="posted",
        pickup_at=datetime(2026, 12, 5),
    )
    return load


def tender_text(reference="LD-900001", **overrides):
    """Build a 204 tender text for a reference."""
    return build_204(tender_load(reference=reference, **overrides))


def status_text(load, code, label):
    """Build a 214 status text for a load row and a status code."""
    return build_214(load, code, label)


def invoice_text(load, amount=1500.0, invoice_id=7):
    """Build a 210 invoice text for a load row and an amount."""
    invoice = Invoice(
        id=invoice_id, load_id=load.id, amount_usd=amount,
        status="issued", issued_at=datetime(2026, 12, 6, 9, 0),
    )
    return build_210(invoice, load)


def plain_headers(headers):
    """Add a plain text content type to auth headers."""
    return {**headers, "Content-Type": "text/plain"}


def test_public_exports():
    assert edi_module.router is edi_router
    assert edi_module.build_204 is build_204
    assert edi_module.build_210 is build_210
    assert edi_module.build_214 is build_214
    assert edi_module.parse_204 is parse_204
    assert edi_module.parse_210 is parse_210
    assert edi_module.parse_214 is parse_214
    assert edi_module.parse_x12 is parse_x12
    assert edi_module.receive_204 is receive_204
    assert edi_module.receive_210 is receive_210
    assert edi_module.receive_214 is receive_214
    assert edi_module.send_message is send_message
    assert edi_module.list_messages is list_messages
    assert edi_module.STATUS_CODE_MAP is STATUS_CODE_MAP
    assert edi_module.STATUS_TEXT_MAP is STATUS_TEXT_MAP
    assert edi_module.MESSAGE_TYPES == ("204", "214", "210")


def test_status_code_map():
    assert STATUS_CODE_MAP == {"AA": "picked_up", "X1": "in_transit", "D1": "delivered"}
    assert STATUS_TEXT_MAP["picked_up"] == ("AA", "Picked up")
    assert STATUS_TEXT_MAP["in_transit"] == ("X1", "In transit")
    assert STATUS_TEXT_MAP["delivered"] == ("D1", "Delivered")


def test_parse_x12_envelope():
    parsed = parse_x12(tender_text())
    assert parsed["sender"] == "DISPATCH"
    assert parsed["receiver"] == "CARRIER"
    assert parsed["control_number"] == "000000001"
    assert parsed["transaction_set"] == "204"
    assert parsed["transaction_control"] == "000000001"
    tags = [segment[0] for segment in parsed["segments"]]
    assert tags[0] == "ISA"
    assert tags[1] == "GS"
    assert tags[2] == "ST"
    assert tags[-3] == "SE"
    assert tags[-2] == "GE"
    assert tags[-1] == "IEA"


def test_parse_x12_empty_raises():
    for bad in ("", "   ", None):
        with pytest.raises(ValueError, match="Empty X12 text"):
            parse_x12(bad)


def test_parse_x12_missing_isa_raises():
    text = "GS*SM*DISPATCH*CARRIER*20261202*0600*000000001~\nST*204*000000001~\nSE*2*000000001~\n"
    with pytest.raises(ValueError, match="Missing ISA segment"):
        parse_x12(text)


def test_parse_x12_missing_st_raises():
    text = "ISA*DISPATCH*CARRIER*000000001~\nGS*SM*DISPATCH*CARRIER*20261202*0600*000000001~\nSE*1*000000001~\n"
    with pytest.raises(ValueError, match="Missing ST segment"):
        parse_x12(text)


def test_parse_x12_tilde_only_raises():
    with pytest.raises(ValueError, match="Missing ISA segment"):
        parse_x12("~")


def test_build_parse_204_roundtrip():
    load = tender_load(load_id=12)
    text = build_204(load)
    data = parse_204(text)
    assert data["reference"] == "LD-900001"
    assert data["origin"] == "Chicago, IL"
    assert data["destination"] == "St Louis, MO"
    assert data["weight_lbs"] == 20000
    assert data["pickup_at"] == datetime(2026, 12, 5)


def test_build_204_custom_sender_receiver():
    load = tender_load()
    text = build_204(load, sender="SHIPPER", receiver="FREIGHT")
    parsed = parse_x12(text)
    assert parsed["sender"] == "SHIPPER"
    assert parsed["receiver"] == "FREIGHT"
    assert parse_204(text)["reference"] == "LD-900001"


def test_build_204_no_pickup_uses_today():
    load = tender_load()
    load.pickup_at = None
    data = parse_204(build_204(load))
    assert data["pickup_at"] is not None
    assert data["pickup_at"].date() == datetime.utcnow().date()


def test_parse_204_without_g62():
    text = tender_text()
    lines = [line for line in text.split("~\n") if not line.startswith("G62")]
    stripped = "~\n".join(lines)
    data = parse_204(stripped)
    assert data["reference"] == "LD-900001"
    assert data["pickup_at"] is None


def test_parse_204_missing_segments_raise():
    base = tender_text()
    cases = [
        ("B2A", "Missing B2A segment in 204"),
        ("L3", "Missing L3 segment in 204"),
    ]
    for tag, message in cases:
        lines = [line for line in base.split("~\n") if not line.startswith(tag)]
        with pytest.raises(ValueError, match=message):
            parse_204("~\n".join(lines))
    no_shipper = base.replace("N1*SH*Chicago, IL~", "")
    with pytest.raises(ValueError, match="Missing shipper N1 segment in 204"):
        parse_204(no_shipper)
    no_consignee = base.replace("N1*CN*St Louis, MO~", "")
    with pytest.raises(ValueError, match="Missing consignee N1 segment in 204"):
        parse_204(no_consignee)


def test_parse_204_bad_weight_and_date_raise():
    bad_weight = tender_text().replace("L3*20000~", "L3*heavy~")
    with pytest.raises(ValueError, match="Invalid weight in L3 segment"):
        parse_204(bad_weight)
    bad_date = tender_text().replace("G62*10*20261205~", "G62*10*notadate~")
    with pytest.raises(ValueError, match="Invalid pickup date in G62 segment"):
        parse_204(bad_date)


def test_build_parse_214_roundtrip_each_code():
    load = tender_load(load_id=5)
    for code, label, status in [
        ("AA", "Picked up", "picked_up"),
        ("X1", "In transit", "in_transit"),
        ("D1", "Delivered", "delivered"),
    ]:
        data = parse_214(build_214(load, code, label))
        assert data["reference"] == "LD-900001"
        assert data["status"] == code
        assert data["status_text"] == label
        assert STATUS_CODE_MAP[code] == status


def test_parse_214_missing_segments_raise():
    load = tender_load()
    text = build_214(load, "AA", "Picked up")
    no_b10 = text.replace("B10*LD-900001~", "")
    with pytest.raises(ValueError, match="Missing B10 segment in 214"):
        parse_214(no_b10)
    no_at7 = text.replace("AT7*AA*Picked up~", "")
    with pytest.raises(ValueError, match="Missing AT7 segment in 214"):
        parse_214(no_at7)


def test_build_parse_210_roundtrip():
    load = tender_load(load_id=9)
    invoice = Invoice(
        id=3, load_id=9, amount_usd=1500.0, status="issued",
        issued_at=datetime(2026, 12, 6, 9, 0),
    )
    text = build_210(invoice, load)
    data = parse_210(text)
    assert data["invoice_number"] == "INV000003"
    assert data["amount"] == 1500.0
    assert data["reference"] == "LD-900001"


def test_build_210_no_id_uses_zero_number():
    load = tender_load()
    invoice = Invoice(
        id=None, load_id=None, amount_usd=99.5, status="issued",
        issued_at=datetime(2026, 12, 6, 9, 0),
    )
    data = parse_210(build_210(invoice, load))
    assert data["invoice_number"] == "INV000000"
    assert data["amount"] == 99.5


def test_parse_210_missing_segments_raise():
    load = tender_load()
    invoice = Invoice(
        id=3, load_id=9, amount_usd=1500.0, status="issued",
        issued_at=datetime(2026, 12, 6, 9, 0),
    )
    text = build_210(invoice, load)
    no_b3 = "\n".join(
        line for line in text.split("\n") if not line.startswith("B3*")
    )
    with pytest.raises(ValueError, match="Missing B3 segment in 210"):
        parse_210(no_b3)
    no_l1 = "\n".join(
        line for line in text.split("\n") if not line.startswith("L1*")
    )
    with pytest.raises(ValueError, match="Missing L1 segment in 210"):
        parse_210(no_l1)
    bad_amount = text.replace("B3*INV000003*20261206*1500.00~", "B3*INV000003*20261206*plenty~")
    with pytest.raises(ValueError, match="Invalid amount in B3 segment"):
        parse_210(bad_amount)


def test_service_receive_204_creates_load(db_session):
    load = receive_204(db_session, tender_text())
    assert load.id is not None
    assert load.reference == "LD-900001"
    assert load.origin == "Chicago, IL"
    assert load.destination == "St Louis, MO"
    assert load.lane == "CHI-STL"
    assert load.weight_lbs == 20000
    assert load.rate_usd == 0.0
    assert load.status == "posted"
    assert load.pickup_at == datetime(2026, 12, 5)
    rows = db_session.query(EDIMessage).all()
    assert len(rows) == 1
    assert rows[0].msg_type == "204"
    assert rows[0].direction == "inbound"
    assert rows[0].status == "processed"
    assert rows[0].load_id == load.id
    assert rows[0].payload == tender_text()
    audit = db_session.query(AuditLog).filter_by(action="edi.receive.204").all()
    assert len(audit) == 1
    assert audit[0].resource == "load"
    assert audit[0].resource_id == load.id


def test_service_receive_204_duplicate_returns_same_load(db_session):
    first = receive_204(db_session, tender_text())
    second = receive_204(db_session, tender_text())
    assert second.id == first.id
    assert db_session.query(Load).count() == 1
    assert db_session.query(EDIMessage).filter_by(msg_type="204").count() == 2


def test_service_receive_214_stamps_pickup_when_unset(db_session):
    load = make_load(db_session)
    load.pickup_at = None
    db_session.commit()
    received = receive_214(db_session, status_text(load, "AA", "Picked up"))
    assert received.status == "picked_up"
    assert received.pickup_at is not None


def test_service_receive_214_moves_through_statuses(db_session):
    load = make_load(db_session)
    received = receive_214(db_session, status_text(load, "AA", "Picked up"))
    assert received.status == "picked_up"
    assert received.pickup_at is not None
    received = receive_214(db_session, status_text(load, "X1", "In transit"))
    assert received.status == "in_transit"
    received = receive_214(db_session, status_text(load, "D1", "Delivered"))
    assert received.status == "delivered"
    assert received.delivery_at is not None
    assert db_session.query(EDIMessage).filter_by(msg_type="214").count() == 3
    assert db_session.query(AuditLog).filter_by(action="edi.receive.214").count() == 3


def test_service_receive_214_unknown_code_raises(db_session):
    load = make_load(db_session)
    with pytest.raises(ValueError, match="Unknown status code ZZ"):
        receive_214(db_session, status_text(load, "ZZ", "Unknown"))
    assert db_session.query(Load).filter_by(id=load.id).first().status == "posted"


def test_service_receive_214_missing_load_raises(db_session):
    ghost = tender_load(reference="LD-999999")
    with pytest.raises(LookupError, match="Load not found"):
        receive_214(db_session, build_214(ghost, "AA", "Picked up"))


def test_service_receive_210_creates_invoice_and_duplicate(db_session):
    load = make_load(db_session)
    invoice = receive_210(db_session, invoice_text(load, amount=1750.0))
    assert invoice.load_id == load.id
    assert invoice.amount_usd == 1750.0
    assert invoice.status == "issued"
    assert invoice.issued_at is not None
    again = receive_210(db_session, invoice_text(load, amount=1750.0))
    assert again.id == invoice.id
    assert db_session.query(Invoice).count() == 1
    assert db_session.query(AuditLog).filter_by(action="edi.receive.210").count() == 2


def test_service_receive_210_missing_load_raises(db_session):
    ghost = tender_load(reference="LD-999999")
    invoice = Invoice(
        id=7, load_id=999, amount_usd=100.0, status="issued",
        issued_at=datetime(2026, 12, 6, 9, 0),
    )
    with pytest.raises(LookupError, match="Load not found"):
        receive_210(db_session, build_210(invoice, ghost))


def test_service_send_204_writes_file(db_session, outbox):
    load = make_load(db_session)
    row = send_message(db_session, "204", load.id)
    assert row.msg_type == "204"
    assert row.direction == "outbound"
    assert row.status == "sent"
    assert row.load_id == load.id
    assert row.payload.startswith("ISA*")
    assert parse_204(row.payload)["reference"] == "LD-900001"
    files = list(outbox.glob("204_*.x12"))
    assert len(files) == 1
    assert files[0].read_text(encoding="utf-8") == row.payload
    assert "LD-900001" in files[0].name
    assert db_session.query(AuditLog).filter_by(action="edi.send").count() == 1


def test_service_send_is_idempotent(db_session, outbox):
    load = make_load(db_session)
    first = send_message(db_session, "204", load.id)
    second = send_message(db_session, "204", load.id)
    assert second.id == first.id
    assert len(list(outbox.glob("204_*.x12"))) == 1
    assert db_session.query(EDIMessage).filter_by(
        msg_type="204", direction="outbound").count() == 1


def test_service_send_214_uses_load_status(db_session, outbox):
    load = make_load(db_session, status="delivered")
    row = send_message(db_session, "214", load.id)
    data = parse_214(row.payload)
    assert data["status"] == "D1"
    assert data["status_text"] == "Delivered"
    assert len(list(outbox.glob("214_*.x12"))) == 1


def test_service_send_214_default_code_for_posted_load(db_session, outbox):
    load = make_load(db_session, status="posted")
    row = send_message(db_session, "214", load.id)
    data = parse_214(row.payload)
    assert data["status"] == "AA"
    assert data["status_text"] == "posted"


def test_service_send_210_creates_invoice_when_missing(db_session, outbox):
    load = make_load(db_session, status="delivered", rate=2200.0)
    row = send_message(db_session, "210", load.id)
    data = parse_210(row.payload)
    assert data["amount"] == 2200.0
    assert data["reference"] == "LD-900001"
    invoice = db_session.query(Invoice).filter_by(load_id=load.id).first()
    assert invoice is not None
    assert invoice.amount_usd == 2200.0
    assert len(list(outbox.glob("210_*.x12"))) == 1


def test_service_send_210_uses_existing_invoice(db_session, outbox):
    load = make_load(db_session, status="delivered", rate=2200.0)
    created = receive_210(db_session, invoice_text(load, amount=1750.0))
    row = send_message(db_session, "210", load.id)
    data = parse_210(row.payload)
    assert data["amount"] == 1750.0
    assert data["invoice_number"] == f"INV{created.id:06d}"
    assert db_session.query(Invoice).count() == 1


def test_service_send_unknown_type_raises(db_session):
    load = make_load(db_session)
    with pytest.raises(ValueError, match="Unknown message type 999"):
        send_message(db_session, "999", load.id)


def test_service_send_missing_load_raises(db_session):
    with pytest.raises(LookupError, match="Load not found"):
        send_message(db_session, "204", 9999)


def test_service_list_messages_filters(db_session):
    load = make_load(db_session)
    receive_204(db_session, tender_text(reference="LD-900002"))
    send_message(db_session, "204", load.id)
    receive_214(db_session, status_text(load, "AA", "Picked up"))
    rows, total = list_messages(db_session)
    assert total == 3
    rows, total = list_messages(db_session, msg_type="204")
    assert total == 2
    rows, total = list_messages(db_session, direction="outbound")
    assert total == 1
    assert rows[0].msg_type == "204"
    rows, total = list_messages(db_session, msg_type="214", direction="inbound")
    assert total == 1
    rows, total = list_messages(db_session, limit=2, offset=0)
    assert total == 3
    assert len(rows) == 2
    rows, total = list_messages(db_session, limit=2, offset=2)
    assert len(rows) == 1


def test_api_receive_204_plain_text(client, db_session, disp_headers):
    response = client.post(
        "/edi/204", content=tender_text(), headers=plain_headers(disp_headers)
    )
    assert response.status_code == 201
    body = response.json()
    assert body["reference"] == "LD-900001"
    assert body["status"] == "posted"
    assert body["rate_usd"] == 0.0
    assert body["lane"] == "CHI-STL"
    assert db_session.query(Load).count() == 1


def test_api_receive_204_duplicate_returns_200(client, db_session, disp_headers):
    first = client.post(
        "/edi/204", content=tender_text(), headers=plain_headers(disp_headers)
    )
    assert first.status_code == 201
    second = client.post(
        "/edi/204", content=tender_text(), headers=plain_headers(disp_headers)
    )
    assert second.status_code == 200
    assert second.json()["id"] == first.json()["id"]
    assert db_session.query(Load).count() == 1


def test_api_receive_204_json_body(client, db_session, disp_headers):
    response = client.post(
        "/edi/204", json={"x12": tender_text()}, headers=disp_headers
    )
    assert response.status_code == 201
    assert response.json()["reference"] == "LD-900001"


def test_api_receive_204_malformed_422(client, disp_headers):
    cases = [
        ("not x12 at all", plain_headers(disp_headers)),
        ("", plain_headers(disp_headers)),
        ("ISA*DISPATCH*CARRIER*000000001~\n", plain_headers(disp_headers)),
    ]
    for content, headers in cases:
        response = client.post("/edi/204", content=content, headers=headers)
        assert response.status_code == 422, content
    response = client.post(
        "/edi/204", content=b"\xff\xfe bad bytes", headers=plain_headers(disp_headers)
    )
    assert response.status_code == 422
    response = client.post("/edi/204", json={}, headers=disp_headers)
    assert response.status_code == 422
    response = client.post("/edi/204", json={"x12": "   "}, headers=disp_headers)
    assert response.status_code == 422
    response = client.post(
        "/edi/204", content="{not json", headers=plain_headers(disp_headers)
    )
    assert response.status_code == 422


def test_api_receive_214_updates_status(client, db_session, disp_headers):
    load = make_load(db_session)
    for code, label, status in [
        ("AA", "Picked up", "picked_up"),
        ("X1", "In transit", "in_transit"),
        ("D1", "Delivered", "delivered"),
    ]:
        response = client.post(
            "/edi/214",
            content=status_text(load, code, label),
            headers=plain_headers(disp_headers),
        )
        assert response.status_code == 200, code
        assert response.json()["status"] == status
    assert db_session.query(Load).filter_by(id=load.id).first().status == "delivered"


def test_api_receive_214_errors(client, db_session, disp_headers):
    load = make_load(db_session)
    response = client.post(
        "/edi/214",
        content=status_text(load, "ZZ", "Unknown"),
        headers=plain_headers(disp_headers),
    )
    assert response.status_code == 422
    assert "Unknown status code ZZ" in response.json()["detail"]
    ghost = tender_load(reference="LD-999999")
    response = client.post(
        "/edi/214",
        content=build_214(ghost, "AA", "Picked up"),
        headers=plain_headers(disp_headers),
    )
    assert response.status_code == 404
    response = client.post(
        "/edi/214", content="garbage", headers=plain_headers(disp_headers)
    )
    assert response.status_code == 422


def test_api_receive_210_creates_invoice(client, db_session, disp_headers):
    load = make_load(db_session)
    response = client.post(
        "/edi/210", content=invoice_text(load, amount=1750.0),
        headers=plain_headers(disp_headers),
    )
    assert response.status_code == 201
    body = response.json()
    assert body["amount_usd"] == 1750.0
    assert body["status"] == "issued"
    assert body["load_reference"] == "LD-900001"
    assert body["load_id"] == load.id
    second = client.post(
        "/edi/210", content=invoice_text(load, amount=1750.0),
        headers=plain_headers(disp_headers),
    )
    assert second.status_code == 200
    assert second.json()["id"] == body["id"]
    assert db_session.query(Invoice).count() == 1


def test_api_receive_210_errors(client, disp_headers):
    ghost = tender_load(reference="LD-999999")
    invoice = Invoice(
        id=7, load_id=999, amount_usd=100.0, status="issued",
        issued_at=datetime(2026, 12, 6, 9, 0),
    )
    response = client.post(
        "/edi/210", content=build_210(invoice, ghost),
        headers=plain_headers(disp_headers),
    )
    assert response.status_code == 404
    response = client.post(
        "/edi/210", content="garbage", headers=plain_headers(disp_headers)
    )
    assert response.status_code == 422


def test_api_send_204_201_then_200(client, db_session, disp_headers, outbox):
    load = make_load(db_session)
    first = client.post(
        "/edi/send/204", json={"load_id": load.id}, headers=disp_headers
    )
    assert first.status_code == 201
    body = first.json()
    assert body["msg_type"] == "204"
    assert body["direction"] == "outbound"
    assert body["status"] == "sent"
    assert body["load_id"] == load.id
    assert body["payload"].startswith("ISA*")
    files = list(outbox.glob("204_*.x12"))
    assert len(files) == 1
    assert files[0].read_text(encoding="utf-8") == body["payload"]
    second = client.post(
        "/edi/send/204", json={"load_id": load.id}, headers=disp_headers
    )
    assert second.status_code == 200
    assert second.json()["id"] == body["id"]
    assert len(list(outbox.glob("204_*.x12"))) == 1


def test_api_send_214_and_210(client, db_session, disp_headers, outbox):
    load = make_load(db_session, status="delivered", rate=2200.0)
    sent_214 = client.post(
        "/edi/send/214", json={"load_id": load.id}, headers=disp_headers
    )
    assert sent_214.status_code == 201
    assert parse_214(sent_214.json()["payload"])["status"] == "D1"
    sent_210 = client.post(
        "/edi/send/210", json={"load_id": load.id}, headers=disp_headers
    )
    assert sent_210.status_code == 201
    assert parse_210(sent_210.json()["payload"])["amount"] == 2200.0
    assert len(list(outbox.glob("214_*.x12"))) == 1
    assert len(list(outbox.glob("210_*.x12"))) == 1


def test_api_send_errors(client, db_session, disp_headers):
    load = make_load(db_session)
    response = client.post(
        "/edi/send/999", json={"load_id": load.id}, headers=disp_headers
    )
    assert response.status_code == 422
    response = client.post(
        "/edi/send/204", json={"load_id": 9999}, headers=disp_headers
    )
    assert response.status_code == 404
    response = client.post("/edi/send/204", json={}, headers=disp_headers)
    assert response.status_code == 422
    response = client.post(
        "/edi/send/204", json={"load_id": 0}, headers=disp_headers
    )
    assert response.status_code == 422


def test_api_list_messages(client, db_session, disp_headers):
    load = make_load(db_session)
    client.post("/edi/204", content=tender_text(reference="LD-900002"),
                headers=plain_headers(disp_headers))
    client.post("/edi/send/204", json={"load_id": load.id}, headers=disp_headers)
    client.post("/edi/214", content=status_text(load, "AA", "Picked up"),
                headers=plain_headers(disp_headers))
    response = client.get("/edi/messages", headers=disp_headers)
    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 3
    assert body["limit"] == 100
    assert body["offset"] == 0
    assert len(body["messages"]) == 3
    assert body["messages"][0]["msg_type"] == "214"
    filtered = client.get(
        "/edi/messages", params={"msg_type": "204"}, headers=disp_headers
    )
    assert filtered.json()["total"] == 2
    filtered = client.get(
        "/edi/messages", params={"direction": "outbound"}, headers=disp_headers
    )
    assert filtered.json()["total"] == 1
    page = client.get(
        "/edi/messages", params={"limit": 2, "offset": 2}, headers=disp_headers
    )
    assert len(page.json()["messages"]) == 1
    bad_type = client.get(
        "/edi/messages", params={"msg_type": "999"}, headers=disp_headers
    )
    assert bad_type.status_code == 422
    bad_direction = client.get(
        "/edi/messages", params={"direction": "sideways"}, headers=disp_headers
    )
    assert bad_direction.status_code == 422


def test_api_rbac_driver_403(client, db_session, driver_headers, disp_headers):
    load = make_load(db_session)
    calls = [
        ("post", "/edi/204", {"content": tender_text(), "headers": plain_headers(driver_headers)}),
        ("post", "/edi/214", {"content": status_text(load, "AA", "Picked up"), "headers": plain_headers(driver_headers)}),
        ("post", "/edi/210", {"content": invoice_text(load), "headers": plain_headers(driver_headers)}),
        ("post", "/edi/send/204", {"json": {"load_id": load.id}, "headers": driver_headers}),
        ("get", "/edi/messages", {"headers": driver_headers}),
    ]
    for method, path, kwargs in calls:
        response = getattr(client, method)(path, **kwargs)
        assert response.status_code == 403, path


def test_api_unauthenticated_401(client, db_session):
    load = make_load(db_session)
    calls = [
        ("post", "/edi/204", {"content": tender_text(), "headers": {"Content-Type": "text/plain"}}),
        ("post", "/edi/214", {"content": status_text(load, "AA", "Picked up"), "headers": {"Content-Type": "text/plain"}}),
        ("post", "/edi/210", {"content": invoice_text(load), "headers": {"Content-Type": "text/plain"}}),
        ("post", "/edi/send/204", {"json": {"load_id": load.id}}),
        ("get", "/edi/messages", {}),
    ]
    for method, path, kwargs in calls:
        response = getattr(client, method)(path, **kwargs)
        assert response.status_code == 401, path


def test_api_audit_rows(client, db_session, disp_headers):
    load = make_load(db_session)
    client.post("/edi/204", content=tender_text(reference="LD-900002"),
                headers=plain_headers(disp_headers))
    client.post("/edi/214", content=status_text(load, "AA", "Picked up"),
                headers=plain_headers(disp_headers))
    client.post("/edi/210", content=invoice_text(load, amount=1500.0),
                headers=plain_headers(disp_headers))
    client.post("/edi/send/204", json={"load_id": load.id}, headers=disp_headers)
    actions = {
        row.action
        for row in db_session.query(AuditLog).filter(
            AuditLog.action.like("edi.%")
        ).all()
    }
    assert actions == {"edi.receive.204", "edi.receive.214", "edi.receive.210", "edi.send"}
