"""Staging fleet simulator for the GPS service.

This module produces the staging fleet the brief specifies: 8,000
simulated trucks over 6 hubs and 10 lanes, deterministic by seed.
Every truck, carrier, driver and position it produces is simulated,
and all simulated positions are labelled simulated in API responses
and in docs, so staging data is never mistaken for live fleet data.

The fleet is deterministic: generate_fleet with the same seed always
produces the same hubs, carriers, trucks, drivers and positions.
"""

import json
import math
import random
from datetime import datetime

from sqlalchemy.orm import joinedload

from dispatchplatform.models import Carrier, Driver, Hub, Position, Truck

MILES_PER_DEGREE_LAT = 69.0

HUBS = {
    "CHI": {
        "name": "Chicago Hub",
        "city": "Chicago",
        "state": "Illinois",
        "lat": 41.8781,
        "lng": -87.6298,
        "is_pilot": False,
    },
    "JOL": {
        "name": "Joliet Hub",
        "city": "Joliet",
        "state": "Illinois",
        "lat": 41.5250,
        "lng": -88.0817,
        "is_pilot": True,
    },
    "RFD": {
        "name": "Rockford Hub",
        "city": "Rockford",
        "state": "Illinois",
        "lat": 42.2711,
        "lng": -89.0940,
        "is_pilot": False,
    },
    "PIA": {
        "name": "Peoria Hub",
        "city": "Peoria",
        "state": "Illinois",
        "lat": 40.6936,
        "lng": -89.5890,
        "is_pilot": False,
    },
    "GYY": {
        "name": "Gary Hub",
        "city": "Gary",
        "state": "Indiana",
        "lat": 41.5934,
        "lng": -87.3464,
        "is_pilot": False,
    },
    "MKE": {
        "name": "Milwaukee Hub",
        "city": "Milwaukee",
        "state": "Wisconsin",
        "lat": 43.0389,
        "lng": -87.9065,
        "is_pilot": False,
    },
}

LANES = [
    "CHI-JOL",
    "JOL-CHI",
    "CHI-RFD",
    "RFD-CHI",
    "JOL-MKE",
    "MKE-JOL",
    "CHI-PIA",
    "PIA-CHI",
    "JOL-GYY",
    "GYY-JOL",
]

EQUIPMENT_TYPES = ["dry_van", "reefer", "flatbed"]

DRIVER_FIRST_NAMES = [
    "James", "Maria", "Robert", "Aisha", "David", "Priya", "Michael",
    "Sofia", "Daniel", "Grace", "Kevin", "Fatima", "Brian", "Elena",
    "Marcus", "Nina", "Carlos", "Hannah", "Victor", "Lena",
]

DRIVER_LAST_NAMES = [
    "Carter", "Santos", "Kim", "Okafor", "Nguyen", "Patel", "Brooks",
    "Reyes", "Johnson", "Adeyemi", "Smith", "Garcia", "Meyer",
    "Kowalski", "Diallo", "Novak", "Hassan", "Fischer", "Lopez",
    "Mensah",
]


def _lane_endpoints(lane):
    """Return the origin and destination hub dicts for a lane string."""
    origin, dest = lane.split("-")
    return HUBS[origin], HUBS[dest]


def _build_lane_geometry():
    """Precompute each lane as a vector in miles, once at import.

    The tick loop runs this math for 8,000 trucks, so the geometry
    is computed once here instead of once per truck per lane.
    """
    geometry = {}
    for lane in LANES:
        origin, dest = _lane_endpoints(lane)
        mean_lat = math.radians((origin["lat"] + dest["lat"]) / 2.0)
        scale_lng = MILES_PER_DEGREE_LAT * math.cos(mean_lat)
        ax = origin["lng"] * scale_lng
        ay = origin["lat"] * MILES_PER_DEGREE_LAT
        bx = dest["lng"] * scale_lng
        by = dest["lat"] * MILES_PER_DEGREE_LAT
        dx = bx - ax
        dy = by - ay
        geometry[lane] = {
            "ax": ax,
            "ay": ay,
            "dx": dx,
            "dy": dy,
            "length": math.hypot(dx, dy),
            "bearing": (math.degrees(math.atan2(dx, dy)) + 360.0) % 360.0,
            "origin_lat": origin["lat"],
            "origin_lng": origin["lng"],
            "dest_lat": dest["lat"],
            "dest_lng": dest["lng"],
            "scale_lng": scale_lng,
        }
    return geometry


