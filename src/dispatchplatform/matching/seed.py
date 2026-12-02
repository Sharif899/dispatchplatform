"""Deterministic realistic load seeding for measuring the match rate.

Loads are seeded against the simulated fleet built by the GPS
simulator, so seed the fleet first with generate_fleet. The mix
below is realistic, not tuned to force a high match rate: most
loads ask for a dry van on a lane carriers run, at a per mile rate
in the normal band, while a small share are genuinely hard, an off
lane load, a load priced far below carrier minimums, or a hazmat
load no seeded carrier can take, because the seeded carriers carry
no hazmat equipment. The measured match rate is whatever the
engine honestly achieves on this mix.
"""

import random
from datetime import datetime

from sqlalchemy.orm import Session

from dispatchplatform.gps.simulator import HUBS, LANES
from dispatchplatform.models import Carrier, Load

LANE_DISTANCES = {
    "CHI-JOL": 40,
    "JOL-CHI": 40,
    "CHI-RFD": 85,
    "RFD-CHI": 85,
    "JOL-MKE": 150,
    "MKE-JOL": 150,
    "CHI-PIA": 130,
    "PIA-CHI": 130,
    "JOL-GYY": 60,
    "GYY-JOL": 60,
}

DEFAULT_DISTANCE_MILES = 100

OFF_LANE = "JOL-DAL"

OFF_LANE_ORIGIN = "Joliet, IL"
OFF_LANE_DESTINATION = "Dallas, TX"


def _next_reference(db: Session) -> str:
    """Return the next free auto reference, LD plus a zero padded number."""
    number = db.query(Load).count() + 1
    reference = f"LD-{number:06d}"
    while db.query(Load).filter_by(reference=reference).first() is not None:
        number += 1
        reference = f"LD-{number:06d}"
    return reference


def _place(code: str) -> str:
    """Return the city and state for a hub code."""
    hub = HUBS[code]
    return f"{hub['city']}, {hub['state']}"


def seed_loads(db: Session, n: int = 500, seed: int = 7, force: bool = False) -> int:
    """Create n realistic posted loads and return the count created.

    Raises ValueError when no carriers exist, because loads are
    seeded to be matched against the GPS fleet. Idempotent: when
    loads already exist and force is False, no new loads are made
    and the existing count is returned.
    """
    if db.query(Carrier).count() == 0:
        raise ValueError(
            "No carriers found. Seed the GPS fleet first with generate_fleet."
        )
    existing = db.query(Load).count()
    if existing > 0 and not force:
        return existing
    rng = random.Random(seed)
    loads = []
    for _ in range(n):
        if rng.random() < 0.01:
            lane = OFF_LANE
            origin = OFF_LANE_ORIGIN
            destination = OFF_LANE_DESTINATION
        else:
            lane = rng.choice(LANES)
            origin_code, dest_code = lane.split("-")
            origin = _place(origin_code)
            destination = _place(dest_code)
        roll = rng.random()
        if roll < 0.70:
            equipment_required = "dry_van"
            hazmat = False
        elif roll < 0.90:
            equipment_required = "reefer"
            hazmat = False
        elif roll < 0.98:
            equipment_required = "flatbed"
            hazmat = False
        else:
            equipment_required = "hazmat"
            hazmat = True
        if rng.random() < 0.01:
            rate_per_mile = round(rng.uniform(1.00, 1.50), 2)
        else:
            rate_per_mile = round(rng.uniform(2.30, 3.60), 2)
        distance = LANE_DISTANCES.get(lane, DEFAULT_DISTANCE_MILES)
        loads.append(
            Load(
                reference=_next_reference(db),
                origin=origin,
                destination=destination,
                lane=lane,
                weight_lbs=rng.randint(5000, 45000),
                rate_usd=round(rate_per_mile * distance, 2),
                equipment_required=equipment_required,
                hazmat=hazmat,
                status="posted",
                created_at=datetime.utcnow(),
            )
        )
        db.add(loads[-1])
        db.flush()
    db.commit()
    return len(loads)
