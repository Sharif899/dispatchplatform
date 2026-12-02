"""Database engine, session and helpers."""

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from dispatchplatform.config import get_settings
from dispatchplatform.models import Base


def get_engine():
    """Create the database engine from settings."""
    settings = get_settings()
    url = settings.database_url
    if url.startswith("sqlite"):
        return create_engine(url, connect_args={"check_same_thread": False})
    return create_engine(url)


engine = get_engine()
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


def get_session():
    """FastAPI dependency that yields a database session."""
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


def init_db() -> None:
    """Create all tables."""
    Base.metadata.create_all(bind=engine)
