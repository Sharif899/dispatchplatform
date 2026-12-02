"""GPS module: ingestion service, simulated fleet and router."""

from dispatchplatform.gps import service as service
from dispatchplatform.gps import simulator as simulator
from dispatchplatform.gps.router import router
from dispatchplatform.gps.service import (
    get_all_latest_positions,
    get_ingestion_stats,
    get_latest_position,
    ingest_batch,
    ingest_fix,
    record_query_duration,
    reset_stats,
)
from dispatchplatform.gps.simulator import (
    HUBS,
    LANES,
    generate_fleet,
    step_fleet,
)

__all__ = [
    "HUBS",
    "LANES",
    "generate_fleet",
    "get_all_latest_positions",
    "get_ingestion_stats",
    "get_latest_position",
    "ingest_batch",
    "ingest_fix",
    "record_query_duration",
    "reset_stats",
    "router",
    "service",
    "simulator",
    "step_fleet",
]
