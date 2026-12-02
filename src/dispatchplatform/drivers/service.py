"""Driver service: my loads, accept, status updates and proof of delivery.

Every function takes the authenticated user and resolves the Driver
record through user.driver_id. A driver with no linked Driver record
gets PermissionError, and a load that is not assigned to this driver
gets PermissionError too. Status moves reuse the loads status
machine, so a driver can never jump the flow.
"""

import os
from datetime import datetime
from pathlib import Path

from sqlalchemy.orm import Session

from dispatchplatform.auth.audit import log_action
from dispatchplatform.config import get_settings
from dispatchplatform.loads.service import STATUS_FLOW
from dispatchplatform.models import Assignment, Driver, Load, ProofOfDelivery, User

DRIVER_STATUSES = ("picked_up", "in_transit", "delivered")


def _resolve_driver(db: Session, user: User) -> Driver:
    """Return the Driver record linked to this user, or raise PermissionError."""
    driver_id = getattr(user, "driver_id", None)
    if not driver_id:
        raise PermissionError("User is not linked to a driver record")
    driver = db.query(Driver).filter_by(id=driver_id).first()
    if driver is None:
        raise PermissionError("User is not linked to a driver record")
    return driver


def _assigned_load(db: Session, user: User, load_id: int) -> tuple[Driver, Load]:
    """Return the driver and the load when the load is assigned to them.

    Raises LookupError when the load is missing and PermissionError
    when the load belongs to another driver. A load counts as
    assigned when its driver id matches, or when an Assignment row
    links this load and this driver.
    """
    driver = _resolve_driver(db, user)
    load = db.query(Load).filter_by(id=load_id).first()
    if load is None:
        raise LookupError("Load not found")
    if load.driver_id != driver.id:
        assignment = (
            db.query(Assignment)
            .filter_by(load_id=load.id, driver_id=driver.id)
            .first()
        )
        if assignment is None:
            raise PermissionError("Load is not assigned to this driver")
    return driver, load


def _apply_status(load: Load, new_status: str) -> str:
    """Move a load to a new status under the shared flow, without committing.

    Returns the old status. Sets pickup_at on pickup and delivery_at
    on delivery. Raises ValueError on an illegal transition.
    """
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
    return old_status


def get_my_loads(
    db: Session,
    user: User,
    status: str | None = None,
    limit: int = 100,
    offset: int = 0,
) -> tuple[list[Load], int]:
    """Return this driver loads newest first, paginated, plus the total count."""
    driver = _resolve_driver(db, user)
    query = (
        db.query(Load)
        .filter_by(driver_id=driver.id)
        .order_by(Load.created_at.desc(), Load.id.desc())
    )
    if status is not None:
        query = query.filter_by(status=status)
    total = query.count()
    rows = query.limit(limit).offset(offset).all()
    return rows, total


def accept_load(db: Session, user: User, load_id: int) -> Load:
    """Accept a load assigned to this driver.

    The load must be assigned to this driver with status assigned.
    Sets accepted_at on the Assignment and writes an audit row with
    action driver.accept. Raises PermissionError when the load is not
    theirs, LookupError when the load or the Assignment is missing,
    and ValueError when the status is not assigned.
    """
    driver, load = _assigned_load(db, user, load_id)
    if load.status != "assigned":
        raise ValueError("Load must be assigned before it can be accepted")
    assignment = (
        db.query(Assignment)
        .filter_by(load_id=load.id, driver_id=driver.id)
        .first()
    )
    if assignment is None:
        raise LookupError("Assignment not found")
    assignment.accepted_at = datetime.utcnow()
    db.commit()
    log_action(
        db,
        user.id,
        "driver.accept",
        "load",
        load.id,
        None,
        {"driver_id": driver.id},
    )
    db.refresh(load)
    return load


def update_my_load_status(
    db: Session, user: User, load_id: int, new_status: str
) -> Load:
    """Move one of my loads to picked up, in transit or delivered.

    Enforces the shared status machine and writes an audit row with
    action driver.status. Raises PermissionError when the load is not
    theirs and ValueError on a status outside the driver set or on
    an illegal transition.
    """
    driver, load = _assigned_load(db, user, load_id)
    if new_status not in DRIVER_STATUSES:
        raise ValueError(
            "Driver status must be picked up, in transit or delivered"
        )
    old_status = _apply_status(load, new_status)
    db.commit()
    db.refresh(load)
    log_action(
        db,
        user.id,
        "driver.status",
        "load",
        load.id,
        None,
        {"driver_id": driver.id, "from_status": old_status, "to_status": new_status},
    )
    return load


def upload_pod(
    db: Session,
    user: User,
    load_id: int,
    file_bytes: bytes,
    filename: str,
    signed_by: str,
    note: str | None = None,
) -> ProofOfDelivery:
    """Save a proof of delivery file and mark the load delivered.

    The load must be assigned to this driver and be in transit or
    delivered. The file is saved under the configured pod directory
    with a safe name built from the load reference, a timestamp and
    the original extension. Directory parts in the given filename
    are stripped, so no path traversal is possible. Creates a
    ProofOfDelivery row and writes an audit row with action
    driver.pod. Returns the ProofOfDelivery row.
    """
    driver, load = _assigned_load(db, user, load_id)
    if load.status not in ("in_transit", "delivered"):
        raise ValueError("Proof of delivery needs a load in transit or delivered")
    if not file_bytes:
        raise ValueError("Proof of delivery file is empty")
    base = os.path.basename(filename or "pod")
    extension = os.path.splitext(base)[1]
    extension = "".join(char for char in extension if char.isalnum() or char == ".")
    stamp = datetime.utcnow().strftime("%Y%m%d%H%M%S%f")
    safe_name = f"{load.reference}_{stamp}{extension}"
    pod_dir = Path(get_settings().pod_dir)
    pod_dir.mkdir(parents=True, exist_ok=True)
    file_path = pod_dir / safe_name
    file_path.write_bytes(file_bytes)
    if load.status != "delivered":
        _apply_status(load, "delivered")
    pod = ProofOfDelivery(
        load_id=load.id,
        driver_id=driver.id,
        signed_by=signed_by,
        note=note,
        file_path=str(file_path),
        delivered_at=datetime.utcnow(),
    )
    db.add(pod)
    db.commit()
    db.refresh(pod)
    db.refresh(load)
    log_action(
        db,
        user.id,
        "driver.pod",
        "load",
        load.id,
        None,
        {"driver_id": driver.id, "file_path": str(file_path)},
    )
    return pod
