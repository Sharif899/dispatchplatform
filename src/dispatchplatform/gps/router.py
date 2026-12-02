"""GPS endpoints: ingest fixes, read positions, seed and tick the fleet.

All data served here is simulated and every response says so. All
endpoints require auth. Ingestion and reads allow dispatcher and
admin. Seeding allows admin only. A driver role gets 403 on every
GPS endpoint. One fix is never written to the audit log: at fleet
scale that would flood the log. Seed and tick are audited because a
human asked for them.
"""

from datetime import datetime
from time import perf_counter

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.orm import Session

from dispatchplatform.auth import (
    get_client_ip,
    log_action,
    require_admin,
    require_dispatcher,
)
from dispatchplatform.auth.rate_limit import limiter
from dispatchplatform.config import get_settings
from dispatchplatform.db import get_session
from dispatchplatform.gps import service
from dispatchplatform.gps.simulator import generate_fleet, step_fleet
from dispatchplatform.models import (
    Carrier,
    Driver,
    Hub,
    Position,
    Truck,
    User,
)

router = APIRouter(prefix="/gps", tags=["gps"])


class FixIn(BaseModel):
    """Body for one GPS fix."""

    truck_id: int = Field(gt=0)
    lat: float
    lng: float
    speed_mph: float
    heading: float
    recorded_at: datetime | None = None

    @field_validator("lat")
    @classmethod
    def check_lat(cls, value: float) -> float:
        if not -90 <= value <= 90:
            raise ValueError("Latitude out of range")
        return value

    @field_validator("lng")
    @classmethod
    def check_lng(cls, value: float) -> float:
        if not -180 <= value <= 180:
            raise ValueError("Longitude out of range")
        return value

    @field_validator("speed_mph")
    @classmethod
    def check_speed(cls, value: float) -> float:
        if value < 0:
            raise ValueError("Speed must be zero or more")
        return value

    @field_validator("heading")
    @classmethod
    def check_heading(cls, value: float) -> float:
        if not 0 <= value <= 360:
            raise ValueError("Heading out of range")
        return value


class SeedIn(BaseModel):
    """Body for seeding the simulated fleet."""

    n_trucks: int = Field(default=8000, ge=1, le=20000)
    seed: int = Field(default=42)
    force: bool = Field(default=False)


class TickIn(BaseModel):
    """Body for advancing the simulated fleet."""

    seconds: int = Field(default=60, ge=1, le=3600)


def _default_limit() -> str:
    """Read the per minute default limit from settings at request time."""
    return f"{get_settings().rate_limit_per_minute}/minute"


def _truck_view(truck: Truck) -> dict:
    """Return the public view of one truck latest position."""
    return {
        "truck_id": truck.id,
        "unit_number": truck.unit_number,
        "carrier": truck.carrier.name if truck.carrier is not None else None,
        "lat": truck.lat,
        "lng": truck.lng,
        "speed_mph": truck.speed_mph,
        "heading": truck.heading,
        "last_update": truck.last_update,
        "status": truck.status,
        "simulated": True,
    }


@router.post("/positions")
@limiter.limit(_default_limit)
def ingest_position(
    request: Request,
    body: FixIn,
    user: User = Depends(require_dispatcher),
    db: Session = Depends(get_session),
):
    """Store one GPS fix. Dispatcher or admin only."""
    start = perf_counter()
    try:
        position = service.ingest_fix(
            db,
            body.truck_id,
            body.lat,
            body.lng,
            body.speed_mph,
            body.heading,
            body.recorded_at,
        )
    except LookupError:
        raise HTTPException(status_code=404, detail="Truck not found")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    truck = db.query(Truck).filter_by(id=body.truck_id).first()
    processing_ms = (perf_counter() - start) * 1000.0
    return {
        "truck_id": position.truck_id,
        "unit_number": truck.unit_number,
        "lat": position.lat,
        "lng": position.lng,
        "speed_mph": position.speed_mph,
        "heading": position.heading,
        "recorded_at": position.recorded_at,
        "simulated": True,
        "processing_ms": processing_ms,
    }


