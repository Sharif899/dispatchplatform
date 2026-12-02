"""Loads service: create, list, update and move loads through the lifecycle.

The status machine is the single source of truth for legal moves.
Every status change goes through change_status so the flow is
enforced in one place. equipment_required and hazmat are stored on
the load for matching use.
"""

from datetime import datetime

from sqlalchemy.orm import Session

from dispatchplatform.auth.audit import log_action
from dispatchplatform.models import Load

STATUS_FLOW = {
    "posted": ["assigned", "cancelled"],
    "assigned": ["picked_up", "cancelled"],
    "picked_up": ["in_transit"],
    "in_transit": ["delivered"],
    "delivered": ["invoiced"],
    "invoiced": [],
    "cancelled": [],
}


def _next_reference(db: Session) -> str:
    """Return the next free auto reference, LD plus a zero padded number."""
    number = db.query(Load).count() + 1
    reference = f"LD-{number:06d}"
    while db.query(Load).filter_by(reference=reference).first() is not None:
        number += 1
        reference = f"LD-{number:06d}"
    return reference


def create_load(db: Session, data: dict, idempotency_key: str | None = None) -> Load:
    """Create a load with status posted.

    data holds reference (optional), origin, destination, lane,
    weight_lbs, rate_usd, equipment_required, hazmat and pickup_at.
    Weight must be greater than zero and rate must be zero or more.
    When an idempotency key is given and a load with that key already
    exists, the existing load is returned and no duplicate is made.
    When no reference is given one is generated from the load count.
    """
    weight = data.get("weight_lbs")
    if weight is None or weight <= 0:
        raise ValueError("Weight must be greater than zero")
    rate = data.get("rate_usd")
    if rate is None or rate < 0:
        raise ValueError("Rate must be zero or more")
    if idempotency_key:
        existing = (
            db.query(Load).filter_by(idempotency_key=idempotency_key).first()
        )
        if existing is not None:
            return existing
    reference = data.get("reference") or _next_reference(db)
    if db.query(Load).filter_by(reference=reference).first() is not None:
        raise ValueError("Reference already exists")
    load = Load(
        reference=reference,
        origin=data["origin"],
        destination=data["destination"],
        lane=data["lane"],
        weight_lbs=weight,
        rate_usd=rate,
        equipment_required=data.get("equipment_required") or "dry_van",
        hazmat=bool(data.get("hazmat", False)),
        status="posted",
        pickup_at=data.get("pickup_at"),
        idempotency_key=idempotency_key,
        created_at=datetime.utcnow(),
    )
    db.add(load)
    db.commit()
    db.refresh(load)
    return load


def get_load(db: Session, load_id: int) -> Load | None:
    """Return the Load with the given id, or None when it is missing."""
    return db.query(Load).filter_by(id=load_id).first()


def list_loads(
    db: Session,
    status: str | None = None,
    lane: str | None = None,
    carrier_id: int | None = None,
    limit: int = 100,
    offset: int = 0,
) -> tuple[list[Load], int]:
    """Return loads newest first, paginated, plus the total count.

    Optional filters are status, lane and carrier id. Returns a tuple
    of the page of load rows and the total count before pagination.
    """
    query = db.query(Load).order_by(Load.created_at.desc(), Load.id.desc())
    if status is not None:
        query = query.filter_by(status=status)
    if lane is not None:
        query = query.filter_by(lane=lane)
    if carrier_id is not None:
        query = query.filter_by(carrier_id=carrier_id)
    total = query.count()
    rows = query.limit(limit).offset(offset).all()
    return rows, total


def update_load(db: Session, load_id: int, data: dict) -> Load:
    """Update a load while it is posted or assigned.

    Only origin, destination, weight_lbs, rate_usd and pickup_at may
    change. Raises LookupError when the load is missing and
    ValueError when the status does not allow edits, or when a new
    weight or rate is out of range.
    """
    load = get_load(db, load_id)
    if load is None:
        raise LookupError("Load not found")
    if load.status not in ("posted", "assigned"):
        raise ValueError(
            f"Load cannot be edited while status is {load.status}"
        )
    if "weight_lbs" in data and data["weight_lbs"] is not None:
        if data["weight_lbs"] <= 0:
            raise ValueError("Weight must be greater than zero")
        load.weight_lbs = data["weight_lbs"]
    if "rate_usd" in data and data["rate_usd"] is not None:
        if data["rate_usd"] < 0:
            raise ValueError("Rate must be zero or more")
        load.rate_usd = data["rate_usd"]
    if "origin" in data and data["origin"] is not None:
        load.origin = data["origin"]
    if "destination" in data and data["destination"] is not None:
        load.destination = data["destination"]
    if "pickup_at" in data:
        load.pickup_at = data["pickup_at"]
    db.commit()
    db.refresh(load)
    return load


def _apply_status(db: Session, load: Load, new_status: str) -> str:
    """Move a load to a new status under the flow, without committing.

    Returns the old status. Sets pickup_at on pickup and delivery_at
    on delivery. Raises ValueError on an unknown status or an
    illegal transition.
    """
    if new_status not in STATUS_FLOW:
        raise ValueError(f"Unknown status {new_status}")
    allowed = STATUS_FLOW[load.status]
    if new_status not in allowed:
        raise ValueError(
            f"Status change from {load.status} to {new_status} is not allowed"
        )
    old_status = load.status
    load.status = new_status
    now = datetime.utcnow()
    if new_status == "picked_up" and load.pickup_at is None:
        load.pickup_at = now
    if new_status == "delivered":
        load.delivery_at = now
    db.flush()
    return old_status


def change_status(
    db: Session,
    load_id: int,
    new_status: str,
    user_id: int | None = None,
    ip: str | None = None,
) -> Load:
    """Move a load to a new status under the flow and audit the move.

    Raises LookupError when the load is missing and ValueError on an
    illegal transition. Writes an AuditLog row with action load.status.
    """
    load = get_load(db, load_id)
    if load is None:
        raise LookupError("Load not found")
    old_status = _apply_status(db, load, new_status)
    db.commit()
    db.refresh(load)
    log_action(
        db,
        user_id,
        "load.status",
        "load",
        load.id,
        ip,
        {"from_status": old_status, "to_status": new_status},
    )
    return load


def cancel_load(
    db: Session,
    load_id: int,
    user_id: int | None = None,
    ip: str | None = None,
) -> Load:
    """Cancel a load through the status flow and audit the move."""
    return change_status(db, load_id, "cancelled", user_id=user_id, ip=ip)
