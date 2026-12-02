"""GPS ingestion service: validate, store and report fixes.

A fix is one GPS reading for one truck. Ingestion is idempotent on
truck id plus recorded time: sending the same fix twice stores one
Position row. Ingestion durations are kept in a ring buffer of the
last 1000 fixes so stats can report real p50 and p95 latencies.
"""

from collections import deque
from datetime import datetime
from time import perf_counter

from dispatchplatform.models import Position, Truck

MAX_BATCH_FIXES = 1000

_ingest_durations = deque(maxlen=1000)
_query_durations = deque(maxlen=1000)
_total_ingested = 0
_last_ingestion_at = None


def reset_stats():
    """Clear the ingestion counters and latency buffers, for tests."""
    global _total_ingested, _last_ingestion_at
    _ingest_durations.clear()
    _query_durations.clear()
    _total_ingested = 0
    _last_ingestion_at = None


def _percentile(values, pct):
    """Return the pct percentile of a list of numbers, or None."""
    if not values:
        return None
    ordered = sorted(values)
    rank = (pct / 100.0) * (len(ordered) - 1)
    low = int(rank)
    high = min(low + 1, len(ordered) - 1)
    frac = rank - low
    return ordered[low] + frac * (ordered[high] - ordered[low])


def _record_ingest(duration_ms, recorded_at):
    """Count one newly stored fix and record its duration."""
    global _total_ingested, _last_ingestion_at
    _ingest_durations.append(duration_ms)
    _total_ingested += 1
    _last_ingestion_at = recorded_at


def record_query_duration(duration_ms):
    """Record one measured database query duration in milliseconds."""
    _query_durations.append(duration_ms)


def _validate_fix(lat, lng, speed_mph, heading):
    """Raise ValueError with a clear message when a fix is invalid."""
    try:
        lat_ok = lat is not None and -90 <= lat <= 90
    except TypeError:
        lat_ok = False
    if not lat_ok:
        raise ValueError("Latitude out of range")
    try:
        lng_ok = lng is not None and -180 <= lng <= 180
    except TypeError:
        lng_ok = False
    if not lng_ok:
        raise ValueError("Longitude out of range")
    try:
        speed_ok = speed_mph is not None and speed_mph >= 0
    except TypeError:
        speed_ok = False
    if not speed_ok:
        raise ValueError("Speed must be zero or more")
    try:
        heading_ok = heading is not None and 0 <= heading <= 360
    except TypeError:
        heading_ok = False
    if not heading_ok:
        raise ValueError("Heading out of range")


def _parse_recorded_at(recorded_at):
    """Return a datetime, parsing an ISO string when one is given."""
    if recorded_at is None:
        return datetime.utcnow()
    if isinstance(recorded_at, str):
        return datetime.fromisoformat(recorded_at)
    return recorded_at


def _store_fix(db, truck_id, lat, lng, speed_mph, heading, recorded_at):
    """Validate and store one fix, flushing but not committing.

    Returns the Position row and True when a new row was stored, or
    the existing row and False when the fix was already stored.
    """
    _validate_fix(lat, lng, speed_mph, heading)
    recorded_at = _parse_recorded_at(recorded_at)
    truck = db.query(Truck).filter_by(id=truck_id).first()
    if truck is None:
        raise LookupError("Truck not found")
    existing = (
        db.query(Position)
        .filter_by(truck_id=truck_id, recorded_at=recorded_at)
        .first()
    )
    if existing is not None:
        return existing, False
    truck.lat = lat
    truck.lng = lng
    truck.speed_mph = speed_mph
    truck.heading = heading
    truck.last_update = recorded_at
    position = Position(
        truck_id=truck_id,
        lat=lat,
        lng=lng,
        speed_mph=speed_mph,
        heading=heading,
        recorded_at=recorded_at,
    )
    db.add(position)
    db.flush()
    return position, True


def ingest_fix(db, truck_id, lat, lng, speed_mph, heading, recorded_at=None):
    """Store one GPS fix and update the truck latest position.

    Raises ValueError on bad input and LookupError when the truck
    does not exist. A fix with the same truck id and recorded time
    as an existing row returns that row without a duplicate insert.
    Returns the Position row.
    """
    start = perf_counter()
    position, created = _store_fix(
        db, truck_id, lat, lng, speed_mph, heading, recorded_at
    )
    db.commit()
    if created:
        _record_ingest((perf_counter() - start) * 1000.0, position.recorded_at)
    return position


def ingest_batch(db, fixes):
    """Store a batch of fixes, up to 1000 in one call.

    Each fix is a dict with truck id, lat, lng, speed, heading and
    an optional recorded time. Valid fixes are stored, invalid ones
    are rejected one by one with an index and a reason. Returns a
    dict with accepted, rejected, errors and processing time in ms.
    """
    if len(fixes) > MAX_BATCH_FIXES:
        raise ValueError("Batch has more than 1000 fixes")
    start = perf_counter()
    accepted = 0
    errors = []
    for index, fix in enumerate(fixes):
        fix_start = perf_counter()
        try:
            truck_id = fix["truck_id"]
            lat = fix["lat"]
            lng = fix["lng"]
            speed_mph = fix["speed_mph"]
            heading = fix["heading"]
            recorded_at = fix.get("recorded_at")
        except (KeyError, TypeError, AttributeError):
            errors.append({"index": index, "reason": "Missing field in fix"})
            continue
        try:
            position, created = _store_fix(
                db, truck_id, lat, lng, speed_mph, heading, recorded_at
            )
        except (ValueError, LookupError) as exc:
            errors.append({"index": index, "reason": str(exc)})
            continue
        if created:
            _record_ingest(
                (perf_counter() - fix_start) * 1000.0,
                position.recorded_at,
            )
        accepted += 1
    db.commit()
    processing_ms = (perf_counter() - start) * 1000.0
    return {
        "accepted": accepted,
        "rejected": len(errors),
        "errors": errors,
        "processing_ms": processing_ms,
    }


def get_latest_position(db, truck_id):
    """Return the Truck row for one truck, or raise LookupError."""
    truck = db.query(Truck).filter_by(id=truck_id).first()
    if truck is None:
        raise LookupError("Truck not found")
    return truck


def get_all_latest_positions(db, status=None, limit=100, offset=0):
    """Return latest truck positions, paginated, plus the total count.

    Trucks are ordered by unit number. When a status is given only
    trucks with that status are returned. Returns a tuple of the
    truck rows and the total count before pagination.
    """
    query = db.query(Truck).order_by(Truck.unit_number)
    if status is not None:
        query = query.filter_by(status=status)
    total = query.count()
    rows = query.limit(limit).offset(offset).all()
    return rows, total


def get_ingestion_stats(db=None):
    """Return ingestion stats with real measured latencies.

    Percentiles are None when no fixes or no queries have been
    measured yet. Fleet size is counted from the database when a
    session is passed, else None.
    """
    fleet_size = None
    if db is not None:
        fleet_size = db.query(Truck).count()
    return {
        "total_fixes_ingested": _total_ingested,
        "p50_ingest_ms": _percentile(list(_ingest_durations), 50),
        "p95_ingest_ms": _percentile(list(_ingest_durations), 95),
        "p50_query_ms": _percentile(list(_query_durations), 50),
        "p95_query_ms": _percentile(list(_query_durations), 95),
        "fleet_size": fleet_size,
        "last_ingestion_at": (
            _last_ingestion_at.isoformat() if _last_ingestion_at else None
        ),
    }
