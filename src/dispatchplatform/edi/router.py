"""EDI endpoints: receive 204, 214 and 210, send outbound messages, list messages.

All endpoints need dispatcher or admin. A driver gets 403 on every
EDI endpoint. Outbound messages go to a file outbox directory,
not to a live trading partner connection.
"""

import json

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from dispatchplatform.auth import get_client_ip, require_dispatcher
from dispatchplatform.db import get_session
from dispatchplatform.edi import service
from dispatchplatform.edi.x12 import parse_204, parse_210
from dispatchplatform.models import EDIMessage, Invoice, Load, User

router = APIRouter(prefix="/edi", tags=["edi"])

MESSAGE_TYPES = ("204", "214", "210")
DIRECTIONS = ("inbound", "outbound")


class SendIn(BaseModel):
    """Body for sending an outbound message for one load."""

    load_id: int = Field(gt=0)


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


def _invoice_view(invoice: Invoice, db: Session) -> dict:
    """Return the public view of one invoice."""
    load = db.query(Load).filter_by(id=invoice.load_id).first()
    return {
        "id": invoice.id,
        "load_id": invoice.load_id,
        "load_reference": load.reference if load is not None else None,
        "invoice_number": f"INV{invoice.id:06d}",
        "amount_usd": invoice.amount_usd,
        "status": invoice.status,
        "quickbooks_ref": invoice.quickbooks_ref,
        "issued_at": invoice.issued_at,
    }


def _message_view(row: EDIMessage) -> dict:
    """Return the public view of one EDI message row."""
    return {
        "id": row.id,
        "msg_type": row.msg_type,
        "direction": row.direction,
        "payload": row.payload,
        "status": row.status,
        "load_id": row.load_id,
        "created_at": row.created_at,
    }


async def _read_x12(request: Request) -> str:
    """Read the raw X12 text from a request body.

    Accepts plain text, or a JSON body with an x12 field. Raises
    422 on an empty body, undecodable text or a JSON body with no
    usable x12 field.
    """
    raw = await request.body()
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise HTTPException(status_code=422, detail="X12 text must be UTF8")
    stripped = text.strip()
    if not stripped:
        raise HTTPException(status_code=422, detail="Empty X12 text")
    if stripped.startswith("{"):
        try:
            data = json.loads(stripped)
        except json.JSONDecodeError:
            raise HTTPException(status_code=422, detail="Invalid X12 text")
        if (
            isinstance(data, dict)
            and isinstance(data.get("x12"), str)
            and data["x12"].strip()
        ):
            return data["x12"]
        raise HTTPException(status_code=422, detail="Missing x12 field")
    return text


@router.post("/204")
async def receive_204_endpoint(
    request: Request,
    response: Response,
    user: User = Depends(require_dispatcher),
    db: Session = Depends(get_session),
):
    """Receive a 204 load tender and create its load. Returns 201 on create, 200 when the reference already exists. 422 on malformed X12."""
    text = await _read_x12(request)
    try:
        data = parse_204(text)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    existing = db.query(Load).filter_by(reference=data["reference"]).first()
    load = service.receive_204(
        db, text, user_id=user.id, ip=get_client_ip(request)
    )
    response.status_code = 200 if existing is not None else 201
    return _load_view(load)


@router.post("/214")
async def receive_214_endpoint(
    request: Request,
    user: User = Depends(require_dispatcher),
    db: Session = Depends(get_session),
):
    """Receive a 214 shipment status and move its load. 422 on malformed X12 or an unknown status code, 404 when the load is missing."""
    text = await _read_x12(request)
    try:
        load = service.receive_214(
            db, text, user_id=user.id, ip=get_client_ip(request)
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    except LookupError:
        raise HTTPException(status_code=404, detail="Load not found")
    return _load_view(load)


@router.post("/210")
async def receive_210_endpoint(
    request: Request,
    response: Response,
    user: User = Depends(require_dispatcher),
    db: Session = Depends(get_session),
):
    """Receive a 210 invoice and create its invoice row. Returns 201 on create, 200 when the load already has an invoice. 422 on malformed X12, 404 when the load is missing."""
    text = await _read_x12(request)
    try:
        data = parse_210(text)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    load = db.query(Load).filter_by(reference=data["reference"]).first()
    if load is None:
        raise HTTPException(status_code=404, detail="Load not found")
    existing = db.query(Invoice).filter_by(load_id=load.id).first()
    invoice = service.receive_210(
        db, text, user_id=user.id, ip=get_client_ip(request)
    )
    response.status_code = 200 if existing is not None else 201
    return _invoice_view(invoice, db)


@router.post("/send/{msg_type}")
def send_endpoint(
    msg_type: str,
    body: SendIn,
    request: Request,
    response: Response,
    user: User = Depends(require_dispatcher),
    db: Session = Depends(get_session),
):
    """Generate and file one outbound message for a load. Returns 201 on first send, 200 when the same message was already sent. 422 on an unknown message type, 404 when the load is missing."""
    if msg_type not in MESSAGE_TYPES:
        raise HTTPException(status_code=422, detail=f"Unknown message type {msg_type}")
    existing = (
        db.query(EDIMessage)
        .filter_by(msg_type=msg_type, direction="outbound", load_id=body.load_id)
        .first()
    )
    try:
        row = service.send_message(
            db, msg_type, body.load_id, user_id=user.id, ip=get_client_ip(request)
        )
    except LookupError:
        raise HTTPException(status_code=404, detail="Load not found")
    response.status_code = 200 if existing is not None else 201
    return _message_view(row)


@router.get("/messages")
def list_messages_endpoint(
    request: Request,
    msg_type: str | None = Query(default=None),
    direction: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
    user: User = Depends(require_dispatcher),
    db: Session = Depends(get_session),
):
    """List EDI messages newest first, with filters and pagination."""
    if msg_type is not None and msg_type not in MESSAGE_TYPES:
        raise HTTPException(status_code=422, detail=f"Unknown message type {msg_type}")
    if direction is not None and direction not in DIRECTIONS:
        raise HTTPException(status_code=422, detail=f"Unknown direction {direction}")
    rows, total = service.list_messages(
        db, msg_type=msg_type, direction=direction, limit=limit, offset=offset
    )
    return {
        "total": total,
        "limit": limit,
        "offset": offset,
        "messages": [_message_view(row) for row in rows],
    }
