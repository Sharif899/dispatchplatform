"""Auto matching engine: score a carrier, truck and driver for a
posted load, rank every candidate, and auto assign the best one
when it clears the threshold.

Every dimension scores 0 to 1 and is weighted into a total of 0
to 100. Lane is 30, rate is 20, capacity is 15, equipment is 15,
compliance is 10 and hours of service is 10. Four conditions are
hard gates that zero the total no matter what else the pair
offers, because the carrier genuinely cannot take the load: a
suspended carrier, a hazmat load with a carrier that does not
list hazmat equipment, a load on a lane the carrier does not run,
and a load priced more than 20 percent below the carrier rate
per mile. The other dimensions stay soft and shape the score
inside the gate.

The auto assign threshold defaults to 70.0 and can be changed
without a code deploy: set the DISPATCH_MATCHING_AUTO_THRESHOLD
environment variable to the new value, for example 80.0, and
restart the service. An invalid or missing value falls back to
the default. The threshold is read live on every match run, so a
restart picks up the new value.
"""

import json
import os
import time
from datetime import datetime
from types import SimpleNamespace

from sqlalchemy.orm import Session

from dispatchplatform.matching.seed import (
    DEFAULT_DISTANCE_MILES,
    LANE_DISTANCES,
)
from dispatchplatform.models import (
    Assignment,
    Carrier,
    Driver,
    Load,
    MatchAttempt,
    Truck,
)

AUTO_THRESHOLD_DEFAULT = 70.0

AUTO_THRESHOLD = AUTO_THRESHOLD_DEFAULT

WEIGHTS = {
    "lane": 30.0,
    "rate": 20.0,
    "capacity": 15.0,
    "equipment": 15.0,
    "compliance": 10.0,
    "hours": 10.0,
}

COMPLIANCE_SCORES = {
    "compliant": 1.0,
    "review": 0.5,
    "suspended": 0.0,
}

REASON_FOR_DIMENSION = {
    "lane": "no carrier in lane",
    "capacity": "capacity full",
    "equipment": "equipment mismatch",
    "rate": "rate below carrier minimum",
    "hours": "hours of service insufficient",
    "compliance": "no compliant carrier",
}

DIMENSION_ORDER = ["lane", "capacity", "equipment", "rate", "hours", "compliance"]


def get_auto_threshold() -> float:
    """Return the live auto assign threshold from the environment.

    Reads DISPATCH_MATCHING_AUTO_THRESHOLD on every call, so the
    value can change with a restart and no code deploy. Falls back
    to AUTO_THRESHOLD_DEFAULT when the variable is missing or is
    not a number, and clamps the result to 0 to 100.
    """
    raw = os.environ.get("DISPATCH_MATCHING_AUTO_THRESHOLD", "")
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return AUTO_THRESHOLD_DEFAULT
    return max(0.0, min(100.0, value))


def _parse_list(raw: str | None) -> list:
    """Parse a JSON list stored on a carrier, or return empty."""
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError):
        return []
    return parsed if isinstance(parsed, list) else []


def _rate_score(load: Load, carrier: Carrier) -> float:
    """Score the load rate against the carrier rate per mile.

    The load rate per mile is the load rate divided by the lane
    distance. A load that meets or beats the carrier rate scores
    1.0. The score falls linearly as the gap grows and reaches 0.0
    when the load rate is more than 20 percent below the carrier
    rate. A carrier with no rate minimum scores 1.0.
    """
    distance = LANE_DISTANCES.get(load.lane, DEFAULT_DISTANCE_MILES)
    load_rate_per_mile = load.rate_usd / distance if distance else 0.0
    carrier_rate = carrier.rate_per_mile or 0.0
    if carrier_rate <= 0:
        return 1.0
    gap = (carrier_rate - load_rate_per_mile) / carrier_rate
    if gap <= 0:
        return 1.0
    if gap >= 0.20:
        return 0.0
    return 1.0 - gap / 0.20


