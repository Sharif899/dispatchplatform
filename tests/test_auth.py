"""Auth tests: passwords, tokens, login, register, me, users, limits."""

import json
import os
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path

import pytest
from fastapi import HTTPException
from starlette.requests import Request

import dispatchplatform.auth as auth_module
import dispatchplatform.auth.seed as seed_module
from dispatchplatform.auth import (
    SecurityHeadersMiddleware,
    create_access_token,
    decode_access_token,
    get_client_ip,
    get_current_user,
    hash_password,
    limiter,
    log_action,
    require_admin,
    require_dispatcher,
    require_driver,
    require_role,
    router,
    verify_password,
)
from dispatchplatform.auth.rate_limit import limiter as rate_limiter
from dispatchplatform.auth.security import require_role as require_role_fn
from dispatchplatform.config import get_settings
from dispatchplatform.models import AuditLog, User

REPO_ROOT = Path(__file__).resolve().parents[1]
PASSWORD = "supersecretpw"


def make_user(db_session, username="admin", email="admin@example.com",
              password=PASSWORD, role="admin", is_active=True):
    """Create a user row directly in the test database."""
    user = User(
        username=username,
        email=email,
        hashed_password=hash_password(password),
        role=role,
        is_active=is_active,
    )
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    return user


def token_for(user, role=None):
    """Build a token for a user without going through login."""
    return create_access_token({"sub": user.username, "role": role or user.role})


def auth_headers(token):
    """Build an Authorization header for a token."""
    return {"Authorization": f"Bearer {token}"}


def make_request(token=None, headers=None, client_host="127.0.0.1"):
    """Build a bare Request for direct dependency tests."""
    raw_headers = []
    if token is not None:
        raw_headers.append((b"authorization", f"Bearer {token}".encode()))
    for name, value in (headers or {}).items():
        raw_headers.append((name.lower().encode(), value.encode()))
    scope = {
        "type": "http",
        "method": "GET",
        "path": "/auth/me",
        "headers": raw_headers,
    }
    if client_host is not None:
        scope["client"] = (client_host, 12345)
    return Request(scope)


def test_public_exports():
    assert auth_module.hash_password is hash_password
    assert auth_module.verify_password is verify_password
    assert auth_module.create_access_token is create_access_token
    assert auth_module.decode_access_token is decode_access_token
    assert auth_module.get_current_user is get_current_user
    assert auth_module.require_role is require_role_fn
    assert auth_module.require_admin is require_admin
    assert auth_module.require_dispatcher is require_dispatcher
    assert auth_module.require_driver is require_driver
    assert auth_module.limiter is rate_limiter
    assert auth_module.log_action is log_action
    assert auth_module.get_client_ip is get_client_ip
    assert auth_module.SecurityHeadersMiddleware is SecurityHeadersMiddleware
    assert auth_module.router is router
    assert require_role is require_role_fn


def test_hash_and_verify_round_trip():
    hashed = hash_password(PASSWORD)
    assert hashed != PASSWORD
    assert hashed.startswith("$2b$")
    assert verify_password(PASSWORD, hashed) is True
    assert verify_password("wrongpassword", hashed) is False


def test_hash_uses_salt_so_two_hashes_differ():
    first = hash_password(PASSWORD)
    second = hash_password(PASSWORD)
    assert first != second
    assert verify_password(PASSWORD, first) is True
    assert verify_password(PASSWORD, second) is True


def test_verify_password_bad_hash_returns_false():
    assert verify_password(PASSWORD, "not-a-valid-hash") is False
    assert verify_password(PASSWORD, "") is False


def test_token_create_and_decode_round_trip():
    token = create_access_token({"sub": "admin", "role": "admin"})
    payload = decode_access_token(token)
    assert payload["sub"] == "admin"
    assert payload["role"] == "admin"
    assert "exp" in payload


def test_decode_tampered_token_raises_401():
    token = create_access_token({"sub": "admin", "role": "admin"})
    tampered = token[:-1] + ("a" if token[-1] != "a" else "b")
    with pytest.raises(HTTPException) as excinfo:
        decode_access_token(tampered)
    assert excinfo.value.status_code == 401
    assert excinfo.value.detail == "Invalid or expired token"


