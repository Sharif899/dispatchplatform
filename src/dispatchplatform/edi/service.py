"""EDI service: receive 204, 214 and 210 messages and send outbound messages.

Outbound messages are written as files to the outbox directory in
settings. That directory is a file outbox, not a live trading
partner connection.
"""

import os
from datetime import datetime

from sqlalchemy.orm import Session

from dispatchplatform.auth import log_action
from dispatchplatform.config import get_settings
from dispatchplatform.edi.x12 import (
    build_204,
    build_210,
    build_214,
    parse_204,
    parse_210,
    parse_214,
)
from dispatchplatform.models import EDIMessage, Invoice, Load

STATUS_CODE_MAP = {
    "AA": "picked_up",
    "X1": "in_transit",
    "D1": "delivered",
}

STATUS_TEXT_MAP = {
    "picked_up": ("AA", "Picked up"),
    "in_transit": ("X1", "In transit"),
    "delivered": ("D1", "Delivered"),
}

MESSAGE_TYPES = ("204", "214", "210")


def _city_code(place: str) -> str:
    """Return a three letter code for a place like Chicago, IL."""
    city = place.split(",")[0].strip().replace(" ", "")
    return city[:3].upper()


def _lane(origin: str, destination: str) -> str:
    """Return the lane code for an origin and a destination."""
    return f"{_city_code(origin)}-{_city_code(destination)}"


