"""Matching performance measurement on the seeded simulated fleet.

Seeds the 8,000 truck GPS fleet and 500 realistic loads, runs the
full matching run, and prints the real measured numbers: matching
wall time, match rate and the unmatched reasons breakdown. Run
with -s to see the measured numbers printed.
"""

import time

from dispatchplatform.gps.simulator import generate_fleet
from dispatchplatform.matching.engine import run_matching
from dispatchplatform.matching.seed import seed_loads
from dispatchplatform.models import Load


def test_matching_performance_measured(db_session):
    seed_start = time.perf_counter()
    fleet_counts = generate_fleet(db_session, n=8000, seed=42)
    fleet_seconds = time.perf_counter() - seed_start
    assert fleet_counts["trucks_created"] == 8000

    created = seed_loads(db_session, n=500, seed=7)
    assert created == 500
    assert db_session.query(Load).count() == 500

    run_start = time.perf_counter()
    report = run_matching(db_session)
    run_seconds = time.perf_counter() - run_start

    print(
        "\nMATCHING PERFORMANCE (local SQLite, 8000 simulated trucks, "
        "500 realistic loads):\n"
        f"  seed 8000 trucks: {fleet_seconds:.2f} s\n"
        f"  matching wall time: {report['matching_ms']:.1f} ms "
        f"({run_seconds:.2f} s)\n"
        f"  total posted: {report['total']}\n"
        f"  matched: {report['matched']}\n"
        f"  unmatched: {report['unmatched']}\n"
        f"  match rate: {report['match_rate']:.3f}\n"
        f"  unmatched reasons: {report['reasons']}\n"
    )

    assert report["total"] == 500
    assert report["matched"] + report["unmatched"] == 500
    assert report["match_rate"] > 0.70
    assert report["matching_ms"] < 120000