def test_decode_garbage_token_raises_401():
    with pytest.raises(HTTPException) as excinfo:
        decode_access_token("garbage")
    assert excinfo.value.status_code == 401
    assert excinfo.value.detail == "Invalid or expired token"


def test_decode_expired_token_raises_401(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "jwt_expire_minutes", -1)
    token = create_access_token({"sub": "admin", "role": "admin"})
    with pytest.raises(HTTPException) as excinfo:
        decode_access_token(token)
    assert excinfo.value.status_code == 401
    assert excinfo.value.detail == "Invalid or expired token"


def test_login_success_returns_token_and_writes_audit(client, db_session):
    user = make_user(db_session)
    assert user.last_login is None
    response = client.post(
        "/auth/login", data={"username": "admin", "password": PASSWORD}
    )
    assert response.status_code == 200
    body = response.json()
    assert body["token_type"] == "bearer"
    assert body["access_token"]
    payload = decode_access_token(body["access_token"])
    assert payload["sub"] == "admin"
    assert payload["role"] == "admin"
    saved = db_session.query(User).filter_by(username="admin").one()
    assert saved.last_login is not None
    audit = db_session.query(AuditLog).filter_by(action="auth.login").one()
    assert audit.user_id == user.id
    assert audit.resource == "user"
    assert audit.resource_id == user.id
    assert audit.ip_address == "testclient"


def test_login_wrong_password_returns_401_and_failed_audit(client, db_session):
    make_user(db_session)
    response = client.post(
        "/auth/login", data={"username": "admin", "password": "wrongpassword"}
    )
    assert response.status_code == 401
    assert response.json()["detail"] == "Incorrect username or password"
    audit = db_session.query(AuditLog).filter_by(action="auth.login.failed").one()
    assert audit.user_id is None
    assert db_session.query(AuditLog).filter_by(action="auth.login").count() == 0


def test_login_unknown_user_returns_401_and_failed_audit(client, db_session):
    response = client.post(
        "/auth/login", data={"username": "ghost", "password": PASSWORD}
    )
    assert response.status_code == 401
    assert response.json()["detail"] == "Incorrect username or password"
    audit = db_session.query(AuditLog).filter_by(action="auth.login.failed").one()
    assert audit.user_id is None
    assert json.loads(audit.details)["username"] == "ghost"


def test_register_by_admin_succeeds(client, db_session):
    admin = make_user(db_session)
    response = client.post(
        "/auth/register",
        json={
            "username": "dispatch1",
            "email": "dispatch1@example.com",
            "password": "anotherpassword",
            "role": "dispatcher",
        },
        headers=auth_headers(token_for(admin)),
    )
    assert response.status_code == 201
    body = response.json()
    assert body["username"] == "dispatch1"
    assert body["email"] == "dispatch1@example.com"
    assert body["role"] == "dispatcher"
    assert body["is_active"] is True
    assert "id" in body
    assert "created_at" in body
    assert "hashed_password" not in body
    saved = db_session.query(User).filter_by(username="dispatch1").one()
    assert saved.hashed_password != "anotherpassword"
    assert verify_password("anotherpassword", saved.hashed_password) is True
    audit = db_session.query(AuditLog).filter_by(action="auth.register").one()
    assert audit.user_id == admin.id
    assert audit.resource_id == saved.id


def test_register_by_dispatcher_returns_403(client, db_session):
    dispatcher = make_user(
        db_session, username="disp", email="disp@example.com", role="dispatcher"
    )
    response = client.post(
        "/auth/register",
        json={
            "username": "newuser",
            "email": "newuser@example.com",
            "password": "anotherpassword",
            "role": "driver",
        },
        headers=auth_headers(token_for(dispatcher)),
    )
    assert response.status_code == 403
    assert response.json()["detail"] == "Forbidden"
    assert db_session.query(User).filter_by(username="newuser").count() == 0


