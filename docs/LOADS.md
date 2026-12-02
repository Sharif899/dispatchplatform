# Loads

Loads own the load lifecycle from posted to delivered. A dispatcher
creates a load, the load moves through a fixed status machine, and
every move is written to the audit log. There is no way to jump the
machine: an illegal move is rejected with 422.

## Status Machine

A load is always in exactly one status. The allowed moves are:

| From | To |
| --- | --- |
| posted | assigned, cancelled |
| assigned | picked up, cancelled |
| picked up | in transit |
| in transit | delivered |
| delivered | invoiced |
| invoiced | none |
| cancelled | none |

Moving to picked up stamps pickup time. Moving to delivered stamps
delivery time. Invoiced and cancelled are terminal: no move out of
either status is allowed.

## Endpoints

All loads endpoints need dispatcher or admin. A driver gets 403 on
every loads endpoint.

| Method and path | What it does |
| --- | --- |
| POST /loads | Create a load. Returns 201. |
| GET /loads | List loads newest first, with filters and pagination. |
| GET /loads/{id} | Return one load. 404 when it is missing. |
| PATCH /loads/{id} | Update a load while it is posted or assigned. Else 422. |
| POST /loads/{id}/cancel | Cancel a posted or assigned load. |
| POST /loads/{id}/status | Move a load to a new status under the machine. |

Create body: origin, destination, lane, weight in pounds, rate in
dollars, plus optional reference, equipment required (default
dry van), hazmat flag (default false) and pickup time. Weight must
be greater than zero and rate must be zero or more, else the create
returns 422. When no reference is given one is generated as LD plus
a zero padded sequence number, for example LD-000001.

Update body: any of origin, destination, weight in pounds, rate in
dollars and pickup time. A load can be edited only while it is
posted or assigned. Editing a load further along the lifecycle
returns 422.

List query params: status, lane, carrier id, limit (default 100,
max 1000) and offset (default 0). The response carries total, limit,
offset and the page of loads.

## Idempotency

POST /loads reads the Idempotency Key header when one is sent. A
repeat of the same key returns the first load with 200 and creates
no duplicate, even when the body is sent again. A different key
creates a new load. The key is stored on the load and is unique.

## Who Can Do What

| Role | Can do |
| --- | --- |
| admin | Everything below, plus all driver endpoints when linked to a driver record. |
| dispatcher | Create, list, read, update, cancel and move loads. |
| driver | Nothing on the loads endpoints. Drivers use the driver API in docs/DRIVERS.md. |

Unauthenticated calls return 401. A driver calling a loads endpoint
returns 403.

## Audit

Each of these writes an audit row: create (load.create), update
(load.update), cancel (load.cancel) and every status move
(load.status, written by the service itself, so a cancel also
leaves a load.status row). The audit row carries the user, the load
id, the client IP and the details of the change.

## Notes and Limits

Equipment required and hazmat are stored on the load at create
time and used by matching. The load response carries the
idempotency key, the equipment required, the hazmat flag, the
carrier, truck and driver ids when set, and the pickup and
delivery times when stamped.