def _capacity_score(
    carrier: Carrier,
    truck: Truck | None,
    db: Session | None = None,
    available_trucks: int | None = None,
) -> float:
    """Score carrier capacity: 1.0 when a truck is free, else 0.0.

    Capacity is full when no truck of the carrier is free, that is
    no truck with status available. The count of free trucks is
    used when it is supplied or when a session is given, so the
    score reflects the whole fleet, not just the paired truck.
    """
    if available_trucks is not None:
        return 1.0 if available_trucks > 0 else 0.0
    if db is not None:
        free = (
            db.query(Truck)
            .filter_by(carrier_id=carrier.id, status="available")
            .count()
        )
        return 1.0 if free > 0 else 0.0
    return 1.0 if truck is not None and truck.status == "available" else 0.0


def _hours_score(driver: Driver | None) -> float:
    """Score hours of service from the driver hours remaining.

    8 or more hours scores 1.0, under 2 hours scores 0.0, and the
    score scales linearly between 2 and 8 hours. A missing driver
    scores 0.0.
    """
    if driver is None or driver.hos_hours_remaining is None:
        return 0.0
    hours = driver.hos_hours_remaining
    if hours >= 8:
        return 1.0
    if hours < 2:
        return 0.0
    return (hours - 2.0) / 6.0


def score_pair(
    load: Load,
    carrier: Carrier,
    truck: Truck | None,
    driver: Driver | None,
    db: Session | None = None,
    available_trucks: int | None = None,
) -> dict:
    """Score one carrier, truck and driver for one load.

    Returns a dict with the weighted total from 0 to 100 and a
    breakdown dict with each dimension scored 0 to 1. Four hard
    gates zero the total no matter what else the pair offers: a
    suspended carrier, a hazmat load with a carrier that does not
    list hazmat equipment, a load on a lane the carrier does not
    run, and a load priced more than 20 percent below the carrier
    rate per mile. A rate score of 0.0 only happens when the gap
    is 20 percent or more, so it is the rate gate.
    """
    lanes = _parse_list(carrier.lanes)
    equipment = _parse_list(carrier.equipment)
    lane_score = 1.0 if load.lane in lanes else 0.0
    rate_score = _rate_score(load, carrier)
    capacity_score = _capacity_score(carrier, truck, db, available_trucks)
    required = load.equipment_required or "dry_van"
    equipment_score = 1.0 if required in equipment else 0.0
    compliance_score = COMPLIANCE_SCORES.get(carrier.compliance_status, 0.0)
    hours_score = _hours_score(driver)
    breakdown = {
        "lane": lane_score,
        "rate": rate_score,
        "capacity": capacity_score,
        "equipment": equipment_score,
        "compliance": compliance_score,
        "hours": hours_score,
    }
    total = sum(WEIGHTS[name] * score for name, score in breakdown.items())
    if carrier.compliance_status == "suspended":
        total = 0.0
    if load.hazmat and "hazmat" not in equipment:
        total = 0.0
    if lane_score == 0.0:
        total = 0.0
    if rate_score == 0.0:
        total = 0.0
    return {"total": round(total, 2), "breakdown": breakdown}


def _unmatched_reason(load: Load, carrier: Carrier, result: dict) -> str:
    """Return the human readable reason a pair did not match.

    Hazmat and suspension are checked first because they zero the
    total on their own. The lane and rate gates are checked next,
    so a gated pair always reports its real blocker. Otherwise
    the reason comes from the lowest scoring dimension, so the
    dispatcher sees the real blocker.
    """
    equipment = _parse_list(carrier.equipment)
    if load.hazmat and "hazmat" not in equipment:
        return "hazmat needs manual review"
    if carrier.compliance_status == "suspended":
        return "no compliant carrier"
    breakdown = result["breakdown"]
    if breakdown["lane"] == 0.0:
        return "no carrier in lane"
    if breakdown["rate"] == 0.0:
        return "rate below carrier minimum"
    worst = min(DIMENSION_ORDER, key=lambda name: breakdown[name])
    if breakdown[worst] < 1.0:
        return REASON_FOR_DIMENSION[worst]
    return "below auto match threshold"


