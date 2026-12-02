# GPS Ingestion Service

Deliverable 5. The GPS service receives GPS fixes, validates them,
stores position history, updates the latest known truck position,
and serves live positions to dispatchers. Staging runs on the
simulated fleet the brief specifies: 8,000 simulated trucks over 6
hubs and 10 lanes. Every response carries simulated true, so staging
data is never mistaken for live fleet data.

## Endpoints

| Method | Path | Role | Purpose |
| --- | --- | --- | --- |
| POST | /gps/positions | Dispatcher or admin | Store one GPS fix |
| POST | /gps/positions/batch | Dispatcher or admin | Store up to 1000 fixes |
| GET | /gps/trucks/{truck_id}/position | Dispatcher or admin | Latest position for one truck |
| GET | /gps/trucks | Dispatcher or admin | Latest positions, paginated |
| GET | /gps/stats | Dispatcher or admin | Ingestion stats with live latencies |
| POST | /gps/simulate/seed | Admin only | Seed the simulated fleet |
| POST | /gps/simulate/tick | Dispatcher or admin | Advance the simulated fleet |

A driver role gets 403 on every GPS endpoint. No token gets 401.
Unknown truck id gets 404 with detail `Truck not found`.
Validation failures get 422 from the request models, or 400 from
the service, with a clear detail message.

## Ingestion format and validation

One fix:

```json
{
  "truck_id": 12,
  "lat": 41.9,
  "lng": -87.7,
  "speed_mph": 60.0,
  "heading": 90.0,
  "recorded_at": "2026-12-02T10:00:00"
}
```

`recorded_at` is optional and defaults to now. Validation rules:

* Latitude must be from 90 South to 90 North.
* Longitude must be from 180 West to 180 East.
* Speed must be zero or more, in miles per hour.
* Heading must be from 0 to 360 degrees.
* `truck_id` must be a positive integer and name a truck that exists.
* A batch holds at most 1000 fixes.

The single fix response returns the stored position plus
`unit_number`, `recorded_at`, `simulated` true, and `processing_ms`,
the wall time spent storing that fix. The batch response returns
`accepted`, `rejected`, `errors` with an index and a reason per
rejected fix, `processing_ms` for the whole batch, and `simulated`
true. Valid fixes in a batch are stored even when other fixes in
the same batch are rejected.

The list endpoint takes `status`, `limit` with default 100 and max
1000, and `offset` with default 0, and returns `total`, `limit`,
`offset`, and `trucks`, each with `truck_id`, `unit_number`,
`carrier` name, `lat`, `lng`, `speed_mph`, `heading`,
`last_update`, `status`, and `simulated` true.

## Idempotency

Ingestion is idempotent on truck id plus recorded time. Sending
the same fix twice stores one Position row: the second send
returns the stored row and does not insert a duplicate, does not
count twice in stats, and does not move the truck again. A batch
that repeats a fix behaves the same way. This is what lets a truck
safely retry a fix it is not sure was received.

## Simulator design

The fleet is deterministic. Seeding with the same seed always
produces the same hubs, carriers, trucks, drivers and positions.
The default seed is 42 and the default fleet is 8000 trucks.

Hubs, 6 in total. Joliet is the pilot hub.

| Code | City | State | Pilot |
| --- | --- | --- | --- |
| CHI | Chicago | Illinois | No |
| JOL | Joliet | Illinois | Yes |
| RFD | Rockford | Illinois | No |
| PIA | Peoria | Illinois | No |
| GYY | Gary | Indiana | No |
| MKE | Milwaukee | Wisconsin | No |

Lanes, 10 directed lanes between these hubs. A lane string is an
origin code, a hyphen, and a destination code, for example the
Chicago to Joliet lane:

```text
CHI-JOL
JOL-CHI
CHI-RFD
RFD-CHI
JOL-MKE
MKE-JOL
CHI-PIA
PIA-CHI
JOL-GYY
GYY-JOL
```