def test_register_duplicate_username_returns_400(client, db_session):
    admin = make_user(db_session)
    response = client.post(
        "/auth/register",
        json={
            "username": "admin",
            "email": "other@example.com",
            "password": "anotherpassword",
            "role": "driver",
        },
        headers=auth_headers(token_for(admin)),
    )
    assert response.status_code == 400
    assert response.json()["detail"] == "Username or email already exists"


def test_register_duplicate_email_returns_400(client, db_session):
    admin = make_user(db_session)
    response = client.post(
        "/auth/register",
        json={
            "username": "othername",
            "email": "admin@example.com",
            "password": "anotherpassword",
            "role": "driver",
        },
        headers=auth_headers(token_for(admin)),
    )
    assert response.status_code == 400
    assert response.json()["detail"] == "Username or email already exists"


def test_register_bad_role_returns_422(client, db_session):
    admin = make_user(db_session)
    response = client.post(
        "/auth/register",
        json={
            "username": "newuser",
            "email": "newuser@example.com",
            "password": "anotherpassword",
            "role": "superuser",
        },
        headers=auth_headers(token_for(admin)),
    )
    assert response.status_code == 422


def test_register_bad_email_returns_422(client, db_session):
    admin = make_user(db_session)
    response = client.post(
        "/auth/register",
        json={
            "username": "newuser",
            "email": "not-an-email",
            "password": "anotherpassword",
            "role": "driver",
        },
        headers=auth_headers(token_for(admin)),
    )
    assert response.status_code == 422


def test_register_short_password_returns_422(client, db_session):
    admin = make_user(db_session)
    response = client.post(
        "/auth/register",
        json={
            "username": "newuser",
            "email": "newuser@example.com",
            "password": "short",
            "role": "driver",
        },
        headers=auth_headers(token_for(admin)),
    )
    assert response.status_code == 422


def test_register_short_username_returns_422(client, db_session):
    admin = make_user(db_session)
    response = client.post(
        "/auth/register",
        json={
            "username": "ab",
            "email": "newuser@example.com",
            "password": "anotherpassword",
            "role": "driver",
        },
        headers=auth_headers(token_for(admin)),
    )
    assert response.status_code == 422


def test_register_without_token_returns_401(client, db_session):
    response = client.post(
        "/auth/register",
        json={
            "username": "newuser",
            "email": "newuser@example.com",
            "password": "anotherpassword",
            "role": "driver",
        },
    )
    assert response.status_code == 401


def test_me_returns_current_user(client, db_session):
    dispatcher = make_user(
        db_session, username="disp", email="disp@example.com", role="dispatcher"
    )
    response = client.get("/auth/me", headers=auth_headers(token_for(dispatcher)))
    assert response.status_code == 200
    body = response.json()
    assert body["username"] == "disp"
    assert body["email"] == "disp@example.com"
    assert body["role"] == "dispatcher"
    assert body["is_active"] is True
    assert "hashed_password" not in body


def test_me_without_token_returns_401(client, db_session):
    response = client.get("/auth/me")
    assert response.status_code == 401
    assert response.json()["detail"] == "Not authenticated"


def test_me_with_tampered_token_returns_401(client, db_session):
    admin = make_user(db_session)
    token = token_for(admin)
    tampered = token[:-1] + ("a" if token[-1] != "a" else "b")
    response = client.get("/auth/me", headers=auth_headers(tampered))
    assert response.status_code == 401
    assert response.json()["detail"] == "Invalid or expired token"


def test_me_with_wrong_scheme_returns_401(client, db_session):
    admin = make_user(db_session)
    response = client.get(
        "/auth/me", headers={"Authorization": f"Token {token_for(admin)}"}
    )
    assert response.status_code == 401
    assert response.json()["detail"] == "Not authenticated"


def test_me_with_bearer_and_no_token_returns_401(client, db_session):
    response = client.get("/auth/me", headers={"Authorization": "Bearer "})
    assert response.status_code == 401


def test_me_with_expired_token_returns_401(client, db_session, monkeypatch):
    admin = make_user(db_session)
    monkeypatch.setattr(get_settings(), "jwt_expire_minutes", -1)
    token = token_for(admin)
    monkeypatch.setattr(get_settings(), "jwt_expire_minutes", 60)
    response = client.get("/auth/me", headers=auth_headers(token))
    assert response.status_code == 401
    assert response.json()["detail"] == "Invalid or expired token"


