"""Driver endpoints: my loads, accept, status updates and proof of delivery.

All endpoints require driver or admin. A driver sees and acts on
only the loads assigned to them. A load that belongs to another
driver returns 403. An illegal status move returns 422. A proof of
delivery upload is a multipart form with a file, a signer name and
an optional note.
"""

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    Request,
    UploadFile,
)
from pydantic import BaseModel, field_validator
from sqlalchemy.orm import Session

from dispatchplatform.auth import require_driver
from dispatchplatform.db import get_session
from dispatchplatform.drivers import service
from dispatchplatform.drivers.service import DRIVER_STATUSES
from dispatchplatform.models import Load, ProofOfDelivery, User

router = APIRouter(prefix="/drivers", tags=["drivers"])


class DriverStatusIn(BaseModel):
    """Body for a driver driven status change."""

    status: str

    @field_validator("status")
    @classmethod
    def check_status(cls, value: str) -> str:
        if value not in DRIVER_STATUSES:
            raise ValueError(
                "Driver status must be picked up, in transit or delivered"
            )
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
        "status": load.status,
        "carrier_id": load.carrier_id,
        "truck_id": load.truck_id,
        "driver_id": load.driver_id,
        "pickup_at": load.pickup_at,
        "delivery_at": load.delivery_at,
        "idempotency_key": load.idempotency_key,
        "created_at": load.created_at,
    }


def _pod_view(pod: ProofOfDelivery) -> dict:
    """Return the public view of one proof of delivery."""
    return {
        "id": pod.id,
        "load_id": pod.load_id,
        "driver_id": pod.driver_id,
        "signed_by": pod.signed_by,
        "note": pod.note,
        "file_path": pod.file_path,
        "delivered_at": pod.delivered_at,
    }


@router.get("/me/loads")
def my_loads(
    request: Request,
    status: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
    user: User = Depends(require_driver),
    db: Session = Depends(get_session),
):
    """List my assigned loads newest first, with pagination."""
    try:
        loads, total = service.get_my_loads(
            db, user, status=status, limit=limit, offset=offset
        )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    return {
        "total": total,
        "limit": limit,
        "offset": offset,
        "loads": [_load_view(load) for load in loads],
    }


@router.post("/me/loads/{load_id}/accept")
def accept_my_load(
    load_id: int,
    request: Request,
    user: User = Depends(require_driver),
    db: Session = Depends(get_session),
):
    """Accept a load assigned to me. The load must be assigned."""
    try:
        load = service.accept_load(db, user, load_id)
    except LookupError:
        raise HTTPException(status_code=404, detail="Load not found")
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    return _load_view(load)


@router.post("/me/loads/{load_id}/status")
def update_my_load_status(
    load_id: int,
    request: Request,
    body: DriverStatusIn,
    user: User = Depends(require_driver),
    db: Session = Depends(get_session),
):
    """Move one of my loads to picked up, in transit or delivered."""
    try:
        load = service.update_my_load_status(db, user, load_id, body.status)
    except LookupError:
        raise HTTPException(status_code=404, detail="Load not found")
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    return _load_view(load)


@router.post("/me/loads/{load_id}/pod", status_code=201)
async def upload_my_pod(
    load_id: int,
    request: Request,
    file: UploadFile = File(...),
    signed_by: str = Form(...),
    note: str | None = Form(default=None),
    user: User = Depends(require_driver),
    db: Session = Depends(get_session),
):
    """Upload proof of delivery for one of my loads in transit or delivered."""
    if not signed_by or not signed_by.strip():
        raise HTTPException(status_code=422, detail="Signed by is required")
    content = await file.read()
    if not content:
        raise HTTPException(status_code=422, detail="Proof of delivery file is empty")
    try:
        pod = service.upload_pod(
            db, user, load_id, content, file.filename, signed_by.strip(), note
        )
    except LookupError:
        raise HTTPException(status_code=404, detail="Load not found")
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    return _pod_view(pod)
