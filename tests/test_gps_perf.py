"""GPS performance measurement on the seeded simulated fleet.

Measures real numbers on local SQLite with 8,000 simulated trucks:
batch ingestion of 1,000 fixes, latest position queries for 100
trucks, and one 60 second simulation tick over all 8,000 trucks.
Run with -s to see the measured numbers printed.
"""

import time
from datetime import datetime, timedelta

from dispatchplatform.gps import service as gps_service
from dispatchplatform.gps.service import reset_stats
from dispatchplatform.gps.simulator import generate_fleet, step_fleet
from dispatchplatform.models import Truck


def _percentile(values, pct):
    """Return the pct percentile of a list of numbers."""
    ordered = sorted(values)
    rank = (pct / 100.0) * (len(ordered) - 1)
    low = int(rank)
    high = min(low + 1, len(ordered) - 1)
    frac = rank - low
    return ordered[low] + frac * (ordered[high] - ordered[low])


def test_gps_performance_measured(db_session):
    reset_stats()
    seed_start = time.perf_counter()
    counts = generate_fleet(db_session, n=8000, seed=42)
    seed_seconds = time.perf_counter() - seed_start
    assert counts["trucks_created"] == 8000

    trucks = (
        db_session.query(Truck).order_by(Truck.unit_number).limit(1000).all()
    )
    base = datetime(2026, 12, 2, 12, 0, 0)
    fixes = [
        {
            "truck_id": truck.id,
            "lat": truck.lat + 0.001,
            "lng": truck.lng + 0.001,
            "speed_mph": 60.0,
            "heading": 90.0,
            "recorded_at": base + timedelta(seconds=i),
        }
        for i, truck in enumerate(trucks)
    ]
    result = gps_service.ingest_batch(db_session, fixes)
    assert result["accepted"] == 1000
    assert result["rejected"] == 0
    stats = gps_service.get_ingestion_stats(db_session)
    batch_wall_ms = result["processing_ms"]
    p50_ingest_ms = stats["p50_ingest_ms"]
    p95_ingest_ms = stats["p95_ingest_ms"]

    sample = (
        db_session.query(Truck).order_by(Truck.unit_number).limit(100).all()
    )
    query_times = []
    for truck in sample:
        start = time.perf_counter()
        gps_service.get_latest_position(db_session, truck.id)
        query_times.append((time.perf_counter() - start) * 1000.0)
    p50_query_ms = _percentile(query_times, 50)
    p95_query_ms = _percentile(query_times, 95)

    tick_start = time.perf_counter()
    moved = step_fleet(db_session, 60)
    tick_seconds = time.perf_counter() - tick_start
    assert moved == 8000

    print(
        "\nGPS PERFORMANCE (local SQLite, 8000 simulated trucks):\n"
        f"  seed 8000 trucks: {seed_seconds:.2f} s\n"
        f"  batch ingest 1000 fixes wall: {batch_wall_ms:.1f} ms\n"
        f"  per fix ingest p50: {p50_ingest_ms:.3f} ms\n"
        f"  per fix ingest p95: {p95_ingest_ms:.3f} ms\n"
        f"  latest position query p50: {p50_query_ms:.3f} ms\n"
        f"  latest position query p95: {p95_query_ms:.3f} ms\n"
        f"  simulate tick 60 s over 8000 trucks wall: {tick_seconds:.2f} s\n"
    )

    # The brief 5 second bar applies to one GPS update reaching the
    # dispatcher, which is the per fix ingest latency above. Batch
    # wall and tick wall are bulk throughput numbers, so their bounds
    # here are loose regression guards for a shared CPU, not the
    # brief bar. The measured numbers are what get reported.
    assert batch_wall_ms < 10000
    assert p95_ingest_ms < 100
    assert p95_query_ms < 1000
    assert tick_seconds < 10.0
