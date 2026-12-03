"""Спільні фікстури pytest для тестів БД і клієнтів."""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from al.db.session import get_database_url, make_engine

SERVICE_DIR = Path(__file__).resolve().parent.parent

# `load_dotenv()` шукає `.env` вгору від робочої теки й підхоплює `AL_LLM_MODE` стеку
# розробника; тести мають бачити режими кроків із конфігу. Порожнє значення
# `load_dotenv` не перезаписує, а `config` трактує його як «не задано».
os.environ["AL_LLM_MODE"] = ""


def _run_migrations(url: str) -> None:
    cfg = Config(str(SERVICE_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(SERVICE_DIR / "migrations"))
    cfg.set_main_option("sqlalchemy.url", url)
    command.upgrade(cfg, "head")


@pytest.fixture(scope="session")
def engine() -> Iterator[Engine]:
    url = get_database_url(test=True)
    _run_migrations(url)
    eng = make_engine(url)
    try:
        yield eng
    finally:
        eng.dispose()


@pytest.fixture()
def db_session(engine: Engine) -> Iterator[Session]:
    connection = engine.connect()
    transaction = connection.begin()
    session = Session(bind=connection, expire_on_commit=False)
    try:
        yield session
    finally:
        session.close()
        if transaction.is_active:
            transaction.rollback()
        connection.close()


@pytest.fixture()
def clean_db(engine: Engine) -> Iterator[Engine]:
    """Очищує таблиці схеми knowledge для тестів із незалежними транзакціями."""
    with engine.begin() as conn:
        rows = (
            conn.execute(
                text(
                    "SELECT tablename FROM pg_tables "
                    "WHERE schemaname = 'knowledge' AND tablename != 'alembic_version'"
                )
            )
            .scalars()
            .all()
        )
        if rows:
            tables = ", ".join(f"knowledge.{t}" for t in rows)
            conn.execute(text(f"TRUNCATE TABLE {tables} RESTART IDENTITY CASCADE"))
    yield engine


@pytest.fixture()
def journaled_clients(db_session: Session):
    """Будує справжні журнальні `Clients` поверх сирих фейків у транзакції тесту.

    Тестові двійники, що підставляються прямо в `Clients`, обходять шар журналу
    й можуть повертати не той тип (так прогін cbcf3d3c упав на `out.value`).
    Контрактні тести кроків ідуть через цю фабрику: крок бачить ті самі типи,
    що й у живому прогоні.
    """
    from al.config import load_config
    from al.llm.base import RawClients
    from al.llm.journal import journaled

    factory = sessionmaker(
        bind=db_session.connection(),
        expire_on_commit=False,
        join_transaction_mode="create_savepoint",
    )

    def build(raw: RawClients, run_id):  # type: ignore[no-untyped-def]
        return journaled(raw, factory, run_id=run_id, prices=load_config().prices, cache=True)

    return build
