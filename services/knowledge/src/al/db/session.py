"""Управління підключенням до PostgreSQL та сесіями SQLAlchemy."""

from __future__ import annotations

import os
from collections.abc import Iterator
from contextlib import contextmanager

from dotenv import load_dotenv
from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker

DEFAULT_DATABASE_URL = "postgresql+psycopg://al_knowledge:al_knowledge@localhost:5433/al"
DEFAULT_TEST_DATABASE_URL = "postgresql+psycopg://al_knowledge:al_knowledge@localhost:5433/al_test"


def get_database_url(*, test: bool = False) -> str:
    """Повертає URL бази даних з оточення або значення за замовчуванням."""
    load_dotenv()
    if test:
        return os.environ.get("AL_TEST_DATABASE_URL") or DEFAULT_TEST_DATABASE_URL
    return os.environ.get("AL_DATABASE_URL") or DEFAULT_DATABASE_URL


def make_engine(url: str | None = None) -> Engine:
    """Створює SQLAlchemy Engine."""
    target_url = url or get_database_url()
    return create_engine(target_url, future=True, pool_pre_ping=True)


def make_session_factory(engine: Engine) -> sessionmaker[Session]:
    """Створює фабрику сесій без expire_on_commit."""
    return sessionmaker(bind=engine, expire_on_commit=False, future=True)


@contextmanager
def session_scope(engine: Engine) -> Iterator[Session]:
    """Контекстний менеджер транзакційної сесії з комітом або відкатом."""
    factory = make_session_factory(engine)
    session = factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