def _load_fleet_snapshot(db: Session) -> dict:
    """Load every free truck and driver once, grouped by carrier.

    A full matching run ranks 500 loads against the same fleet,
    so scanning all free trucks and drivers once per load would
    repeat the same work 500 times. The snapshot holds the light
    row tuples grouped by carrier, and auto_match removes a truck
    and driver from it when they are assigned, so the snapshot
    always matches the database during the run.
    """
    truck_rows = (
        db.query(Truck.id, Truck.carrier_id, Truck.unit_number)
        .filter_by(status="available")
        .order_by(Truck.id)
        .all()
    )
    driver_rows = (
        db.query(
            Driver.id,
            Driver.carrier_id,
            Driver.name,
            Driver.truck_id,
            Driver.hos_hours_remaining,
        )
        .filter_by(status="available")
        .order_by(Driver.id)
        .all()
    )
    trucks: dict[int, list] = {}
    for row in truck_rows:
        trucks.setdefault(row[1], []).append(row)
    drivers: dict[int, list] = {}
    for row in driver_rows:
        drivers.setdefault(row[1], []).append(row)
    return {"trucks": trucks, "drivers": drivers}


def rank_candidates(
    db: Session, load: Load, fleet: dict | None = None
) -> list[dict]:
    """Rank every usable carrier for a posted load, best first.

    Only active carriers with a free truck and a free driver are
    evaluated. Each entry carries the carrier, truck and driver
    ids and names, the total score and the breakdown. Carriers
    that score below the threshold carry the reason they fell
    short, so a dispatcher can see why. A fleet snapshot from
    _load_fleet_snapshot may be passed to avoid rescanning the
    fleet on every load of a full run; without one the free fleet
    is read from the database.
    """
    threshold = get_auto_threshold()
    carriers = db.query(Carrier).filter_by(active=True).all()
    if fleet is None:
        fleet = _load_fleet_snapshot(db)
    trucks_by_carrier = fleet["trucks"]
    drivers_by_carrier = fleet["drivers"]
    ranked = []
    for carrier in carriers:
        free_trucks = trucks_by_carrier.get(carrier.id, [])
        free_drivers = drivers_by_carrier.get(carrier.id, [])
        if not free_trucks or not free_drivers:
            continue
        truck_row = free_trucks[0]
        driver_row = next(
            (item for item in free_drivers if item[3] == truck_row[0]),
            free_drivers[0],
        )
        truck = SimpleNamespace(
            id=truck_row[0], unit_number=truck_row[2], status="available"
        )
        driver = SimpleNamespace(
            id=driver_row[0],
            name=driver_row[2],
            hos_hours_remaining=driver_row[4],
        )
        result = score_pair(
            load,
            carrier,
            truck,
            driver,
            available_trucks=len(free_trucks),
        )
        total = result["total"]
        ranked.append(
            {
                "carrier_id": carrier.id,
                "carrier_name": carrier.name,
                "truck_id": truck_row[0],
                "truck_unit_number": truck_row[2],
                "driver_id": driver_row[0],
                "driver_name": driver_row[2],
                "total": total,
                "breakdown": result["breakdown"],
                "reason": (
                    _unmatched_reason(load, carrier, result)
                    if total < threshold
                    else None
                ),
            }
        )
    ranked.sort(key=lambda item: item["total"], reverse=True)
    return ranked


def _record_attempt(
    db: Session,
    load: Load,
    matched: bool,
    carrier_id: int | None = None,
    truck_id: int | None = None,
    driver_id: int | None = None,
    score: float | None = None,
    reason: str | None = None,
) -> MatchAttempt:
    """Write one MatchAttempt row without committing."""
    attempt = MatchAttempt(
        load_id=load.id,
        carrier_id=carrier_id,
        truck_id=truck_id,
        driver_id=driver_id,
        score=score,
        matched=matched,
        reason=reason,
        created_at=datetime.utcnow(),
    )
    db.add(attempt)
    return attempt


