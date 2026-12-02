"""Password hashing, JWT tokens and role based access control."""

from datetime import datetime, timedelta, timezone

import bcrypt
import jwt
from fastapi import Depends, HTTPException, Request
from sqlalchemy.orm import Session

from dispatchplatform.config import get_settings
from dispatchplatform.db import get_session
from dispatchplatform.models import User


def hash_password(plain: str) -> str:
    """Hash a plain text password with bcrypt and return the hash."""
    settings = get_settings()
    hashed = bcrypt.hashpw(
        plain.encode("utf-8"), bcrypt.gensalt(rounds=settings.bcrypt_rounds)
    )
    return hashed.decode("utf-8")


def verify_password(plain: str, hashed: str) -> bool:
    """Check a plain text password against a bcrypt hash.

    Returns False instead of raising when the stored hash is bad.
    """
    try:
        return bcrypt.checkpw(plain.encode("utf-8"), hashed.encode("utf-8"))
    except (ValueError, TypeError):
        return False


def create_access_token(data: dict) -> str:
    """Create a signed JWT that expires after the configured minutes."""
    settings = get_settings()
    payload = dict(data)
    payload["exp"] = datetime.now(timezone.utc) + timedelta(
        minutes=settings.jwt_expire_minutes
    )
    return jwt.encode(payload, settings.jwt_secret_key, algorithm=settings.jwt_algorithm)


def decode_access_token(token: str) -> dict:
    """Decode a JWT and return its payload, or raise 401 when invalid."""
    settings = get_settings()
    try:
        return jwt.decode(
            token, settings.jwt_secret_key, algorithms=[settings.jwt_algorithm]
        )
    except jwt.PyJWTError:
        raise HTTPException(status_code=401, detail="Invalid or expired token")


def get_current_user(request: Request, db: Session = Depends(get_session)) -> User:
    """Load the user named by the Bearer token on the request."""
    header = request.headers.get("Authorization")
    if not header or not header.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Not authenticated")
    token = header[len("Bearer ") :]
    if not token:
        raise HTTPException(status_code=401, detail="Not authenticated")
    payload = decode_access_token(token)
    user = db.query(User).filter_by(username=payload.get("sub")).first()
    if user is None:
        raise HTTPException(status_code=401, detail="Invalid or expired token")
    if not user.is_active:
        raise HTTPException(status_code=401, detail="User is inactive")
    return user


def require_role(*roles: str):
    """Return a dependency that allows only the given roles."""

    def _require_role(request: Request, db: Session = Depends(get_session)) -> User:
        user = get_current_user(request, db)
        if user.role not in roles:
            raise HTTPException(status_code=403, detail="Forbidden")
        return user

    return _require_role


require_admin = require_role("admin")
require_dispatcher = require_role("admin", "dispatcher")
require_driver = require_role("admin", "driver")
