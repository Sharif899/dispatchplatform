# Dashboard

Deliverable 7. The dashboard is a single page for dispatchers. It
shows a live summary of the fleet and the loads, a schematic map
of hubs and trucks, a load board, alerts, and recent activity. All
numbers come from the database. No number on the page is invented.
Trucks are simulated fleet data, as the brief specifies, and the
page labels them simulated.

## What each section shows

The header shows the title Dispatch Platform and a Simulated data
badge. The summary cards show fleet size, open loads, loads in
transit, unmatched loads, and stale GPS count. The schematic map
shows the 6 hubs as labelled red dots and simulated trucks as
small blue dots. The load board shows the newest loads first,
with reference, origin, destination, lane, status, carrier, and
driver. The alerts list shows stale GPS trucks and posted loads
with no carrier yet. Recent activity shows the 10 most recent
audit log rows, with action, resource, user, and time.

## Endpoints

| Method and path | Role | Purpose |
| --- | --- | --- |
| GET /dashboard | Dispatcher or admin | Serve the dashboard page |
| GET /dashboard/summary | Dispatcher or admin | Live fleet and load summary |
| GET /dashboard/map | Dispatcher or admin | Hub and truck positions for the map |
| GET /dashboard/loads | Dispatcher or admin | Load board data with filters and paging |

A driver role gets 403 on every dashboard endpoint. No token
gets 401. Limit must be 1 to 1000 and offset must be 0 or more,
else the request gets 422.

## Where the data comes from

The summary counts trucks, loads, carriers, and drivers with
real database queries. Fleet size is the count of trucks.
Trucks by status and loads by status are counts grouped by
status. Open loads are loads with status posted. Assigned loads,
in transit loads, and delivered loads are counts by status.
Unmatched loads are posted loads with no assignment row.
Stale GPS count is trucks whose last update is older than
5 minutes or is missing. Carriers active is carriers with
active true. Drivers available is drivers with status
available. Recent audit is the 10 most recent audit log rows.

The map reads hubs from the Hub table and takes latitude and
longitude for each hub code from the simulator hub coordinates.
When the Hub table is empty, the map uses the simulator hub
coordinates directly and labels them fallback coordinates.
Trucks on the map are the first 1000 trucks with a known
position, ordered by id, each with unit number, carrier name,
latitude, longitude, speed, heading, status, last update, and
simulated true.

The load board reads loads newest first, with an optional
status filter, limit with default 100 and max 1000, and offset
with default 0. Each row carries reference, origin,
destination, lane, weight in pounds, rate in dollars, status,
carrier name or null, driver name or null, and created time.
Carrier and driver names are looked up from their tables.

## The 5 second poll

The page fetches summary, map, and loads when it loads and
again every 5 seconds. Each fetch sends the bearer token in
the Authorization header. The cards, the canvas, the table,
and the alerts are rebuilt from each fresh response. If the
token is missing, the page shows a sign in form instead of
the dashboard.

## The canvas map and hub coordinates

The map is a canvas drawing. It loads no external map tiles,
no external map library, and no external font. It works
offline. Hub coordinates are real latitude and longitude
values for Chicago, Joliet, Rockford, Peoria, Gary, and
Milwaukee. The page projects them onto the canvas by taking
the smallest and largest latitude and longitude across the
hubs, adding a half degree margin on each side, then mapping
longitude to the horizontal axis and latitude to the vertical
axis with north at the top. Each hub is drawn as a red dot
with its code and name beside it. Each truck is drawn as a
small blue dot at its projected position. The map redraws on
each poll, so truck dots move as new positions arrive.

## How to sign in

Sign in on the page with a dispatcher or admin account. The
form posts the username and password to the login endpoint
and stores the returned token in local storage under the key
dispatch_token. Later visits read that token and skip the
form. The token is sent as a bearer token on every dashboard
fetch. Signing out is done by clearing local storage in the
browser. A dispatcher account can view the dashboard but
cannot seed the fleet. An admin account can view it too.

## Auth roles

Dispatcher and admin can use every dashboard endpoint.
Driver gets 403. No token gets 401. The page itself needs
the same role as the data endpoints, so a driver who opens
the page URL gets 403 and sees no data.

## Measured numbers

Measured on 2 Dec 2026 on this machine, in a test that seeds
the simulated fleet and creates 20 loads in mixed statuses,
then calls the summary endpoint and records the real result.

| Metric | Measured value |
| --- | --- |
| Fleet size | 8000 |
| Loads by status | posted 8, assigned 4, in transit 3, delivered 3, cancelled 2 |
| Stale GPS count | 0 |
| Summary response time | 63.2 ms |

The fleet size of 8000 is the seeded simulated fleet. The
loads by status add to 20, the loads created in the test.
Stale GPS is 0 because the seeded trucks were updated at
seed time, inside the 5 minute window. Response time is the
wall time for one summary call in that test, measured with
a local in memory database.

## How to run the tests

Run the full suite from the repo root with the repo venv.
The dashboard tests seed a small fleet for most cases and
seed the full 8000 truck fleet once for the measurement
test, so that test takes a few seconds.
