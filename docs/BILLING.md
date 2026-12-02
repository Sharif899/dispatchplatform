# Billing

Billing turns a delivered load into an invoice, and an invoice
into a QuickBooks file export. The flow is: delivered load to
invoice to file export. The export is a file, not a live
QuickBooks connection.

## Invoice Generation

An invoice is created only for a load with status delivered. The
amount is the load rate in dollars, the status is issued, and the
issued time is the time the invoice was created. The invoice
number is INV plus the invoice id as a six digit number, for
example INV000003. The QuickBooks reference is empty until the
invoice is synced.

| Method and path | What it does |
| --- | --- |
| POST /billing/invoices | Generate invoices for all delivered loads without one. Returns the created count and the list of invoices. |
| POST /billing/invoices/{load id} | Generate an invoice for one delivered load. Returns 201 on create, 200 when the load already has an invoice. 422 when the load is not delivered, 404 when it is missing. |

Generating invoices is idempotent on the load. A load that
already has an invoice returns the existing invoice and creates
no duplicate. The bulk endpoint returns a created count of zero
and an empty list when every delivered load already has one.

Every invoice created writes an audit row with action
billing.invoice.

## List Invoices

| Method and path | What it does |
| --- | --- |
| GET /billing/invoices | List invoices newest first, with a status filter and pagination. |

Query params: status (issued or synced), limit (default 100,
max 1000) and offset (default 0). The response carries total,
limit, offset and the page of invoices. An unknown status
returns 422.

Each invoice in the response carries id, load id, load
reference, invoice number, amount in dollars, status,
QuickBooks reference and issued time.

## QuickBooks File Export

The QuickBooks sync writes a CSV row to a file. That file is a
file export, not a live QuickBooks connection. Nothing here calls
QuickBooks, and no QuickBooks account or credential is used.

| Method and path | What it does |
| --- | --- |
| POST /billing/invoices/{invoice id}/sync | Sync one invoice to the QuickBooks file export. 404 when the invoice is missing. |
| GET /billing/export | Return the current QuickBooks export CSV as plain text. When nothing has synced yet the CSV holds only the header. |

The export file is quickbooks_export.csv under a quickbooks
folder inside the outbox directory from settings. Rows are
appended, and the header row is written once, when the file is
first created. The header columns are: invoice number, load
reference, amount, date, customer.

The customer is the carrier name when the load has a carrier,
else Direct. The amount carries two decimals. The date is the
invoice issued date.

Syncing sets the invoice status to synced and the QuickBooks
reference to QB plus the invoice id. Syncing an invoice that is
already synced returns it unchanged and writes no second row.
Every sync writes an audit row with action billing.sync.

## Who Can Do What

| Role | Can do |
| --- | --- |
| admin | Everything below. |
| dispatcher | Generate invoices, list invoices, sync to the file export, read the export. |
| driver | Nothing on the billing endpoints. |

Unauthenticated calls return 401. A driver calling a billing
endpoint returns 403.

## Measured Numbers

Measured on this machine with the repo venv on 2 Dec 2026.
tests/test_billing.py holds 23 tests, all passing. Coverage is
100 percent on the billing module in all three files. The live
smoke check ran against an in memory database and a temp outbox:
a delivered load produced an invoice with 201, the sync returned
200 with status synced and reference QB-1, and the export CSV
held the header plus one row with the load reference, the amount
and the customer Direct. The full EDI and billing flow is covered
by the 50 EDI tests in tests/test_edi.py, also all passing, with
the EDI module at 100 percent coverage.
