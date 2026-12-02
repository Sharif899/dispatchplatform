"""Matching endpoints: run matching, match one load, list
candidates, read the match report and override by hand.

All endpoints need dispatcher or admin. A driver gets 403 and an
unauthenticated call gets 401. Every run and override writes an
audit row.
"""

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from dispatchplatform.auth import (
    get_client_ip,
    log_action,
    require_dispatcher,
)
from dispatchplatform.db import get_session
from dispatchplatform.matching import engine as matching_engine
from dispatchplatform.matching import service as matching_service
from dispatchplatform.models import Assignment, Load, User

router = APIRouter(prefix="/matching", tags=["matching"])


class OverrideIn(BaseModel):
    """Body for a manual assignment. Reason is required."""

    carrier_id: int
    truck_id: int
    driver_id: int
    reason: str = Field(min_length=3)


def _assignment_view(assignment: Assignment) -> dict:
    """Return the public view of one assignment."""
    return {
        "id": assignment.id,
        "load_id": assignment.load_id,
        "carrier_id": assignment.carrier_id,
        "truck_id": assignment.truck_id,
        "driver_id": assignment.driver_id,
        "matched_by": assignment.matched_by,
        "match_score": assignment.match_score,
        "matched_at": assignment.matched_at,
    }


def _load_or_404(db: Session, load_id: int) -> Load:
    """Return the load, or raise 404 when it is missing."""
    load = db.query(Load).filter_by(id=load_id).first()
    if load is None:
        raise HTTPException(status_code=404, detail="Load not found")
    return load


@router.post("/run")
def run_matching_endpoint(
    request: Request,
    user: User = Depends(require_dispatcher),
    db: Session = Depends(get_session),
):
    """Run matching over all posted loads. Returns the live report."""
    report = matching_engine.run_matching(db)
    log_action(
        db,
        user.id,
        "matching.run",
        "matching",
        None,
        get_client_ip(request),
        {
            "total": report["total"],
            "matched": report["matched"],
            "match_rate": report["match_rate"],
        },
    )
    return report


@router.post("/loads/{load_id}/match")
def match_load_endpoint(
    load_id: int,
    request: Request,
    user: User = Depends(require_dispatcher),
    db: Session = Depends(get_session),
):
    """Match one load. Returns the assignment, or matched false with the best candidate and the reason."""
    try:
        assignment, best = matching_service.match_single_load(
            db, load_id, user_id=user.id, ip=get_client_ip(request)
        )
    except LookupError:
        raise HTTPException(status_code=404, detail="Load not found")
    if assignment is not None:
        return {
            "matched": True,
            "assignment": _assignment_view(assignment),
            "best_candidate": best,
            "reason": None,
        }
    return {
        "matched": False,
        "assignment": None,
        "best_candidate": best,
        "reason": best["reason"] if best is not None else "no compliant carrier",
    }


@router.get("/loads/{load_id}/candidates")
def list_candidates_endpoint(
    load_id: int,
    request: Request,
    user: User = Depends(require_dispatcher),
    db: Session = Depends(get_session),
):
    """List ranked candidates with score breakdowns for one load."""
    load = _load_or_404(db, load_id)
    return {
        "load_id": load.id,
        "candidates": matching_engine.rank_candidates(db, load),
    }


@router.get("/report")
def match_report_endpoint(
    request: Request,
    user: User = Depends(require_dispatcher),
    db: Session = Depends(get_session),
):
    """Return the match report from recorded match attempts."""
    return matching_service.get_match_report(db)


@router.post("/loads/{load_id}/override")
def override_endpoint(
    load_id: int,
    body: OverrideIn,
    request: Request,
    user: User = Depends(require_dispatcher),
    db: Session = Depends(get_session),
):
    """Assign a load by hand. Reason is required and the load must be posted."""
    try:
        assignment = matching_service.override_assign(
            db,
            load_id,
            body.carrier_id,
            body.truck_id,
            body.driver_id,
            body.reason,
            user_id=user.id,
            ip=get_client_ip(request),
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    return _assignment_view(assignment)
