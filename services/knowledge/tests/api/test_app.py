from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient
from pydantic import BaseModel
from typer.testing import CliRunner

from al.api.app import create_app
from al.api.errors import ApiError
from al.cli import app as cli_app


def test_missing_token_is_401(api_client: TestClient) -> None:
    r = api_client.get("/v1/health", headers={"Authorization": ""})
    assert r.status_code == 401
    assert r.json()["code"] == "unauthorized"


def test_wrong_token_is_401(api_client: TestClient) -> None:
    r = api_client.get("/v1/health", headers={"Authorization": "Bearer nope"})
    assert r.status_code == 401
    assert r.json()["code"] == "unauthorized"


def test_health_ok(api_client: TestClient) -> None:
    r = api_client.get("/v1/health")
    assert r.status_code == 200
    assert r.json()["db"] is True


def test_api_error_shape(api_client: TestClient) -> None:
    @api_client.app.get("/v1/_boom")
    def boom() -> None:
        raise ApiError("x", "повідомлення")

    r = api_client.get("/v1/_boom")
    assert r.status_code == 422
    assert r.json() == {"code": "x", "message": "повідомлення", "details": {}}


def test_validation_error_shape(api_client: TestClient) -> None:
    class Body(BaseModel):
        n: int

    @api_client.app.post("/v1/_echo")
    def echo(body: Body) -> dict:
        return {"n": body.n}

    r = api_client.post("/v1/_echo", json={"n": "abc"})
    assert r.status_code == 422
    assert r.json()["code"] == "validation_error"
    assert "errors" in r.json()["details"]


def test_openapi_command_writes_json(tmp_path: Path) -> None:
    out = tmp_path / "openapi.json"
    result = CliRunner().invoke(cli_app, ["openapi", "--out", str(out)])
    assert result.exit_code == 0, result.output
    data = json.loads(out.read_text(encoding="utf-8"))
    assert "openapi" in data
    assert "/v1/health" in data["paths"]


def test_create_app_without_engine_is_lazy() -> None:
    assert create_app().title
