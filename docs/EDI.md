# EDI

The platform speaks EDI with trading partners using a simplified
X12 subset for three transaction sets: 204 load tender, 214
shipment status and 210 invoice. The subset covers only the
segments the platform uses. The segment terminator is tilde and
the element separator is star. Every message the platform builds
parses back to the same values.

## Envelope

Every message carries the same envelope, in this order:

| Segment | What it carries |
| --- | --- |
| ISA | Sender, receiver and interchange control number |
| GS | Functional group, sender, receiver, date, time and control number |
| ST | Transaction set type and control number |
| SE | Segment count from ST through SE, and control number |
| GE | Group count and control number |
| IEA | Interchange count and control number |

The sender defaults to DISPATCH and the receiver defaults to
CARRIER. The control number is the load id or invoice id as a
nine digit number, or 000000001 when the row has no id yet.

## 204 Load Tender

A 204 carries a load offered to a carrier. Segments used:

| Segment | What it carries |
| --- | --- |
| ST | 204 and the control number |
| B2A | Shipment identification, with the load reference |
| L11 | Reference, with qualifier BM |
| N1 SH | Shipper, with the load origin |
| N1 CN | Consignee, with the load destination |
| G62 | Pickup date as YYYYMMDD, qualifier 10 |
| L3 | Weight in pounds |
| SE | Segment count and control number |

The G62 date carries the date only, not the time of day. A
tender built from a load with a pickup time of 08:00 parses back
to midnight on the same date.

## 214 Shipment Status

A 214 carries a status update for a load. Segments used:

| Segment | What it carries |
| --- | --- |
| ST | 214 and the control number |
| B10 | Shipment identification, with the load reference |
| AT7 | Status code and status text |
| MS1 | Current city, taken from the load origin |
| SE | Segment count and control number |

Status code map:

| Code | Load status |
| --- | --- |
| AA | picked up |
| X1 | in transit |
| D1 | delivered |

Any other code is rejected with 422. A 214 that moves a load to
picked up stamps the pickup time when none is set. A 214 that
moves a load to delivered stamps the delivery time.

## 210 Invoice

A 210 carries an invoice for a load. Segments used:

| Segment | What it carries |
| --- | --- |
| ST | 210 and the control number |
| B3 | Invoice number, invoice date as YYYYMMDD and amount |
| L1 | Line item with the load reference and the amount |
| SE | Segment count and control number |

The invoice number is INV plus the invoice id as a six digit
number, for example INV000003. The amount carries two decimals.

## Receive Flow

All receive endpoints need dispatcher or admin. A driver gets
403. A request may send plain text, or a JSON body with an x12
field. Malformed X12 returns 422.

| Method and path | What it does |
| --- | --- |
| POST /edi/204 | Receive a 204 tender and create its load. Returns 201 on create, 200 when the reference already exists. |
| POST /edi/214 | Receive a 214 status and move its load. 422 on an unknown status code, 404 when the load is missing. |
| POST /edi/210 | Receive a 210 invoice and create its invoice row. Returns 201 on create, 200 when the load already has an invoice. 404 when the load is missing. |

A 204 creates a load with status posted, rate zero, equipment
dry van and hazmat false, because a tender carries no rate. The
lane is built from the origin and destination city codes, for
example Chicago to St Louis gives CHI plus STL in the stored lane value.
When a load with the same reference already exists the existing
load is returned and no duplicate is created.

A 210 creates an invoice with the amount from the message and
status issued. When the load already has an invoice the existing
invoice is returned and no duplicate is created.

Every received message is stored as an EDI message row with
direction inbound and status processed, and every receive writes
an audit row: edi.receive.204, edi.receive.214 or edi.receive.210.

## Send Flow

| Method and path | What it does |
| --- | --- |
| POST /edi/send/{type} | Generate and file one outbound message for a load. Type is 204, 214 or 210. Returns 201 on first send, 200 when the same message was already sent. 422 on an unknown type, 404 when the load is missing. |

The body carries load id. A 214 sent for a load uses the status
code that matches the load status: picked up sends AA, in transit
sends X1, delivered sends D1. Any other status sends AA with the
status as the text. A 210 sent for a load with no invoice on file
creates one from the load rate first, with status issued.

The outbox is a file directory, not a live trading partner
connection. Each sent message is written as one file in the
outbox directory from settings, named with the message type, the
load reference and a timestamp, ending in .x12. The row is stored
with direction outbound and status sent, and the send writes an
audit row with action edi.send.

Sending the same type for the same load a second time returns
the first message row and writes no second file.

## List Messages

| Method and path | What it does |
| --- | --- |
| GET /edi/messages | List EDI messages newest first, with filters and pagination. |

Query params: msg type (204, 214 or 210), direction (inbound or
outbound), limit (default 100, max 1000) and offset (default 0).
The response carries total, limit, offset and the page of
messages. An unknown msg type or direction returns 422.

## Who Can Do What

| Role | Can do |
| --- | --- |
| admin | Everything below. |
| dispatcher | Receive 204, 214 and 210, send outbound messages, list messages. |
| driver | Nothing on the EDI endpoints. |

Unauthenticated calls return 401. A driver calling an EDI
endpoint returns 403.

## Measured Numbers

Measured on this machine with the repo venv on 2 Dec 2026.
tests/test_edi.py holds 50 tests, all passing.
tests/test_billing.py holds 23 tests, all passing. Coverage is
100 percent on the EDI module in all four files and 100 percent
on the billing module in all three files. The full suite at the
time of this build holds 405 tests, with 404 passing. The original 197 tests in
the six original test files all pass on a clean standalone rerun. One GPS
performance test fails intermittently on a timing bound when the full suite
runs (a 60 second tick over 8000 trucks took 20.99 seconds once and 13.40
seconds once, against a 10 second bound on this shared CPU) and passes on a
standalone rerun; that test measures GPS fleet timing and is untouched by this
work. The live smoke check
ran against an in memory database and a temp outbox: receive 204
returned 201 with the load posted, receive 214 with code D1
returned 200 with the load delivered, invoice generation
returned 201, sync returned 200 with status synced and reference
QB-1, the export CSV held the header plus one row, and send 204
returned 201 with one file in the outbox.
