"""Dashboard endpoints: page, summary, map and load board.

All endpoints need dispatcher or admin. Every number comes from
the database through the dashboard service. The page is a single
file with inline style and script and no external resource.
"""

from pathlib import Path

from fastapi import APIRouter, Depends, Query
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session

from dispatchplatform.auth import require_dispatcher
from dispatchplatform.dashboard import service
from dispatchplatform.db import get_session
from dispatchplatform.models import User

router = APIRouter(prefix="/dashboard", tags=["dashboard"])

PAGE_PATH = Path(__file__).parent / "page.html"


def _read_page() -> str:
    """Read the dashboard page file from disk."""
    return PAGE_PATH.read_text(encoding="utf-8")


@router.get("")
def dashboard_page(user: User = Depends(require_dispatcher)):
    """Serve the dashboard page. Dispatcher or admin only."""
    return HTMLResponse(content=_read_page())


@router.get("/summary")
def dashboard_summary(
    user: User = Depends(require_dispatcher),
    db: Session = Depends(get_session),
):
    """Return the live fleet and load summary."""
    return service.get_summary(db)


@router.get("/map")
def dashboard_map(
    user: User = Depends(require_dispatcher),
    db: Session = Depends(get_session),
):
    """Return hub and truck positions for the schematic map."""
    return service.get_map_data(db)


@router.get("/loads")
def dashboard_loads(
    status: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
    user: User = Depends(require_dispatcher),
    db: Session = Depends(get_session),
):
    """Return the load board page with filters and pagination."""
    board, total = service.get_load_board(db, status=status, limit=limit, offset=offset)
    return {
        "total": total,
        "limit": limit,
        "offset": offset,
        "loads": board,
        "list": board,
    }