_LANE_GEOM = _build_lane_geometry()


def _lane_length_miles(lane):
    """Return the length of a lane in miles."""
    return _LANE_GEOM[lane]["length"]


def _lane_bearing(lane):
    """Return the compass bearing of a lane in degrees, 0 to 360."""
    return _LANE_GEOM[lane]["bearing"]


def _point_on_lane(lane, fraction):
    """Return the lat and lng at a fraction along a lane, 0 to 1."""
    geom = _LANE_GEOM[lane]
    lat = geom["origin_lat"] + fraction * (geom["dest_lat"] - geom["origin_lat"])
    lng = geom["origin_lng"] + fraction * (geom["dest_lng"] - geom["origin_lng"])
    return lat, lng


def _locate_on_lanes(truck, lanes):
    """Find the lane a truck sits on and its fraction along that lane.

    The truck position is projected onto each of its carrier lanes.
    The lane with the smallest distance wins, with the truck heading
    used to tell apart lanes that share the same road in opposite
    directions. Returns a lane string and fraction.
    """
    best = None
    best_score = None
    for lane in lanes:
        geom = _LANE_GEOM[lane]
        ax = geom["ax"]
        ay = geom["ay"]
        dx = geom["dx"]
        dy = geom["dy"]
        px = truck.lng * geom["scale_lng"]
        py = truck.lat * MILES_PER_DEGREE_LAT
        seg_len_sq = dx * dx + dy * dy
        fraction = ((px - ax) * dx + (py - ay) * dy) / seg_len_sq
        fraction = max(0.0, min(1.0, fraction))
        cx = ax + fraction * dx
        cy = ay + fraction * dy
        distance = math.hypot(px - cx, py - cy)
        bearing = geom["bearing"]
        heading = truck.heading or 0.0
        align = 1.0 - math.cos(math.radians(bearing - heading))
        score = distance + align * 0.5
        if best_score is None or score < best_score:
            best_score = score
            best = (lane, fraction)
    return best


def generate_fleet(session, n=8000, seed=42):
    """Create the simulated fleet: 6 hubs, 40 carriers, n trucks.

    Hubs and carriers are created only when they do not exist yet.
    Trucks are created until the fleet holds n trucks, so calling
    this twice with the same seed does not duplicate the fleet.
    Drivers are created one per new truck, with the same status as
    the truck. Returns a dict with the counts created in this call.
    All data is simulated.
    """
    rng = random.Random(seed)
    hubs_created = 0
    hub_rows = {}
    for code, info in HUBS.items():
        hub = session.query(Hub).filter_by(code=code).first()
        if hub is None:
            hub = Hub(
                code=code,
                name=info["name"],
                city=info["city"],
                state=info["state"],
                timezone="America/Chicago",
                is_pilot=info["is_pilot"],
                status="active",
            )
            session.add(hub)
            hubs_created += 1
        hub_rows[code] = hub
    session.flush()

    carriers_created = 0
    carrier_rows = []
    for i in range(1, 41):
        mc_number = f"MC-{100000 + i}"
        carrier = session.query(Carrier).filter_by(mc_number=mc_number).first()
        if carrier is None:
            lanes = rng.sample(LANES, rng.randint(2, 4))
            equipment = rng.sample(EQUIPMENT_TYPES, rng.randint(1, 2))
            carrier = Carrier(
                name=f"Carrier {i:02d}",
                mc_number=mc_number,
                lanes=json.dumps(lanes),
                equipment=json.dumps(equipment),
                capacity_trucks=rng.randint(150, 250),
                rate_per_mile=round(rng.uniform(2.10, 3.40), 2),
                compliance_status="review" if i % 10 == 0 else "compliant",
                active=True,
            )
            session.add(carrier)
            carriers_created += 1
        carrier_rows.append(carrier)
    session.flush()

    existing_trucks = session.query(Truck).count()
    to_create = max(0, n - existing_trucks)
    hub_codes = list(HUBS.keys())
    now = datetime.utcnow()
    trucks = []
    for k in range(to_create):
        idx = existing_trucks + k
        carrier = carrier_rows[idx % len(carrier_rows)]
        carrier_lanes = json.loads(carrier.lanes)
        lane = rng.choice(carrier_lanes)
        fraction = rng.random()
        lat, lng = _point_on_lane(lane, fraction)
        truck = Truck(
            unit_number=f"UNIT-{idx + 1:05d}",
            carrier_id=carrier.id,
            hub_id=hub_rows[rng.choice(hub_codes)].id,
            status=rng.choice(["available", "on_load"]),
            lat=lat,
            lng=lng,
            speed_mph=round(rng.uniform(55, 65), 1),
            heading=_lane_bearing(lane),
            last_update=now,
        )
        trucks.append(truck)
    session.add_all(trucks)
    session.flush()

    drivers = []
    for k, truck in enumerate(trucks):
        idx = existing_trucks + k
        carrier = carrier_rows[idx % len(carrier_rows)]
        name = (
            f"{rng.choice(DRIVER_FIRST_NAMES)} "
            f"{rng.choice(DRIVER_LAST_NAMES)}"
        )
        drivers.append(
            Driver(
                name=name,
                phone=f"+1312555{1000 + (idx % 9000):04d}",
                carrier_id=carrier.id,
                truck_id=truck.id,
                status=truck.status,
            )
        )
    session.add_all(drivers)
    session.commit()
    return {
        "hubs_created": hubs_created,
        "carriers_created": carriers_created,
        "trucks_created": len(trucks),
        "drivers_created": len(drivers),
    }


