"""Audit logging and client IP helpers."""

import json

from sqlalchemy.orm import Session

from dispatchplatform.models import AuditLog


def log_action(db, user_id, action, resource, resource_id=None, ip_address=None, details=None):
    """Write one audit row and commit it, then return the row."""
    row = AuditLog(
        user_id=user_id,
        action=action,
        resource=resource,
        resource_id=resource_id,
        ip_address=ip_address,
        details=json.dumps(details) if details is not None else None,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def get_client_ip(request) -> str:
    """Return the client IP, preferring the forwarded for header."""
    forwarded = request.headers.get("X-Forwarded-For")
    if forwarded:
        return forwarded.split(",")[0].strip()
    if request.client is not None and request.client.host:
        return request.client.host
    return "unknown"