@router.post("/positions/batch")
@limiter.limit("600/minute")
def ingest_batch_positions(
    request: Request,
    fixes: list[FixIn] = Body(..., max_length=1000),
    user: User = Depends(require_dispatcher),
    db: Session = Depends(get_session),
):
    """Store a batch of GPS fixes, up to 1000. Dispatcher or admin only."""
    try:
        result = service.ingest_batch(db, [fix.model_dump() for fix in fixes])
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    result["simulated"] = True
    return result


@router.get("/trucks/{truck_id}/position")
def latest_position(
    truck_id: int,
    request: Request,
    user: User = Depends(require_dispatcher),
    db: Session = Depends(get_session),
):
    """Return the latest known position for one truck."""
    start = perf_counter()
    try:
        truck = service.get_latest_position(db, truck_id)
    except LookupError:
        raise HTTPException(status_code=404, detail="Truck not found")
    service.record_query_duration((perf_counter() - start) * 1000.0)
    return _truck_view(truck)


@router.get("/trucks")
def list_positions(
    request: Request,
    status: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
    user: User = Depends(require_dispatcher),
    db: Session = Depends(get_session),
):
    """Return latest positions, paginated, with an optional status filter."""
    start = perf_counter()
    trucks, total = service.get_all_latest_positions(
        db, status=status, limit=limit, offset=offset
    )
    service.record_query_duration((perf_counter() - start) * 1000.0)
    return {
        "total": total,
        "limit": limit,
        "offset": offset,
        "trucks": [_truck_view(truck) for truck in trucks],
        "simulated": True,
    }


@router.get("/stats")
def ingestion_stats(
    request: Request,
    user: User = Depends(require_dispatcher),
    db: Session = Depends(get_session),
):
    """Return ingestion stats with live measured latencies."""
    start = perf_counter()
    fleet_size = db.query(Truck).count()
    db.query(Truck).order_by(Truck.unit_number).limit(100).all()
    service.record_query_duration((perf_counter() - start) * 1000.0)
    stats = service.get_ingestion_stats(db)
    return {
        "total_fixes_ingested": stats["total_fixes_ingested"],
        "fleet_size": fleet_size,
        "p50_ingest_ms": stats["p50_ingest_ms"],
        "p95_ingest_ms": stats["p95_ingest_ms"],
        "p50_query_ms": stats["p50_query_ms"],
        "p95_query_ms": stats["p95_query_ms"],
        "last_ingestion_at": stats["last_ingestion_at"],
        "simulated": True,
    }


@router.post("/simulate/seed")
def seed_fleet(
    request: Request,
    body: SeedIn = SeedIn(),
    admin: User = Depends(require_admin),
    db: Session = Depends(get_session),
):
    """Seed the simulated fleet. Admin only. Idempotent without force."""
    if body.force:
        db.query(Position).delete()
        db.query(Driver).delete()
        db.query(Truck).delete()
        db.query(Carrier).delete()
        db.query(Hub).delete()
        db.commit()
        counts = generate_fleet(db, n=body.n_trucks, seed=body.seed)
    elif db.query(Truck).count() > 0:
        counts = {
            "hubs_created": db.query(Hub).count(),
            "carriers_created": db.query(Carrier).count(),
            "trucks_created": db.query(Truck).count(),
            "drivers_created": db.query(Driver).count(),
        }
    else:
        counts = generate_fleet(db, n=body.n_trucks, seed=body.seed)
    log_action(
        db,
        admin.id,
        "gps.seed",
        "gps",
        None,
        get_client_ip(request),
        {"n_trucks": body.n_trucks, "seed": body.seed, "force": body.force, **counts},
    )
    return {**counts, "simulated": True}


@router.post("/simulate/tick")
def tick_fleet(
    request: Request,
    body: TickIn = TickIn(),
    user: User = Depends(require_dispatcher),
    db: Session = Depends(get_session),
):
    """Advance the simulated fleet by the given seconds."""
    moved = step_fleet(db, body.seconds)
    log_action(
        db,
        user.id,
        "gps.tick",
        "gps",
        None,
        get_client_ip(request),
        {"seconds": body.seconds, "trucks_moved": moved},
    )
    return {"trucks_moved": moved, "seconds": body.seconds, "simulated": True}
