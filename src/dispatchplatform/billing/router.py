"""Billing endpoints: generate invoices, list invoices, sync to QuickBooks, read the export.

All endpoints need dispatcher or admin. A driver gets 403 on every
billing endpoint. The QuickBooks sync writes a CSV file. That file
is a file export, not a live QuickBooks connection.
"""

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import PlainTextResponse
from sqlalchemy.orm import Session

from dispatchplatform.auth import get_client_ip, require_dispatcher
from dispatchplatform.billing import invoices as billing
from dispatchplatform.db import get_session
from dispatchplatform.models import Invoice, Load, User

router = APIRouter(prefix="/billing", tags=["billing"])

INVOICE_STATUSES = ("issued", "synced")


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


@router.post("/invoices")
def generate_all_invoices_endpoint(
    request: Request,
    user: User = Depends(require_dispatcher),
    db: Session = Depends(get_session),
):
    """Generate invoices for all delivered loads without one. Returns the created count and the list of invoices."""
    created, count = billing.generate_invoices_for_delivered(
        db, user_id=user.id, ip=get_client_ip(request)
    )
    return {
        "created": count,
        "invoices": [_invoice_view(invoice, db) for invoice in created],
    }


@router.post("/invoices/{load_id}")
def generate_one_invoice_endpoint(
    load_id: int,
    request: Request,
    response: Response,
    user: User = Depends(require_dispatcher),
    db: Session = Depends(get_session),
):
    """Generate an invoice for one delivered load. Returns 201 on create, 200 when the load already has an invoice. 422 when the load is not delivered, 404 when it is missing."""
    load = db.query(Load).filter_by(id=load_id).first()
    if load is None:
        raise HTTPException(status_code=404, detail="Load not found")
    existing = db.query(Invoice).filter_by(load_id=load.id).first()
    try:
        invoice = billing.generate_invoice_for_load(
            db, load, user_id=user.id, ip=get_client_ip(request)
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    response.status_code = 200 if existing is not None else 201
    return _invoice_view(invoice, db)


@router.get("/invoices")
def list_invoices_endpoint(
    request: Request,
    status: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
    user: User = Depends(require_dispatcher),
    db: Session = Depends(get_session),
):
    """List invoices newest first, with a status filter and pagination."""
    if status is not None and status not in INVOICE_STATUSES:
        raise HTTPException(status_code=422, detail=f"Unknown invoice status {status}")
    query = db.query(Invoice).order_by(Invoice.issued_at.desc(), Invoice.id.desc())
    if status is not None:
        query = query.filter_by(status=status)
    total = query.count()
    rows = query.limit(limit).offset(offset).all()
    return {
        "total": total,
        "limit": limit,
        "offset": offset,
        "invoices": [_invoice_view(row, db) for row in rows],
    }


@router.post("/invoices/{invoice_id}/sync")
def sync_invoice_endpoint(
    invoice_id: int,
    request: Request,
    user: User = Depends(require_dispatcher),
    db: Session = Depends(get_session),
):
    """Sync one invoice to the QuickBooks file export. 404 when the invoice is missing."""
    try:
        invoice = billing.sync_invoice_to_quickbooks(
            db, invoice_id, user_id=user.id, ip=get_client_ip(request)
        )
    except LookupError:
        raise HTTPException(status_code=404, detail="Invoice not found")
    return _invoice_view(invoice, db)


@router.get("/export")
def export_endpoint(
    request: Request,
    user: User = Depends(require_dispatcher),
    db: Session = Depends(get_session),
):
    """Return the current QuickBooks export CSV as plain text. When nothing has synced yet the CSV holds only the header."""
    return PlainTextResponse(
        content=billing.read_quickbooks_export(), media_type="text/plain"
    )
