"""Tests for the HUD support routes (/v1/hud/latency, /v1/hud/settings)."""

from __future__ import annotations

import json

import pytest

pytest.importorskip("fastapi")

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from openjarvis.server import hud_routes  # noqa: E402


class FakeEngine:
    def __init__(self, models):
        self.models = models

    def list_models(self):
        return list(self.models)


@pytest.fixture(autouse=True)
def _isolate(monkeypatch, tmp_path):
    monkeypatch.setattr(hud_routes, "LATENCY_LOG", tmp_path / "logs" / "latency.jsonl")
    monkeypatch.delenv("JARVIS_TOOL_MODEL", raising=False)
    monkeypatch.setattr(hud_routes, "user_env_value", lambda name: "")


def _client(engine=None, provider=None) -> TestClient:
    app = FastAPI()
    app.include_router(hud_routes.router)
    app.state.engine = engine or FakeEngine([])
    if provider is not None:
        app.state.project_names_provider = provider
    return TestClient(app)


RECORD = {
    "kind": "write",
    "steps": {"transcript_to_first_audio": 820, "http_ms": 310},
    "budget_ms": 1000,
    "over": False,
    "model": "claude-haiku-4-5",
}


def test_latency_appends_one_json_line_per_post():
    client = _client()
    assert client.post("/v1/hud/latency", json=RECORD).status_code == 204
    assert (
        client.post("/v1/hud/latency", json={**RECORD, "kind": "read"}).status_code
        == 204
    )
    lines = hud_routes.LATENCY_LOG.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2
    first = json.loads(lines[0])
    assert first["kind"] == "write"
    assert first["steps"]["http_ms"] == 310
    assert first["ts"]  # stamped by the server


def test_latency_rejects_foreign_origin_and_bad_kind():
    client = _client()
    r = client.post(
        "/v1/hud/latency", json=RECORD, headers={"Origin": "https://evil.example"}
    )
    assert r.status_code == 403
    assert (
        client.post("/v1/hud/latency", json={**RECORD, "kind": "nope"}).status_code
        == 422
    )
    assert not hud_routes.LATENCY_LOG.exists()


def test_settings_defaults_tool_model_to_haiku():
    r = _client().get("/v1/hud/settings")
    assert r.status_code == 200
    assert r.json()["tool_model"] == "claude-haiku-4-5"


def test_settings_tool_model_from_env_then_registry(monkeypatch):
    monkeypatch.setattr(hud_routes, "user_env_value", lambda name: "claude-sonnet-4-6")
    assert _client().get("/v1/hud/settings").json()["tool_model"] == "claude-sonnet-4-6"
    monkeypatch.setenv("JARVIS_TOOL_MODEL", "gpt-4o-mini")
    assert _client().get("/v1/hud/settings").json()["tool_model"] == "gpt-4o-mini"


def test_settings_lists_only_cloud_models_the_engine_can_route():
    engine = FakeEngine(
        ["qwen3.5:4b", "claude-haiku-4-5", "claude-sonnet-4-6", "gpt-4o"]
    )
    body = _client(engine).get("/v1/hud/settings").json()
    assert body["cloud_models"] == ["claude-haiku-4-5", "claude-sonnet-4-6", "gpt-4o"]


def test_settings_project_names_come_from_the_provider():
    body = _client(provider=lambda: ["quizly", "Quizly"]).get("/v1/hud/settings").json()
    assert body["project_names"] == ["quizly", "Quizly"]


def test_settings_never_fails_on_a_broken_provider_or_engine():
    class Broken:
        def list_models(self):
            raise RuntimeError("engine down")

    def boom():
        raise RuntimeError("board not connected")

    r = _client(Broken(), boom).get("/v1/hud/settings")
    assert r.status_code == 200
    assert r.json()["project_names"] == []
    assert r.json()["cloud_models"] == []
    assert _client().get("/v1/hud/settings").json()["project_names"] == []
