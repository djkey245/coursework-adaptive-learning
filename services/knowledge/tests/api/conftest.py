"""Фікстури API: TestClient з тестовим токеном сервісу."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from al.api.app import create_app

TEST_TOKEN = "test-token"


@pytest.fixture()
def api_client(clean_db, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setenv("AL_SERVICE_TOKEN", TEST_TOKEN)
    app = create_app(clean_db)
    with TestClient(app, headers={"Authorization": f"Bearer {TEST_TOKEN}"}) as client:
        yield client