def auto_match(
    db: Session, load: Load, fleet: dict | None = None
) -> Assignment | None:
    """Auto assign the best candidate for a load, or None.

    A load that is already assigned is skipped and its existing
    assignment is returned, so matching twice never duplicates an
    assignment. When the best candidate clears the threshold an
    Assignment is created, the load moves to assigned, the truck
    and driver move to on load, and a matched attempt is recorded.
    Otherwise an unmatched attempt is recorded with the best
    candidate and the reason, and None is returned. A fleet
    snapshot may be passed for a full run; the assigned truck and
    driver are removed from it so later loads see fresh capacity.
    """
    if load.status == "assigned":
        return (
            db.query(Assignment)
            .filter_by(load_id=load.id)
            .order_by(Assignment.id.desc())
            .first()
        )
    if load.status != "posted":
        return None
    candidates = rank_candidates(db, load, fleet=fleet)
    best = candidates[0] if candidates else None
    threshold = get_auto_threshold()
    if best is not None and best["total"] >= threshold:
        truck = db.query(Truck).filter_by(id=best["truck_id"]).first()
        driver = db.query(Driver).filter_by(id=best["driver_id"]).first()
        assignment = Assignment(
            load_id=load.id,
            carrier_id=best["carrier_id"],
            truck_id=best["truck_id"],
            driver_id=best["driver_id"],
            matched_by="auto",
            match_score=best["total"],
            matched_at=datetime.utcnow(),
        )
        db.add(assignment)
        load.carrier_id = best["carrier_id"]
        load.truck_id = best["truck_id"]
        load.driver_id = best["driver_id"]
        load.status = "assigned"
        if truck is not None:
            truck.status = "on_load"
        if driver is not None:
            driver.status = "on_load"
        if fleet is not None:
            fleet["trucks"][best["carrier_id"]] = [
                row
                for row in fleet["trucks"].get(best["carrier_id"], [])
                if row[0] != best["truck_id"]
            ]
            fleet["drivers"][best["carrier_id"]] = [
                row
                for row in fleet["drivers"].get(best["carrier_id"], [])
                if row[0] != best["driver_id"]
            ]
        _record_attempt(
            db,
            load,
            True,
            carrier_id=best["carrier_id"],
            truck_id=best["truck_id"],
            driver_id=best["driver_id"],
            score=best["total"],
            reason=None,
        )
        db.commit()
        db.refresh(assignment)
        return assignment
    if best is not None:
        reason = best["reason"] or _unmatched_reason(
            load,
            db.query(Carrier).filter_by(id=best["carrier_id"]).first(),
            {"total": best["total"], "breakdown": best["breakdown"]},
        )
        _record_attempt(
            db,
            load,
            False,
            carrier_id=best["carrier_id"],
            truck_id=best["truck_id"],
            driver_id=best["driver_id"],
            score=best["total"],
            reason=reason,
        )
    else:
        _record_attempt(db, load, False, reason="no compliant carrier")
    db.commit()
    return None


def run_matching(db: Session) -> dict:
    """Run auto matching over every posted load, in created order.

    Returns a report computed from the real run: total posted,
    matched count, unmatched count, match rate as a float, the
    unmatched reasons breakdown, and the matching wall time in ms.
    """
    start = time.perf_counter()
    posted = (
        db.query(Load)
        .filter_by(status="posted")
        .order_by(Load.created_at, Load.id)
        .all()
    )
    total = len(posted)
    matched = 0
    reasons: dict[str, int] = {}
    fleet = _load_fleet_snapshot(db)
    for load in posted:
        assignment = auto_match(db, load, fleet=fleet)
        if assignment is not None:
            matched += 1
            continue
        attempt = (
            db.query(MatchAttempt)
            .filter_by(load_id=load.id, matched=False)
            .order_by(MatchAttempt.id.desc())
            .first()
        )
        reason = "no compliant carrier"
        if attempt is not None and attempt.reason:
            reason = attempt.reason
        reasons[reason] = reasons.get(reason, 0) + 1
    unmatched = total - matched
    elapsed_ms = (time.perf_counter() - start) * 1000.0
    return {
        "total": total,
        "matched": matched,
        "unmatched": unmatched,
        "match_rate": (matched / total) if total else 0.0,
        "reasons": reasons,
        "matching_ms": round(elapsed_ms, 1),
    }
