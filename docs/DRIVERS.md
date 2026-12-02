# Drivers

The driver API is the driver side of the platform: a driver sees
only the loads assigned to them, accepts an assigned load, moves it
through pickup and delivery, and uploads proof of delivery. Every
endpoint needs driver or admin, and a driver who is not linked to a
driver record gets 403.

## How a Driver User Links to a Driver Record

A User row has a driver id column that points at a Driver row. The
sign in user for a driver must have that column set to the id of
their Driver record. The link is set when the user is created, by
an admin, in the database. Without the link the driver API refuses
every call with 403, because the API cannot tell which driver the
user is.

A dispatcher has no driver link and gets 403 on every driver
endpoint. An admin may call driver endpoints only when their own
user row is linked to a Driver record.

## Endpoints

| Method and path | What it does |
| --- | --- |
| GET /drivers/me/loads | List my assigned loads newest first, with pagination. |
| POST /drivers/me/loads/{id}/accept | Accept a load assigned to me. |
| POST /drivers/me/loads/{id}/status | Move one of my loads to picked up, in transit or delivered. |
| POST /drivers/me/loads/{id}/pod | Upload proof of delivery for one of my loads. |

List query params: status, limit (default 100, max 1000) and offset
(default 0). The response carries total, limit, offset and the page
of loads. Loads assigned to other drivers never appear in the list.

## Accept

Accept needs a load assigned to me with status assigned. Accepting
stamps accepted time on the Assignment row and writes an audit row
with action driver.accept. Accepting a load that belongs to another
driver returns 403. Accepting a load that is already picked up or
further along returns 422. Accepting a missing load returns 404.

## Status Updates

A driver may move a load only to picked up, in transit or
delivered, and only along the shared status machine from
docs/LOADS.md: assigned to picked up, picked up to in transit, in
transit to delivered. Any other move returns 422, for example
assigned straight to delivered, or picked up to cancelled. Moving
a load that belongs to another driver returns 403. Each move writes
an audit row with action driver.status. Moving to picked up stamps
pickup time and moving to delivered stamps delivery time.

## Proof of Delivery Upload

POST /drivers/me/loads/{id}/pod is a multipart form:

| Field | Required | What it is |
| --- | --- | --- |
| file | yes | The proof of delivery file. |
| signed_by | yes | The name of the person who signed for the load. |
| note | no | A short note, for example where the load was left. |

The load must be assigned to me and be in transit or delivered.
Uploading for a load in an earlier status returns 422. Uploading
for a load that belongs to another driver returns 403. A missing
file, an empty file or a missing signer returns 422.

A good upload returns 201 with the created proof of delivery: id,
load id, driver id, signed by, note, file path and delivered time.
The file is saved under the configured pod directory with a safe
name built from the load reference, a timestamp and the original
file extension. Directory parts in the given filename are stripped,
so a filename such as ../../evil.txt cannot escape the pod
directory. The load is moved to delivered when it is not already
delivered, delivery time is stamped, a ProofOfDelivery row is
created, and an audit row with action driver.pod is written.

## Errors

| Code | Meaning |
| --- | --- |
| 401 | No token, or the token is invalid. |
| 403 | The load belongs to another driver, the user has no driver link, or the role is not driver or admin. |
| 404 | The load is missing. |
| 422 | Illegal status move, wrong status for proof of delivery, missing file or signer, or bad input. |
