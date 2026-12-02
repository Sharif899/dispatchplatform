"""Matching module: scoring engine, auto assign, manual override,
match report and realistic load seeding."""

from dispatchplatform.matching import engine as engine
from dispatchplatform.matching import seed as seed
from dispatchplatform.matching import service as service
from dispatchplatform.matching.engine import (
    AUTO_THRESHOLD,
    AUTO_THRESHOLD_DEFAULT,
    WEIGHTS,
    auto_match,
    get_auto_threshold,
    rank_candidates,
    run_matching,
    score_pair,
)
from dispatchplatform.matching.router import router
from dispatchplatform.matching.seed import (
    DEFAULT_DISTANCE_MILES,
    LANE_DISTANCES,
    seed_loads,
)
from dispatchplatform.matching.service import (
    get_match_report,
    match_single_load,
    override_assign,
)

__all__ = [
    "AUTO_THRESHOLD",
    "AUTO_THRESHOLD_DEFAULT",
    "DEFAULT_DISTANCE_MILES",
    "LANE_DISTANCES",
    "WEIGHTS",
    "auto_match",
    "engine",
    "get_auto_threshold",
    "get_match_report",
    "match_single_load",
    "override_assign",
    "rank_candidates",
    "router",
    "run_matching",
    "score_pair",
    "seed",
    "seed_loads",
    "service",
]