def test_me_with_inactive_user_returns_401(client, db_session):
    user = make_user(db_session, is_active=False)
    response = client.get("/auth/me", headers=auth_headers(token_for(user)))
    assert response.status_code == 401
    assert response.json()["detail"] == "User is inactive"


def test_users_by_admin_returns_list_without_hashes(client, db_session):
    admin = make_user(db_session)
    make_user(db_session, username="disp", email="disp@example.com", role="dispatcher")
    make_user(db_session, username="drv", email="drv@example.com", role="driver")
    response = client.get("/auth/users", headers=auth_headers(token_for(admin)))
    assert response.status_code == 200
    body = response.json()
    assert len(body) == 3
    names = sorted(item["username"] for item in body)
    assert names == ["admin", "disp", "drv"]
    for item in body:
        assert "hashed_password" not in item
        assert set(item.keys()) == {
            "id", "username", "email", "role", "is_active", "created_at",
        }


def test_users_by_driver_returns_403(client, db_session):
    driver = make_user(
        db_session, username="drv", email="drv@example.com", role="driver"
    )
    response = client.get("/auth/users", headers=auth_headers(token_for(driver)))
    assert response.status_code == 403
    assert response.json()["detail"] == "Forbidden"


def test_users_by_dispatcher_returns_403(client, db_session):
    dispatcher = make_user(
        db_session, username="disp", email="disp@example.com", role="dispatcher"
    )
    response = client.get("/auth/users", headers=auth_headers(token_for(dispatcher)))
    assert response.status_code == 403


def test_get_current_user_direct_missing_header(db_session):
    with pytest.raises(HTTPException) as excinfo:
        get_current_user(make_request(), db_session)
    assert excinfo.value.status_code == 401
    assert excinfo.value.detail == "Not authenticated"


def test_get_current_user_direct_deleted_user(db_session):
    user = make_user(db_session)
    token = token_for(user)
    db_session.delete(user)
    db_session.commit()
    with pytest.raises(HTTPException) as excinfo:
        get_current_user(make_request(token=token), db_session)
    assert excinfo.value.status_code == 401
    assert excinfo.value.detail == "Invalid or expired token"


def test_get_current_user_direct_token_without_sub(db_session):
    make_user(db_session)
    token = create_access_token({"role": "admin"})
    with pytest.raises(HTTPException) as excinfo:
        get_current_user(make_request(token=token), db_session)
    assert excinfo.value.status_code == 401
    assert excinfo.value.detail == "Invalid or expired token"


def test_require_dispatcher_allows_dispatcher_and_admin(db_session):
    dispatcher = make_user(
        db_session, username="disp", email="disp@example.com", role="dispatcher"
    )
    admin = make_user(db_session, username="boss", email="boss@example.com")
    check = require_dispatcher
    assert check(make_request(token=token_for(dispatcher)), db_session).username == "disp"
    assert check(make_request(token=token_for(admin)), db_session).username == "boss"


def test_require_dispatcher_blocks_driver(db_session):
    driver = make_user(
        db_session, username="drv", email="drv@example.com", role="driver"
    )
    with pytest.raises(HTTPException) as excinfo:
        require_dispatcher(make_request(token=token_for(driver)), db_session)
    assert excinfo.value.status_code == 403
    assert excinfo.value.detail == "Forbidden"


def test_require_driver_allows_driver_and_admin(db_session):
    driver = make_user(
        db_session, username="drv", email="drv@example.com", role="driver"
    )
    admin = make_user(db_session)
    assert require_driver(make_request(token=token_for(driver)), db_session).username == "drv"
    assert require_driver(make_request(token=token_for(admin)), db_session).username == "admin"


def test_require_driver_blocks_dispatcher(db_session):
    dispatcher = make_user(
        db_session, username="disp", email="disp@example.com", role="dispatcher"
    )
    with pytest.raises(HTTPException) as excinfo:
        require_driver(make_request(token=token_for(dispatcher)), db_session)
    assert excinfo.value.status_code == 403


