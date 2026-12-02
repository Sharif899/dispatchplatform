"""Auth endpoints: login, register, current user and user list."""

import re
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.security import OAuth2PasswordRequestForm
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.orm import Session

from dispatchplatform.auth.audit import get_client_ip, log_action
from dispatchplatform.auth.rate_limit import limiter
from dispatchplatform.auth.security import (
    create_access_token,
    get_current_user,
    hash_password,
    require_admin,
    verify_password,
)
from dispatchplatform.config import get_settings
from dispatchplatform.db import get_session
from dispatchplatform.models import User

router = APIRouter(prefix="/auth", tags=["auth"])

ROLES = ("admin", "dispatcher", "driver")
EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class RegisterRequest(BaseModel):
    """Body for creating a user."""

    username: str = Field(min_length=3)
    email: str
    password: str = Field(min_length=10)
    role: Literal["admin", "dispatcher", "driver"]

    @field_validator("email")
    @classmethod
    def check_email(cls, value: str) -> str:
        if not EMAIL_PATTERN.match(value):
            raise ValueError("Enter a valid email address")
        return value


class UserOut(BaseModel):
    """Public view of a user, with no password hash."""

    id: int
    username: str
    email: str
    role: str
    is_active: bool
    created_at: datetime

    model_config = {"from_attributes": True}


def _login_limit() -> str:
    """Read the per minute login limit from settings at request time."""
    return f"{get_settings().rate_limit_per_minute}/minute"


@router.post("/login")
@limiter.limit(_login_limit)
def login(
    request: Request,
    form: OAuth2PasswordRequestForm = Depends(),
    db: Session = Depends(get_session),
):
    """Sign in with username and password and receive a token."""
    user = db.query(User).filter_by(username=form.username).first()
    if user is None or not verify_password(form.password, user.hashed_password):
        log_action(
            db,
            None,
            "auth.login.failed",
            "user",
            None,
            get_client_ip(request),
            {"username": form.username},
        )
        raise HTTPException(status_code=401, detail="Incorrect username or password")
    user.last_login = datetime.utcnow()
    db.commit()
    log_action(db, user.id, "auth.login", "user", user.id, get_client_ip(request))
    token = create_access_token({"sub": user.username, "role": user.role})
    return {"access_token": token, "token_type": "bearer"}


@router.post("/register", response_model=UserOut, status_code=201)
def register(
    body: RegisterRequest,
    request: Request,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_session),
):
    """Create a user. Admin only."""
    existing = (
        db.query(User)
        .filter((User.username == body.username) | (User.email == body.email))
        .first()
    )
    if existing is not None:
        raise HTTPException(status_code=400, detail="Username or email already exists")
    user = User(
        username=body.username,
        email=body.email,
        hashed_password=hash_password(body.password),
        role=body.role,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    log_action(db, admin.id, "auth.register", "user", user.id, get_client_ip(request))
    return user


@router.get("/me", response_model=UserOut)
def me(user: User = Depends(get_current_user)):
    """Return the signed in user."""
    return user


@router.get("/users", response_model=list[UserOut])
def list_users(
    admin: User = Depends(require_admin),
    db: Session = Depends(get_session),
):
    """List all users. Admin only."""
    return db.query(User).all()
