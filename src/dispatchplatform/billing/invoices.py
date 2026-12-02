"""Billing: invoices for delivered loads and a QuickBooks file export.

The QuickBooks sync writes a CSV row to a file in the export
directory. That file is a file export, not a live QuickBooks
connection.
"""

import csv
import os
from datetime import datetime

from sqlalchemy.orm import Session

from dispatchplatform.auth import log_action
from dispatchplatform.config import get_settings
from dispatchplatform.models import Carrier, Invoice, Load

QUICKBOOKS_COLUMNS = ["invoice number", "load reference", "amount", "date", "customer"]


def quickbooks_csv_header() -> str:
    """Return the CSV header string for the QuickBooks export."""
    return ",".join(QUICKBOOKS_COLUMNS)


def invoice_number(invoice: Invoice) -> str:
    """Return the invoice number for an invoice row."""
    return f"INV{invoice.id:06d}"


def generate_invoice_for_load(db: Session, load: Load, user_id: int | None = None,
                              ip: str | None = None) -> Invoice:
    """Create the invoice for a delivered load, or return the one already made.

    Raises ValueError when the load is not delivered. The amount
    is the load rate and the status is issued. Writes an audit row
    with action billing.invoice when a new invoice is created.
    Returns the invoice.
    """
    if load.status != "delivered":
        raise ValueError("Load must be delivered to invoice")
    existing = db.query(Invoice).filter_by(load_id=load.id).first()
    if existing is not None:
        return existing
    invoice = Invoice(
        load_id=load.id,
        amount_usd=load.rate_usd,
        status="issued",
        issued_at=datetime.utcnow(),
    )
    db.add(invoice)
    db.commit()
    db.refresh(invoice)
    log_action(
        db, user_id, "billing.invoice", "invoice", invoice.id, ip,
        {"load_id": load.id, "amount": invoice.amount_usd},
    )
    return invoice


def generate_invoices_for_delivered(db: Session, user_id: int | None = None,
                                    ip: str | None = None) -> tuple[list[Invoice], int]:
    """Generate invoices for every delivered load without one.

    Returns a tuple of the list of created invoices and the count.
    """
    delivered = db.query(Load).filter_by(status="delivered").order_by(Load.id).all()
    created = []
    for load in delivered:
        existing = db.query(Invoice).filter_by(load_id=load.id).first()
        if existing is None:
            created.append(
                generate_invoice_for_load(db, load, user_id=user_id, ip=ip)
            )
    return created, len(created)


def sync_invoice_to_quickbooks(db: Session, invoice_id: int,
                               user_id: int | None = None,
                               ip: str | None = None) -> Invoice:
    """Write one invoice row to the QuickBooks export CSV and mark it synced.

    The row goes to quickbooks_export.csv under the quickbooks
    folder in the outbox directory, in append mode, with the
    header row written once. The customer is the carrier name
    when the load has a carrier, else Direct. Raises LookupError
    when the invoice is missing. An invoice already synced is
    returned unchanged, so a second sync writes no second row.
    Writes an audit row with action billing.sync. Returns the invoice.
    """
    invoice = db.query(Invoice).filter_by(id=invoice_id).first()
    if invoice is None:
        raise LookupError("Invoice not found")
    if invoice.status == "synced":
        return invoice
    load = db.query(Load).filter_by(id=invoice.load_id).first()
    customer = "Direct"
    if load is not None and load.carrier_id is not None:
        carrier = db.query(Carrier).filter_by(id=load.carrier_id).first()
        if carrier is not None:
            customer = carrier.name
    settings = get_settings()
    export_dir = os.path.join(settings.edi_outbox_dir, "quickbooks")
    os.makedirs(export_dir, exist_ok=True)
    path = os.path.join(export_dir, "quickbooks_export.csv")
    write_header = (not os.path.exists(path)) or os.path.getsize(path) == 0
    date_text = invoice.issued_at.date().isoformat()
    reference = load.reference if load is not None else ""
    with open(path, "a", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        if write_header:
            writer.writerow(QUICKBOOKS_COLUMNS)
        writer.writerow(
            [
                invoice_number(invoice),
                reference,
                f"{invoice.amount_usd:.2f}",
                date_text,
                customer,
            ]
        )
    invoice.status = "synced"
    invoice.quickbooks_ref = f"QB-{invoice.id}"
    db.commit()
    db.refresh(invoice)
    log_action(
        db, user_id, "billing.sync", "invoice", invoice.id, ip,
        {"quickbooks_ref": invoice.quickbooks_ref},
    )
    return invoice


def read_quickbooks_export() -> str:
    """Return the current export CSV text, or only the header when no sync has run."""
    settings = get_settings()
    path = os.path.join(
        settings.edi_outbox_dir, "quickbooks", "quickbooks_export.csv"
    )
    if not os.path.exists(path):
        return quickbooks_csv_header() + "\n"
    with open(path, "r", encoding="utf-8") as handle:
        return handle.read()
