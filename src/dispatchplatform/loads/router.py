"""Loads endpoints: create, list, read, update, cancel and move loads.

All endpoints require dispatcher or admin. Every create, update,
cancel and status change writes an audit row. A repeated
Idempotency Key on create returns the first load instead of a
duplicate. Status changes go through the service status machine,
so an illegal move is rejected with 422.
"""

from datetime import datetime

from fastapi import (
    APIRouter,
    Depends,
    Header,
    HTTPException,
    Query,
    Request,
    Response,
)
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.orm import Session

from dispatchplatform.auth import get_client_ip, log_action, require_dispatcher
from dispatchplatform.db import get_session
from dispatchplatform.loads import service
from dispatchplatform.loads.service import STATUS_FLOW
from dispatchplatform.models import Load, User

router = APIRouter(prefix="/loads", tags=["loads"])


class LoadCreate(BaseModel):
    """Body for creating a load."""

    reference: str | None = None
    origin: str = Field(min_length=1)
    destination: str = Field(min_length=1)
    lane: str = Field(min_length=1)
    weight_lbs: int = Field(gt=0)
    rate_usd: float = Field(ge=0)
    equipment_required: str = "dry_van"
    hazmat: bool = False
    pickup_at: datetime | None = None


class LoadUpdate(BaseModel):
    """Body for updating a load. Every field is optional."""

    origin: str | None = Field(default=None, min_length=1)
    destination: str | None = Field(default=None, min_length=1)
    weight_lbs: int | None = Field(default=None, gt=0)
    rate_usd: float | None = Field(default=None, ge=0)
    pickup_at: datetime | None = None


class StatusIn(BaseModel):
    """Body for a dispatcher driven status change."""

    status: str

    @field_validator("status")
    @classmethod
    def check_status(cls, value: str) -> str:
        if value not in STATUS_FLOW:
            raise ValueError(f"Unknown status {value}")
        return value


def _load_view(load: Load) -> dict:
    """Return the public view of one load."""
    return {
        "id": load.id,
        "reference": load.reference,
        "origin": load.origin,
        "destination": load.destination,
        "lane": load.lane,
        "weight_lbs": load.weight_lbs,
        "rate_usd": load.rate_usd,
        "equipment_required": load.equipment_required,
        "hazmat": load.hazmat,
        "status": load.status,
        "carrier_id": load.carrier_id,
        "truck_id": load.truck_id,
        "driver_id": load.driver_id,
        "pickup_at": load.pickup_at,
        "delivery_at": load.delivery_at,
        "idempotency_key": load.idempotency_key,
        "created_at": load.created_at,
    }


@router.post("")
def create_load_endpoint(
    request: Request,
    response: Response,
    body: LoadCreate,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    user: User = Depends(require_dispatcher),
    db: Session = Depends(get_session),
):
    """Create a load. Dispatcher or admin only. Returns 201 on create.

    A repeated Idempotency Key returns the first load with 200 and
    creates no duplicate.
    """
    if idempotency_key:
        existing = (
            db.query(Load).filter_by(idempotency_key=idempotency_key).first()
        )
        if existing is not None:
            response.status_code = 200
            return _load_view(existing)
    try:
        load = service.create_load(
            db, body.model_dump(), idempotency_key=idempotency_key
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    log_action(
        db,
        user.id,
        "load.create",
        "load",
        load.id,
        get_client_ip(request),
        {"reference": load.reference},
    )
    response.status_code = 201
    return _load_view(load)


@router.get("")
def list_loads_endpoint(
    request: Request,
    status: str | None = Query(default=None),
    lane: str | None = Query(default=None),
    carrier_id: int | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
    user: User = Depends(require_dispatcher),
    db: Session = Depends(get_session),
):
    """List loads newest first, with filters and pagination."""
    loads, total = service.list_loads(
        db, status=status, lane=lane, carrier_id=carrier_id,
        limit=limit, offset=offset,
    )
    return {
        "total": total,
        "limit": limit,
        "offset": offset,
        "loads": [_load_view(load) for load in loads],
    }


@router.get("/{load_id}")
def get_load_endpoint(
    load_id: int,
    request: Request,
    user: User = Depends(require_dispatcher),
    db: Session = Depends(get_session),
):
    """Return one load by id. Dispatcher or admin only."""
    load = service.get_load(db, load_id)
    if load is None:
        raise HTTPException(status_code=404, detail="Load not found")
    return _load_view(load)


@router.patch("/{load_id}")
def update_load_endpoint(
    load_id: int,
    request: Request,
    body: LoadUpdate,
    user: User = Depends(require_dispatcher),
    db: Session = Depends(get_session),
):
    """Update a load while it is posted or assigned. Else 422."""
    try:
        load = service.update_load(db, load_id, body.model_dump(exclude_unset=True))
    except LookupError:
        raise HTTPException(status_code=404, detail="Load not found")
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    log_action(
        db,
        user.id,
        "load.update",
        "load",
        load.id,
        get_client_ip(request),
        {"reference": load.reference},
    )
    return _load_view(load)


@router.post("/{load_id}/cancel")
def cancel_load_endpoint(
    load_id: int,
    request: Request,
    user: User = Depends(require_dispatcher),
    db: Session = Depends(get_session),
):
    """Cancel a load. Only a posted or assigned load can be cancelled."""
    try:
        load = service.cancel_load(db, load_id, user_id=user.id, ip=get_client_ip(request))
    except LookupError:
        raise HTTPException(status_code=404, detail="Load not found")
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    log_action(
        db,
        user.id,
        "load.cancel",
        "load",
        load.id,
        get_client_ip(request),
        {"reference": load.reference},
    )
    return _load_view(load)


@router.post("/{load_id}/status")
def change_status_endpoint(
    load_id: int,
    request: Request,
    body: StatusIn,
    user: User = Depends(require_dispatcher),
    db: Session = Depends(get_session),
):
    """Move a load to a new status. Illegal moves return 422."""
    try:
        load = service.change_status(
            db, load_id, body.status, user_id=user.id, ip=get_client_ip(request)
        )
    except LookupError:
        raise HTTPException(status_code=404, detail="Load not found")
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    return _load_view(load)