def test_require_admin_direct_blocks_dispatcher(db_session):
    dispatcher = make_user(
        db_session, username="disp", email="disp@example.com", role="dispatcher"
    )
    with pytest.raises(HTTPException) as excinfo:
        require_admin(make_request(token=token_for(dispatcher)), db_session)
    assert excinfo.value.status_code == 403


def test_log_action_stores_details_as_json(db_session):
    row = log_action(
        db_session, None, "matching.run", "load", 7, "10.0.0.1",
        {"score": 0.92},
    )
    assert row.id is not None
    assert row.action == "matching.run"
    assert row.resource_id == 7
    assert row.ip_address == "10.0.0.1"
    assert json.loads(row.details) == {"score": 0.92}
    saved = db_session.query(AuditLog).filter_by(action="matching.run").one()
    assert saved.user_id is None


def test_log_action_without_details_stores_none(db_session):
    row = log_action(db_session, None, "system.tick", "system")
    assert row.details is None
    assert row.resource_id is None
    assert row.ip_address is None


def test_get_client_ip_prefers_forwarded_header():
    request = make_request(headers={"X-Forwarded-For": "203.0.113.9, 10.0.0.1"})
    assert get_client_ip(request) == "203.0.113.9"


def test_get_client_ip_falls_back_to_client_host():
    request = make_request(client_host="192.0.2.5")
    assert get_client_ip(request) == "192.0.2.5"


def test_get_client_ip_unknown_when_no_client():
    request = make_request(client_host=None)
    assert get_client_ip(request) == "unknown"


def test_security_headers_present_on_health(client):
    response = client.get("/health")
    assert response.status_code == 200
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert response.headers["X-Frame-Options"] == "DENY"
    assert response.headers["Strict-Transport-Security"] == (
        "max-age=31536000; includeSubDomains"
    )
    assert response.headers["Content-Security-Policy"] == "default-src 'self'"
    assert response.headers["Referrer-Policy"] == "no-referrer"
    assert response.headers["Permissions-Policy"] == (
        "geolocation=(), microphone=(), camera=()"
    )


def test_security_headers_present_on_auth_response(client, db_session):
    admin = make_user(db_session)
    response = client.get("/auth/me", headers=auth_headers(token_for(admin)))
    assert response.status_code == 200
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert response.headers["X-Frame-Options"] == "DENY"


def test_login_records_forwarded_ip_in_audit(client, db_session):
    make_user(db_session)
    response = client.post(
        "/auth/login",
        data={"username": "admin", "password": PASSWORD},
        headers={"X-Forwarded-For": "203.0.113.9"},
    )
    assert response.status_code == 200
    audit = db_session.query(AuditLog).filter_by(action="auth.login").one()
    assert audit.ip_address == "203.0.113.9"


def test_seed_create_admin_duplicate_username(db_session):
    make_user(db_session)
    with pytest.raises(ValueError, match="already exists"):
        seed_module.create_admin(
            db_session, "admin", "fresh@example.com", "admin", PASSWORD
        )


def test_seed_create_admin_duplicate_email(db_session):
    make_user(db_session)
    with pytest.raises(ValueError, match="already exists"):
        seed_module.create_admin(
            db_session, "fresh", "admin@example.com", "admin", PASSWORD
        )


def test_seed_create_admin_hashes_password(db_session):
    user = seed_module.create_admin(
        db_session, "seeded", "seeded@example.com", "admin", PASSWORD
    )
    assert user.username == "seeded"
    assert user.role == "admin"
    assert user.hashed_password != PASSWORD
    assert verify_password(PASSWORD, user.hashed_password) is True


def test_seed_main_success(db_session, monkeypatch, capsys):
    @contextmanager
    def fake_session():
        yield db_session

    monkeypatch.setattr(seed_module, "SessionLocal", fake_session)
    monkeypatch.setattr(seed_module, "init_db", lambda: None)
    code = seed_module.main(
        ["--username", "seeded", "--email", "seeded@example.com",
         "--role", "admin", "--password", PASSWORD]
    )
    assert code == 0
    assert "Created user seeded with role admin" in capsys.readouterr().out
    saved = db_session.query(User).filter_by(username="seeded").one()
    assert verify_password(PASSWORD, saved.hashed_password) is True


