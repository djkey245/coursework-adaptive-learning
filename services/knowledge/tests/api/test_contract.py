"""Контракт OpenAPI: файл у репозиторії збігається зі схемою застосунку."""

from __future__ import annotations

from pathlib import Path

from al.api.app import create_app, openapi_json

CONTRACT = Path(__file__).resolve().parents[4] / "docs" / "api" / "knowledge-v1.openapi.json"

EXPECTED_PATHS = {
    "/v1/health",
    "/v1/runs",
    "/v1/runs/{run_id}",
    "/v1/runs/{run_id}/retry",
    "/v1/runs/{run_id}/report",
    "/v1/runs/{run_id}/graph",
    "/v1/runs/{run_id}/spheres/{sphere_id}",
    "/v1/runs/{run_id}/skills",
    "/v1/runs/{run_id}/targets",
    "/v1/runs/{run_id}/roadmap",
    "/v1/runs/{run_id}/edits/preview",
    "/v1/runs/{run_id}/quiz/batch",
    "/v1/runs/{run_id}/quiz/chapters",
    "/v1/runs/{run_id}/spheres/{sphere_id}/quiz",
    "/v1/runs/{run_id}/pages",
    "/v1/runs/{run_id}/pages.pdf",
}


def test_openapi_matches_committed_file() -> None:
    actual = openapi_json(create_app())
    committed = CONTRACT.read_text(encoding="utf-8")
    assert actual == committed, (
        "Контракт змінився: al openapi --out docs/api/knowledge-v1.openapi.json"
    )


def test_contract_has_all_routes() -> None:
    schema = create_app().openapi()
    assert set(schema["paths"]) == EXPECTED_PATHS
    assert "RunProgress" in schema["components"]["schemas"]
