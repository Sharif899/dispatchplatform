"""Matching service: single load matching, manual override and the
match report.

Every match outcome is recorded as a MatchAttempt row and every
sensitive action is written to the audit log, so the report and
the audit trail both read real recorded data.
"""

from collections import Counter

from sqlalchemy.orm import Session

from dispatchplatform.auth.audit import log_action
from dispatchplatform.matching import engine as matching_engine
from dispatchplatform.models import (
    Assignment,
    Carrier,
    Driver,
    Load,
    MatchAttempt,
    Truck,
)


def match_single_load(
    db: Session, load_id: int, user_id: int | None = None, ip: str | None = None
) -> tuple[Assignment | None, dict | None]:
    """Match one load and audit the run.

    Raises LookupError when the load is missing. Returns a tuple
    of the Assignment when the load auto assigned, else None, plus
    the best candidate dict when one was found, else None. The
    audit action is matching.auto when it assigns and
    matching.run when it does not.
    """
    load = db.query(Load).filter_by(id=load_id).first()
    if load is None:
        raise LookupError("Load not found")
    candidates = matching_engine.rank_candidates(db, load)
    best = candidates[0] if candidates else None
    assignment = matching_engine.auto_match(db, load)
    log_action(
        db,
        user_id,
        "matching.auto" if assignment is not None else "matching.run",
        "load",
        load.id,
        ip,
        {
            "matched": assignment is not None,
            "score": best["total"] if best is not None else None,
            "reason": best["reason"] if best is not None else None,
        },
    )
    return assignment, best


def override_assign(
    db: Session,
    load_id: int,
    carrier_id: int,
    truck_id: int,
    driver_id: int,
    reason: str,
    user_id: int | None = None,
    ip: str | None = None,
) -> Assignment:
    """Assign a load by hand, with a required reason.

    Raises ValueError when the reason is empty, when the load is
    not posted, when the truck or driver does not belong to the
    carrier, or when the truck or driver is not free. Raises
    LookupError when the load, carrier, truck or driver is
    missing. The assignment is recorded as manual, the load moves
    to assigned, and the override is written to the audit log.
    """
    if reason is None or not str(reason).strip():
        raise ValueError("Reason is required")
    load = db.query(Load).filter_by(id=load_id).first()
    if load is None:
        raise LookupError("Load not found")
    if load.status != "posted":
        raise ValueError("Load is not posted")
    carrier = db.query(Carrier).filter_by(id=carrier_id).first()
    if carrier is None:
        raise LookupError("Carrier not found")
    truck = db.query(Truck).filter_by(id=truck_id).first()
    if truck is None:
        raise LookupError("Truck not found")
    driver = db.query(Driver).filter_by(id=driver_id).first()
    if driver is None:
        raise LookupError("Driver not found")
    if truck.carrier_id != carrier.id:
        raise ValueError("Truck does not belong to the carrier")
    if driver.carrier_id != carrier.id:
        raise ValueError("Driver does not belong to the carrier")
    if truck.status != "available":
        raise ValueError("Truck is not available")
    if driver.status != "available":
        raise ValueError("Driver is not available")
    assignment = Assignment(
        load_id=load.id,
        carrier_id=carrier.id,
        truck_id=truck.id,
        driver_id=driver.id,
        matched_by="manual",
        match_score=None,
    )
    db.add(assignment)
    load.carrier_id = carrier.id
    load.truck_id = truck.id
    load.driver_id = driver.id
    load.status = "assigned"
    truck.status = "on_load"
    driver.status = "on_load"
    db.add(
        MatchAttempt(
            load_id=load.id,
            carrier_id=carrier.id,
            truck_id=truck.id,
            driver_id=driver.id,
            score=None,
            matched=True,
            reason=reason,
        )
    )
    db.commit()
    db.refresh(assignment)
    log_action(
        db,
        user_id,
        "matching.override",
        "load",
        load.id,
        ip,
        {
            "carrier_id": carrier.id,
            "truck_id": truck.id,
            "driver_id": driver.id,
            "reason": reason,
        },
    )
    return assignment


def get_match_report(db: Session) -> dict:
    """Return the match report from recorded MatchAttempt rows.

    Counts total attempts, matched and unmatched attempts, the
    match rate as a float, and the unmatched reasons breakdown.
    """
    attempts = db.query(MatchAttempt).all()
    total = len(attempts)
    matched = sum(1 for item in attempts if item.matched)
    unmatched = total - matched
    reasons = Counter(
        item.reason
        for item in attempts
        if not item.matched and item.reason is not None
    )
    return {
        "total_attempts": total,
        "matched": matched,
        "unmatched": unmatched,
        "match_rate": (matched / total) if total else 0.0,
        "reasons": dict(reasons),
    }
