"""Auth module: passwords, JWT tokens, role checks, rate limits, audit."""

from dispatchplatform.auth.audit import get_client_ip, log_action
from dispatchplatform.auth.headers import SecurityHeadersMiddleware
from dispatchplatform.auth.rate_limit import limiter
from dispatchplatform.auth.router import router
from dispatchplatform.auth.security import (
    create_access_token,
    decode_access_token,
    get_current_user,
    hash_password,
    require_admin,
    require_dispatcher,
    require_driver,
    require_role,
    verify_password,
)

__all__ = [
    "SecurityHeadersMiddleware",
    "create_access_token",
    "decode_access_token",
    "get_client_ip",
    "get_current_user",
    "hash_password",
    "limiter",
    "log_action",
    "require_admin",
    "require_dispatcher",
    "require_driver",
    "require_role",
    "router",
    "verify_password",
]
