# Security

## Authentication

Users sign in with a username and a password. The password is checked
against its bcrypt hash in the database. On success the API issues a
JWT signed with HS256 and the secret from the `DISPATCH_JWT_SECRET_KEY`
environment variable. The token is valid for 60 minutes by default,
set by `DISPATCH_JWT_EXPIRE_MINUTES`.

Every later request carries the token in the `Authorization` header:

```text
Authorization: Bearer TOKEN
```

A request with no token, a malformed header, a tampered token, an
expired token, or a token for a user who no longer exists is rejected
with 401. A token for a user who has been deactivated is rejected with
401 as well, so deactivation takes effect at once.

Passwords are stored only as bcrypt hashes, never in plain text. No
endpoint ever returns a password hash.

## Roles and access

Access control is role based. There are three roles: admin, dispatcher
and driver. Each role can do only what its job needs. A request with a
valid token but the wrong role is rejected with 403.

| Role | What it can do |
| --- | --- |
| admin | Everything: manage users and roles, read and write all records, view the audit log |
| dispatcher | Loads, matching, dashboard, GPS read |
| driver | Own loads, status updates, proof of delivery |

The auth endpoints enforce the admin part of this matrix today:
registering a user and listing users require admin. The dispatcher and
driver rows are the design for the feature endpoints that arrive in
later deliverables. Each of those endpoints will use the matching
dependency (`require_dispatcher` or `require_driver`) from the auth
module, and each will be tested with the wrong role getting 403 before
it is reported done.

## First admin

The database starts with no users. Create the first admin with the
seed command. The password comes from `--password` or from the
`DISPATCH_SEED_ADMIN_PASSWORD` environment variable. It is never
printed and never stored anywhere except as a bcrypt hash.

```text
python -m dispatchplatform.auth.seed --username admin --email admin@example.com --role admin
```

The command refuses with exit code 2 when no password is given or
when the username or email already exists.

## Login and tokens

Sign in with a form post. The response holds the token.

```text
curl -X POST http://127.0.0.1:8000/auth/login --data-urlencode "username=admin" --data-urlencode "password=YOURPASSWORD"
```

The response looks like this:

```text
{"access_token": "TOKEN", "token_type": "bearer"}
```

Use the token on later calls:

```text
curl http://127.0.0.1:8000/auth/me -H "Authorization: Bearer TOKEN"
curl http://127.0.0.1:8000/auth/users -H "Authorization: Bearer TOKEN"
```

`GET /auth/me` returns the signed in user. `GET /auth/users` lists
all users and requires admin. Both return id, username, email, role,
active flag and created time. Neither returns a password hash.

## Rate limits

The default limit is 60 requests per minute per client, set by
`DISPATCH_RATE_LIMIT_PER_MINUTE` and enforced with slowapi. Login has
its own per route limit taken from the same setting, so a burst of
sign in attempts is capped on its own and does not eat the budget of
other routes. A client that exceeds a limit gets 429.

## Audit log

Every sensitive auth action writes a row to the audit log with user,
action, resource, time and IP address:

* `auth.login`: a successful sign in, with the user id.
* `auth.login.failed`: a failed sign in, with no user id, so a wrong
  password never confirms whether the username exists.
* `auth.register`: a user created by an admin, with the admin id and
  the new user id.

The client IP comes from the `X-Forwarded-For` header when present,
else from the connection. Audit rows are append only and are never
edited in place. Later deliverables add rows for load changes, match
decisions, invoice issue and role changes, using the same helper.

## Password policy

* Minimum 10 characters, enforced by request validation with 422 on
  a shorter password.
* Bcrypt with 12 rounds, set by `DISPATCH_BCRYPT_ROUNDS`.
* Passwords are hashed at creation and checked with a constant time
  compare. A bad stored hash fails closed and returns False, it never
  raises.

## Secrets from environment only

Database credentials, partner keys and the JWT secret come from the
environment, never from code. The JWT secret must be set from the
environment in production and never hardcoded. The default secret in
settings is for local development only and must not be used in
production. A secret that appears in a log is treated as an incident:
the secret is rotated and the log is purged.

## Security headers

Every response carries these headers:

* `X-Content-Type-Options: nosniff`
* `X-Frame-Options: DENY`
* `Strict-Transport-Security: max-age=31536000; includeSubDomains`
* `Content-Security-Policy: default-src 'self'`
* `Referrer-Policy: no-referrer`
* `Permissions-Policy: geolocation=(), microphone=(), camera=()`

No endpoint returns a stack trace to a client. Error responses are
short and safe, with the detail kept in server logs only.

## SOC 2 controls mapping

| Control | How the platform meets it |
| --- | --- |
| Access control | JWT auth on every endpoint except health, plus role based access with admin, dispatcher and driver |
| Audit logging | Append only audit log with actor, action, resource, time and IP for sign in, failed sign in and user creation |
| Least privilege | Each role can do only what its job needs, and no role except admin can manage users |
| Encryption in transit | TLS at the load balancer in production, plus strict transport security on every response |
| Security headers | Content security policy, framing and content type protections on every response |
| Input validation | Pydantic models validate every field before any database work, with 422 on bad input |
| Parameterized queries | All database access goes through SQLAlchemy, which parameterizes values, so no query is ever built from user input |
| Secrets handling | Secrets come from the environment only, never from code, tests or docs |
| Change control | Code changes go through review and CI, tests must pass, coverage must stay at or above 90 percent |

## What is not done yet

Single sign on and multi factor authentication are planned for
production and are not in this build. TLS is provided by the
deployment, not by the app itself. The dispatcher and driver rows of
the role matrix apply to feature endpoints that do not exist yet, so
they are design, not enforced behavior, until those endpoints land
with their own role tests.
