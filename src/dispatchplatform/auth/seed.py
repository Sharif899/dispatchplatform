"""CLI to create the first admin user.

Usage:
    python -m dispatchplatform.auth.seed --username admin --email admin@halvorsenfreight.com --role admin
    Password comes from --password or DISPATCH_SEED_ADMIN_PASSWORD.
"""

import argparse
import os
import sys

from dispatchplatform.auth.security import hash_password
from dispatchplatform.db import SessionLocal, init_db
from dispatchplatform.models import User

ROLES = ("admin", "dispatcher", "driver")


def create_admin(db, username, email, role, password):
    """Create a user with a hashed password, or raise ValueError if taken."""
    if db.query(User).filter_by(username=username).first() is not None:
        raise ValueError(f"Username {username} already exists")
    if db.query(User).filter_by(email=email).first() is not None:
        raise ValueError(f"Email {email} already exists")
    user = User(
        username=username,
        email=email,
        hashed_password=hash_password(password),
        role=role,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def main(argv=None) -> int:
    """Parse args, create the first admin user, return an exit code."""
    parser = argparse.ArgumentParser(description="Create the first admin user")
    parser.add_argument("--username", required=True)
    parser.add_argument("--email", required=True)
    parser.add_argument("--role", default="admin", choices=list(ROLES))
    parser.add_argument("--password", default=None)
    args = parser.parse_args(argv)
    password = args.password or os.environ.get("DISPATCH_SEED_ADMIN_PASSWORD")
    if not password:
        print(
            "error: no password given, pass --password or set "
            "DISPATCH_SEED_ADMIN_PASSWORD",
            file=sys.stderr,
        )
        return 2
    init_db()
    with SessionLocal() as db:
        try:
            user = create_admin(db, args.username, args.email, args.role, password)
        except ValueError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
    print(f"Created user {user.username} with role {user.role}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
