"""FastAPI application factory."""

from fastapi import FastAPI
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from slowapi.middleware import SlowAPIMiddleware

from dispatchplatform.auth import limiter
from dispatchplatform.auth import router as auth_router
from dispatchplatform.auth.headers import SecurityHeadersMiddleware
from dispatchplatform.billing import router as billing_router
from dispatchplatform.config import get_settings
from dispatchplatform.dashboard import router as dashboard_router
from dispatchplatform.drivers import router as drivers_router
from dispatchplatform.edi import router as edi_router
from dispatchplatform.gps import router as gps_router
from dispatchplatform.loads import router as loads_router
from dispatchplatform.matching import router as matching_router
from dispatchplatform.migration import router as migration_router

# All feature routers are mounted here. Each module exposes its
# router from its own package __init__, and this list is the one
# place that wires them into the application.
routers = [
    auth_router,
    gps_router,
    loads_router,
    drivers_router,
    matching_router,
    edi_router,
    billing_router,
    migration_router,
    dashboard_router,
]


def create_app() -> FastAPI:
    """Create and return the FastAPI application."""
    settings = get_settings()
    application = FastAPI(title="Dispatch Platform", version=settings.app_version)
    application.state.limiter = limiter
    application.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)
    application.add_middleware(SlowAPIMiddleware)
    application.add_middleware(SecurityHeadersMiddleware)
    for router in routers:
        application.include_router(router)

    @application.get("/health")
    def health():
        return {
            "status": "ok",
            "service": "dispatchplatform",
            "version": settings.app_version,
        }

    return application


app = create_app()
