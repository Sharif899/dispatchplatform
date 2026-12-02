"""Dashboard service: live summary, map data and load board.

Every function reads real rows from the database. No number here
is invented. Truck positions are simulated fleet data, as the
brief specifies, and every response labels them simulated.
"""

from datetime import datetime, timedelta

from sqlalchemy.orm import Session

from dispatchplatform.gps.simulator import HUBS
from dispatchplatform.models import (
    Assignment,
    AuditLog,
    Carrier,
    Driver,
    Hub,
    Load,
    Truck,
)

STALE_MINUTES = 5
MAP_TRUCK_LIMIT = 1000


def _iso(value):
    """Return an ISO timestamp string, or None when there is no value."""
    if value is None:
        return None
    return value.isoformat()


def _count_by_status(db: Session, model, column):
    """Return a dict of status to count for one table."""
    rows = db.query(column, _count(model)).group_by(column).all()
    return {status: count for status, count in rows if status is not None}


def _count(model):
    """Return a SQL count expression for the given model."""
    from sqlalchemy import func

    return func.count(model.id)


def get_summary(db: Session) -> dict:
    """Return the live fleet and load summary from the database."""
    now = datetime.utcnow()
    stale_cutoff = now - timedelta(minutes=STALE_MINUTES)
    trucks_by_status = _count_by_status(db, Truck, Truck.status)
    loads_by_status = _count_by_status(db, Load, Load.status)
    assigned_ids = db.query(Assignment.load_id).distinct().subquery()
    unmatched = (
        db.query(Load)
        .filter(Load.status == "posted")
        .filter(~Load.id.in_(db.query(assigned_ids.c.load_id)))
        .count()
    )
    stale = (
        db.query(Truck)
        .filter((Truck.last_update.is_(None)) | (Truck.last_update < stale_cutoff))
        .count()
    )
    audit_rows = (
        db.query(AuditLog)
        .order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
        .limit(10)
        .all()
    )
    recent_audit = []
    for row in audit_rows:
        recent_audit.append(
            {
                "action": row.action,
                "resource": row.resource,
                "user": row.user.username if row.user is not None else None,
                "time": _iso(row.created_at),
            }
        )
    return {
        "fleet_size": db.query(Truck).count(),
        "trucks_by_status": trucks_by_status,
        "loads_by_status": loads_by_status,
        "open_loads": db.query(Load).filter_by(status="posted").count(),
        "assigned_loads": db.query(Load).filter_by(status="assigned").count(),
        "in_transit_loads": db.query(Load).filter_by(status="in_transit").count(),
        "delivered_loads": db.query(Load).filter_by(status="delivered").count(),
        "unmatched_loads": unmatched,
        "stale_gps_count": stale,
        "carriers_active": db.query(Carrier).filter_by(active=True).count(),
        "drivers_available": db.query(Driver).filter_by(status="available").count(),
        "recent_audit": recent_audit,
        "simulated": True,
    }


def get_map_data(db: Session) -> dict:
    """Return hub and truck positions for the schematic map."""
    hubs = db.query(Hub).order_by(Hub.code).all()
    fallback = False
    hub_list = []
    if hubs:
        for hub in hubs:
            coords = HUBS.get(hub.code)
            hub_list.append(
                {
                    "code": hub.code,
                    "name": hub.name,
                    "lat": coords["lat"] if coords else None,
                    "lng": coords["lng"] if coords else None,
                    "is_pilot": hub.is_pilot,
                    "fallback": False,
                }
            )
    else:
        fallback = True
        for code in sorted(HUBS):
            info = HUBS[code]
            hub_list.append(
                {
                    "code": code,
                    "name": info["name"],
                    "lat": info["lat"],
                    "lng": info["lng"],
                    "is_pilot": info["is_pilot"],
                    "fallback": True,
                }
            )
    trucks = (
        db.query(Truck)
        .filter(Truck.lat.isnot(None), Truck.lng.isnot(None))
        .order_by(Truck.id)
        .limit(MAP_TRUCK_LIMIT)
        .all()
    )
    truck_list = []
    for truck in trucks:
        truck_list.append(
            {
                "unit_number": truck.unit_number,
                "carrier": truck.carrier.name if truck.carrier is not None else None,
                "lat": truck.lat,
                "lng": truck.lng,
                "speed_mph": truck.speed_mph,
                "heading": truck.heading,
                "status": truck.status,
                "last_update": _iso(truck.last_update),
                "simulated": True,
            }
        )
    return {
        "hubs": hub_list,
        "trucks": truck_list,
        "fallback_hubs": fallback,
        "simulated": True,
    }


def get_load_board(
    db: Session, status: str | None = None, limit: int = 100, offset: int = 0
) -> tuple[list[dict], int]:
    """Return the load board page and the total count before paging."""
    if limit < 1:
        limit = 1
    if limit > 1000:
        limit = 1000
    if offset < 0:
        offset = 0
    query = db.query(Load).order_by(Load.created_at.desc(), Load.id.desc())
    if status is not None:
        query = query.filter_by(status=status)
    total = query.count()
    rows = query.limit(limit).offset(offset).all()
    carrier_ids = {row.carrier_id for row in rows if row.carrier_id is not None}
    driver_ids = {row.driver_id for row in rows if row.driver_id is not None}
    carriers = {}
    if carrier_ids:
        for carrier in db.query(Carrier).filter(Carrier.id.in_(carrier_ids)).all():
            carriers[carrier.id] = carrier.name
    drivers = {}
    if driver_ids:
        for driver in db.query(Driver).filter(Driver.id.in_(driver_ids)).all():
            drivers[driver.id] = driver.name
    board = []
    for load in rows:
        carrier_name = carriers.get(load.carrier_id) if load.carrier_id else None
        driver_name = drivers.get(load.driver_id) if load.driver_id else None
        board.append(
            {
                "id": load.id,
                "reference": load.reference,
                "origin": load.origin,
                "destination": load.destination,
                "lane": load.lane,
                "weight_lbs": load.weight_lbs,
                "weight": load.weight_lbs,
                "rate_usd": load.rate_usd,
                "rate": load.rate_usd,
                "status": load.status,
                "carrier": carrier_name,
                "carrier_name": carrier_name,
                "driver": driver_name,
                "driver_name": driver_name,
                "created_at": _iso(load.created_at),
            }
        )
    return board, total