def test_seed_main_password_from_env(db_session, monkeypatch, capsys):
    @contextmanager
    def fake_session():
        yield db_session

    monkeypatch.setattr(seed_module, "SessionLocal", fake_session)
    monkeypatch.setattr(seed_module, "init_db", lambda: None)
    monkeypatch.setenv("DISPATCH_SEED_ADMIN_PASSWORD", PASSWORD)
    code = seed_module.main(
        ["--username", "envadmin", "--email", "env@example.com"]
    )
    assert code == 0
    assert "Created user envadmin with role admin" in capsys.readouterr().out


def test_seed_main_no_password_returns_2(db_session, monkeypatch, capsys):
    monkeypatch.setattr(seed_module, "init_db", lambda: None)
    monkeypatch.delenv("DISPATCH_SEED_ADMIN_PASSWORD", raising=False)
    code = seed_module.main(
        ["--username", "nopw", "--email", "nopw@example.com"]
    )
    assert code == 2
    assert "no password" in capsys.readouterr().err
    assert db_session.query(User).filter_by(username="nopw").count() == 0


def test_seed_main_duplicate_returns_2(db_session, monkeypatch, capsys):
    make_user(db_session)

    @contextmanager
    def fake_session():
        yield db_session

    monkeypatch.setattr(seed_module, "SessionLocal", fake_session)
    monkeypatch.setattr(seed_module, "init_db", lambda: None)
    code = seed_module.main(
        ["--username", "admin", "--email", "fresh@example.com",
         "--password", PASSWORD]
    )
    assert code == 2
    assert "already exists" in capsys.readouterr().err


def test_seed_cli_end_to_end(tmp_path):
    db_file = tmp_path / "seed.db"
    env = dict(os.environ)
    env["DISPATCH_DATABASE_URL"] = f"sqlite:///{db_file}"
    env["DISPATCH_SEED_ADMIN_PASSWORD"] = PASSWORD
    env["PYTHONPATH"] = "src"
    args = [
        sys.executable, "-m", "dispatchplatform.auth.seed",
        "--username", "admin", "--email", "admin@example.com",
        "--role", "admin",
    ]
    first = subprocess.run(
        args, capture_output=True, text=True, env=env, cwd=REPO_ROOT
    )
    assert first.returncode == 0
    assert "Created user admin with role admin" in first.stdout
    assert PASSWORD not in first.stdout
    assert PASSWORD not in first.stderr

    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    engine = create_engine(f"sqlite:///{db_file}")
    session = sessionmaker(bind=engine)()
    saved = session.query(User).filter_by(username="admin").one()
    assert saved.role == "admin"
    assert verify_password(PASSWORD, saved.hashed_password) is True
    session.close()

    second = subprocess.run(
        args, capture_output=True, text=True, env=env, cwd=REPO_ROOT
    )
    assert second.returncode == 2
    assert "already exists" in second.stderr

    env_no_password = dict(env)
    env_no_password.pop("DISPATCH_SEED_ADMIN_PASSWORD", None)
    third = subprocess.run(
        [sys.executable, "-m", "dispatchplatform.auth.seed",
         "--username", "other", "--email", "other@example.com"],
        capture_output=True, text=True, env=env_no_password, cwd=REPO_ROOT,
    )
    assert third.returncode == 2
    assert "no password" in third.stderr


def test_login_rate_limit_returns_429(client, db_session, monkeypatch):
    make_user(db_session)
    limiter._storage.reset()
    monkeypatch.setattr(get_settings(), "rate_limit_per_minute", 3)
    try:
        for attempt in range(3):
            response = client.post(
                "/auth/login", data={"username": "admin", "password": PASSWORD}
            )
            assert response.status_code == 200, f"attempt {attempt} failed"
        limited = client.post(
            "/auth/login", data={"username": "admin", "password": PASSWORD}
        )
        assert limited.status_code == 429
    finally:
        limiter._storage.reset()
