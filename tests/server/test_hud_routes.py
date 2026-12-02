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


def test_latency_keeps_what_was_said_and_the_reply():
    client = _client()
    record = {**RECORD, "said": "close ask 2", "reply": "Ask 2 is marked Done, sir.",
              "tools": ["mc_close_ask"]}
    assert client.post("/v1/hud/latency", json=record).status_code == 204
    row = json.loads(hud_routes.LATENCY_LOG.read_text(encoding="utf-8"))
    assert row["said"] == "close ask 2"
    assert row["reply"] == "Ask 2 is marked Done, sir."
    assert row["tools"] == ["mc_close_ask"]
    too_long = {**RECORD, "said": "x" * 301}
    assert client.post("/v1/hud/latency", json=too_long).status_code == 422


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


def test_recent_latency_returns_newest_last_and_skips_bad_lines():
    client = _client()
    for ms in (900, 1200, 1500):
        steps = {"transcript_to_first_byte": ms}
        client.post("/v1/hud/latency", json={**RECORD, "kind": "chat", "steps": steps})
    with hud_routes.LATENCY_LOG.open("a", encoding="utf-8") as f:
        f.write("not json\n")
    body = client.get("/v1/hud/latency?limit=2").json()
    ttft = [r["steps"]["transcript_to_first_byte"] for r in body["records"]]
    assert ttft == [1200, 1500]


def test_recent_latency_is_empty_without_a_log():
    assert _client().get("/v1/hud/latency").json() == {"records": []}


def test_gpu_reports_the_reading(monkeypatch):
    reading = {
        "name": "RTX",
        "util": 37,
        "mem_used_mb": 5120,
        "mem_total_mb": 12288,
        "temp_c": 54,
        "power_w": 88.5,
        "power_limit_w": 350.0,
    }
    monkeypatch.setattr(hud_routes, "gpu_reading", lambda: dict(reading))
    assert _client().get("/v1/hud/gpu").json() == {"ok": True, **reading}


def test_gpu_says_so_when_there_is_no_nvidia_card(monkeypatch):
    monkeypatch.setattr(hud_routes, "gpu_reading", lambda: None)
    assert _client().get("/v1/hud/gpu").json() == {"ok": False}