def _store_message(db: Session, msg_type: str, direction: str, payload: str,
                   status: str, load_id: int | None) -> EDIMessage:
    """Store one EDI message row and return it."""
    row = EDIMessage(
        msg_type=msg_type,
        direction=direction,
        payload=payload,
        status=status,
        load_id=load_id,
        created_at=datetime.utcnow(),
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def receive_204(db: Session, x12_text: str, user_id: int | None = None,
                ip: str | None = None) -> Load:
    """Parse a 204 tender, create its load when new, store the message.

    A tender carries no rate, so the load rate is zero. A load with
    the same reference already in the database is returned as is,
    with no duplicate created. Writes an audit row with action
    edi.receive.204. Returns the load.
    """
    data = parse_204(x12_text)
    load = db.query(Load).filter_by(reference=data["reference"]).first()
    if load is None:
        load = Load(
            reference=data["reference"],
            origin=data["origin"],
            destination=data["destination"],
            lane=_lane(data["origin"], data["destination"]),
            weight_lbs=data["weight_lbs"],
            rate_usd=0.0,
            status="posted",
            pickup_at=data["pickup_at"],
            created_at=datetime.utcnow(),
        )
        db.add(load)
        db.commit()
        db.refresh(load)
    _store_message(db, "204", "inbound", x12_text, "processed", load.id)
    log_action(
        db, user_id, "edi.receive.204", "load", load.id, ip,
        {"reference": load.reference},
    )
    return load


def receive_214(db: Session, x12_text: str, user_id: int | None = None,
                ip: str | None = None) -> Load:
    """Parse a 214 status and move its load to the matching status.

    Status codes: AA picked up, X1 in transit, D1 delivered. Any
    other code raises ValueError. Raises LookupError when the load
    is missing. Writes an audit row with action edi.receive.214.
    Returns the load.
    """
    data = parse_214(x12_text)
    if data["status"] not in STATUS_CODE_MAP:
        raise ValueError(f"Unknown status code {data['status']}")
    load = db.query(Load).filter_by(reference=data["reference"]).first()
    if load is None:
        raise LookupError("Load not found")
    new_status = STATUS_CODE_MAP[data["status"]]
    load.status = new_status
    now = datetime.utcnow()
    if new_status == "picked_up" and load.pickup_at is None:
        load.pickup_at = now
    if new_status == "delivered":
        load.delivery_at = now
    db.commit()
    db.refresh(load)
    _store_message(db, "214", "inbound", x12_text, "processed", load.id)
    log_action(
        db, user_id, "edi.receive.214", "load", load.id, ip,
        {"reference": load.reference, "status": new_status},
    )
    return load


def receive_210(db: Session, x12_text: str, user_id: int | None = None,
                ip: str | None = None) -> Invoice:
    """Parse a 210 invoice and create its invoice row when new.

    An invoice already on file for the load is returned as is,
    with no duplicate created. Raises LookupError when the load
    is missing. Writes an audit row with action edi.receive.210.
    Returns the invoice.
    """
    data = parse_210(x12_text)
    load = db.query(Load).filter_by(reference=data["reference"]).first()
    if load is None:
        raise LookupError("Load not found")
    invoice = db.query(Invoice).filter_by(load_id=load.id).first()
    if invoice is None:
        invoice = Invoice(
            load_id=load.id,
            amount_usd=data["amount"],
            status="issued",
            issued_at=datetime.utcnow(),
        )
        db.add(invoice)
        db.commit()
        db.refresh(invoice)
    _store_message(db, "210", "inbound", x12_text, "processed", load.id)
    log_action(
        db, user_id, "edi.receive.210", "invoice", invoice.id, ip,
        {"reference": load.reference, "amount": data["amount"]},
    )
    return invoice


def send_message(db: Session, msg_type: str, load_id: int,
                 user_id: int | None = None, ip: str | None = None) -> EDIMessage:
    """Build an outbound message for a load and write it to the outbox.

    The message is written as a file in the outbox directory in
    settings. That directory is a file outbox, not a live trading
    partner connection. When an outbound message of the same type
    already exists for the load, the existing row is returned and
    no second file is written. A 210 with no invoice on file
    creates one from the load rate first. Raises ValueError on an
    unknown message type and LookupError when the load is missing.
    Writes an audit row with action edi.send. Returns the message row.
    """
    if msg_type not in MESSAGE_TYPES:
        raise ValueError(f"Unknown message type {msg_type}")
    load = db.query(Load).filter_by(id=load_id).first()
    if load is None:
        raise LookupError("Load not found")
    existing = (
        db.query(EDIMessage)
        .filter_by(msg_type=msg_type, direction="outbound", load_id=load.id)
        .first()
    )
    if existing is not None:
        return existing
    if msg_type == "204":
        text = build_204(load)
    elif msg_type == "214":
        code, label = STATUS_TEXT_MAP.get(load.status, ("AA", load.status))
        text = build_214(load, code, label)
    else:
        invoice = db.query(Invoice).filter_by(load_id=load.id).first()
        if invoice is None:
            invoice = Invoice(
                load_id=load.id,
                amount_usd=load.rate_usd,
                status="issued",
                issued_at=datetime.utcnow(),
            )
            db.add(invoice)
            db.commit()
            db.refresh(invoice)
        text = build_210(invoice, load)
    settings = get_settings()
    outbox = settings.edi_outbox_dir
    os.makedirs(outbox, exist_ok=True)
    stamp = datetime.utcnow().strftime("%Y%m%d%H%M%S")
    filename = f"{msg_type}_{load.reference}_{stamp}.x12"
    path = os.path.join(outbox, filename)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)
    row = _store_message(db, msg_type, "outbound", text, "sent", load.id)
    log_action(
        db, user_id, "edi.send", "edi_message", row.id, ip,
        {"msg_type": msg_type, "load_id": load.id, "file": filename},
    )
    return row


def list_messages(db: Session, msg_type: str | None = None,
                  direction: str | None = None, limit: int = 100,
                  offset: int = 0) -> tuple[list[EDIMessage], int]:
    """Return EDI messages newest first, paginated, plus the total count.

    Optional filters are message type and direction. Returns a tuple
    of the page of message rows and the total count before pagination.
    """
    query = db.query(EDIMessage).order_by(
        EDIMessage.created_at.desc(), EDIMessage.id.desc()
    )
    if msg_type is not None:
        query = query.filter_by(msg_type=msg_type)
    if direction is not None:
        query = query.filter_by(direction=direction)
    total = query.count()
    rows = query.limit(limit).offset(offset).all()
    return rows, total