Carriers, 40 in total, named `Carrier 01` to `Carrier 40`. Each
carrier has an MC number, a list of 2 to 4 lanes drawn from the 10
above, equipment drawn from dry van, reefer and flatbed, a truck
capacity, a rate per mile from 2.10 to 3.40, and a compliance
status that is mostly compliant with a few in review. Trucks are
assigned to carriers round robin. Each truck has a home hub, a
current lane drawn from its carrier lanes, and a position
interpolated along that lane, with speed 55 to 65 miles per hour
and a heading along the lane. Each truck has one driver, with the
same status as the truck.

A tick advances every truck along its current lane by speed times
seconds, converting miles to degrees of latitude and longitude
along the lane. The lane geometry is precomputed once at import,
so a tick over 8000 trucks stays fast. When a truck reaches its
destination it starts a new lane from its carrier lanes, beginning
at the hub it just arrived at, and its status becomes available.
Every moved truck gets a new Position row and an updated latest
position, with speed varied to between 50 and 68 miles per hour.
Latitude and longitude always stay in valid ranges because trucks
only move between the fixed hubs.

## How to seed and run a tick

Sign in first, then seed as admin. Seeding is idempotent: if
trucks already exist the call returns the existing counts without
duplicating anything. Pass `force` true to delete the fleet data
and reseed from scratch.

```text
curl -X POST http://127.0.0.1:8000/auth/login --data-urlencode "username=admin" --data-urlencode "password=YOURPASSWORD"
curl -X POST http://127.0.0.1:8000/gps/simulate/seed -H "Authorization: Bearer TOKEN" -H "Content-Type: application/json" -d '{"n_trucks": 8000, "seed": 42}'
curl -X POST http://127.0.0.1:8000/gps/simulate/tick -H "Authorization: Bearer TOKEN" -H "Content-Type: application/json" -d '{"seconds": 60}'
curl http://127.0.0.1:8000/gps/stats -H "Authorization: Bearer TOKEN"
```

Seed and tick each write one AuditLog row, with actions `gps.seed`
and `gps.tick`. The seed call also works with an empty body, which
uses the defaults of 8000 trucks and seed 42.

## Rate limits

The single fix endpoint uses the default limit from settings, 60
requests per minute. The batch endpoint allows 600 requests per
minute, because trucks report in batches. Both limits are per
client IP, enforced with slowapi, and return 429 when hit.

## Why ingestion is not audit logged per fix

The audit log records sensitive human actions, for SOC 2 evidence.
A fix is a system action at high volume: 8000 trucks reporting
every few seconds would write millions of audit rows a day and
bury the human actions the log exists to show. Seed and tick are
audited because a human asked for them. Ingestion volume is
visible instead in the stats endpoint, which counts every fix
ingested and reports real measured latencies.

## Measured performance

Measured on local SQLite in memory on 2 Dec 2026, on a VM with
1.5 shared CPUs, with the seeded fleet of 8000 simulated trucks.
The benchmark lives in `tests/test_gps_perf.py`.

| Metric | Measured value |
| --- | --- |
| Seed 8000 trucks | 1.59 s |
| Batch ingest, 1000 fixes, wall time | 1325.2 ms |
| Per fix ingest p50 | 1.266 ms |
| Per fix ingest p95 | 1.623 ms |
| Latest position query p50 | 0.220 ms |
| Latest position query p95 | 0.375 ms |
| Simulate tick, 60 s over 8000 trucks, wall time | 1.91 s |

The 5 second bar in the brief applies to one GPS update reaching
a dispatcher, which is the per fix ingest latency: p95 1.623 ms,
far under the bar. The batch wall and tick wall are bulk
throughput numbers, not the update path.

These numbers move with the hardware of the day. On the same
shared VM while other work ran, the tick measured 5.3 to 5.7 s
and the batch 2.9 s, while per fix ingest p95 stayed under 3.3 ms
in every run. Treat the headline numbers as measured on this
machine on this day, not as a guarantee.
