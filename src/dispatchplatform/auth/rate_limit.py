"""Rate limiting for the auth module, built on slowapi."""

from slowapi import Limiter
from slowapi.util import get_remote_address

from dispatchplatform.config import get_settings

settings = get_settings()

limiter = Limiter(
    key_func=get_remote_address,
    default_limits=[f"{settings.rate_limit_per_minute}/minute"],
)