def step_fleet(session, seconds):
    """Advance every simulated truck along its lane by seconds.

    Each truck moves speed times seconds along its current lane.
    A truck that reaches its destination starts a new lane from its
    carrier lanes, beginning at the hub it just arrived at, and its
    status becomes available. Every moved truck gets a new Position
    row and an updated latest position. Trucks with no known position
    are skipped. Returns the count of trucks moved. All data is
    simulated. Latitude and longitude always stay in valid ranges
    because trucks only move between the fixed hubs.
    """
    if seconds <= 0:
        raise ValueError("Seconds must be more than zero")
    now = datetime.utcnow()
    trucks = (
        session.query(Truck).options(joinedload(Truck.carrier)).all()
    )
    drivers = {
        driver.truck_id: driver
        for driver in session.query(Driver)
        .filter(Driver.truck_id.isnot(None))
        .all()
    }
    positions = []
    moved = 0
    lanes_by_carrier = {}
    for truck in trucks:
        if truck.lat is None or truck.lng is None:
            continue
        if truck.carrier is None:
            continue
        carrier_lanes = lanes_by_carrier.get(truck.carrier_id)
        if carrier_lanes is None:
            carrier_lanes = json.loads(truck.carrier.lanes)
            lanes_by_carrier[truck.carrier_id] = carrier_lanes
        if not carrier_lanes:
            continue
        lane, fraction = _locate_on_lanes(truck, carrier_lanes)
        miles = truck.speed_mph * seconds / 3600.0
        length = _lane_length_miles(lane)
        new_fraction = fraction + miles / length
        speed = 50 + ((truck.id * 13 + int(seconds)) % 19)
        if new_fraction >= 1.0:
            origin_code, dest_code = lane.split("-")
            candidates = [
                item for item in carrier_lanes
                if item.split("-")[0] == dest_code
            ]
            pool = candidates if candidates else carrier_lanes
            new_lane = pool[truck.id % len(pool)]
            origin = HUBS[new_lane.split("-")[0]]
            lat, lng = origin["lat"], origin["lng"]
            heading = _lane_bearing(new_lane)
            truck.status = "available"
        else:
            lat, lng = _point_on_lane(lane, new_fraction)
            heading = _lane_bearing(lane)
        truck.lat = lat
        truck.lng = lng
        truck.speed_mph = float(speed)
        truck.heading = heading
        truck.last_update = now
        driver = drivers.get(truck.id)
        if driver is not None:
            driver.status = truck.status
        positions.append(
            Position(
                truck_id=truck.id,
                lat=lat,
                lng=lng,
                speed_mph=float(speed),
                heading=heading,
                recorded_at=now,
            )
        )
        moved += 1
    if positions:
        session.add_all(positions)
    session.commit()
    return moved
