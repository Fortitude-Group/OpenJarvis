"""One persona file for every place Jarvis speaks (US2)."""

from __future__ import annotations

import hashlib
import logging
import re
from pathlib import Path

import pytest

pytest.importorskip("fastapi")

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from openjarvis.agents import morning_digest  # noqa: E402
from openjarvis.server import act_jobs, hud_routes, persona  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
SEED = REPO / "configs" / "openjarvis" / "SOUL.md"
DIGEST_PERSONA = REPO / "configs" / "openjarvis" / "prompts" / "personas" / "jarvis.md"

# Film franchise proper nouns that must never appear in the persona (FR-027).
DENYLIST = [
    "Tony Stark",
    "Stark",
    "Iron Man",
    "Pepper Potts",
    "Avengers",
    "Marvel",
    "Ultron",
    "FRIDAY",
    "Stark Industries",
    "Paul Bettany",
    "Edwin Jarvis",
    "Rhodey",
    "Hulk",
    "Thanos",
]

STUB = "# Agent Persona\n\nYou are Jarvis, a helpful personal AI assistant.\n"


@pytest.fixture(autouse=True)
def _fresh_warning(monkeypatch):
    monkeypatch.setattr(persona, "_warned", False)


@pytest.fixture
def soul(tmp_path, monkeypatch):
    path = tmp_path / "SOUL.md"
    monkeypatch.setattr(persona, "soul_path", lambda: path)
    return path


def _client() -> TestClient:
    app = FastAPI()
    app.include_router(hud_routes.router)
    return TestClient(app)


def test_load_persona_reads_the_file(soul):
    soul.write_text("Dry and brief.\n", encoding="utf-8")
    text, source, path = persona.load_persona()
    assert (text, source, path) == ("Dry and brief.\n", "soul", soul)


@pytest.mark.parametrize("content", [None, b"", b"   \n", b"\xff\xfe\x00bad\x80"])
def test_load_persona_falls_back_and_warns_once(soul, caplog, content):
    if content is not None:
        soul.write_bytes(content)
    with caplog.at_level(logging.WARNING, logger=persona.__name__):
        first = persona.load_persona()
        second = persona.load_persona()
    assert first[0] == persona.FALLBACK and first[1] == "fallback"
    assert second[1] == "fallback"
    assert len([r for r in caplog.records if r.levelno == logging.WARNING]) == 1


def test_route_shape_and_no_stale_cache(soul):
    client = _client()
    soul.write_text("first voice", encoding="utf-8")
    body = client.get("/v1/persona").json()
    assert body == {"text": "first voice", "source": "soul", "path": str(soul)}
    soul.write_text("second voice", encoding="utf-8")
    assert client.get("/v1/persona").json()["text"] == "second voice"
    soul.unlink()
    body = client.get("/v1/persona").json()
    assert body["source"] == "fallback" and body["text"] == persona.FALLBACK


def test_route_refuses_foreign_origin(soul):
    resp = _client().get("/v1/persona", headers={"Origin": "https://evil.example"})
    assert resp.status_code == 403


def test_stock_hashes_cover_the_known_stubs():
    def sha(b: bytes) -> str:
        return hashlib.sha256(b).hexdigest()

    from openjarvis.cli import _bootstrap

    assert sha(_bootstrap._DEFAULT_SOUL.encode()) in persona.STOCK_STUB_SHA256
    assert sha(STUB.encode()) in persona.STOCK_STUB_SHA256
    # the 69-byte file as written on Windows (CRLF)
    assert sha(STUB.replace("\n", "\r\n").encode()) in persona.STOCK_STUB_SHA256


def test_seed_soul_copies_when_missing(tmp_path):
    seed, target = tmp_path / "seed.md", tmp_path / "home" / "SOUL.md"
    seed.write_text("the new voice", encoding="utf-8")
    assert persona.seed_soul(seed, target) == "seeded"
    assert target.read_text(encoding="utf-8") == "the new voice"


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_seed_soul_replaces_a_stock_stub(tmp_path, newline):
    seed, target = tmp_path / "seed.md", tmp_path / "SOUL.md"
    seed.write_text("the new voice", encoding="utf-8")
    target.write_bytes(STUB.replace("\n", newline).encode())
    assert persona.seed_soul(seed, target) == "seeded"
    assert target.read_text(encoding="utf-8") == "the new voice"


def test_seed_soul_never_overwrites_a_personalised_file(tmp_path):
    seed, target = tmp_path / "seed.md", tmp_path / "SOUL.md"
    seed.write_text("the new voice", encoding="utf-8")
    target.write_text("my own words", encoding="utf-8")
    assert persona.seed_soul(seed, target) == "kept"
    assert target.read_text(encoding="utf-8") == "my own words"


def test_seed_soul_reports_a_missing_seed(tmp_path):
    target = tmp_path / "SOUL.md"
    assert persona.seed_soul(tmp_path / "nope.md", target) == "missing-seed"
    assert not target.exists()


def test_runner_env_has_soul_path(monkeypatch, tmp_path):
    monkeypatch.delenv("JARVIS_SOUL_PATH", raising=False)
    monkeypatch.setattr(persona, "soul_path", lambda: tmp_path / "SOUL.md")
    assert act_jobs.runner_env()["JARVIS_SOUL_PATH"] == str(tmp_path / "SOUL.md")
    monkeypatch.setenv("JARVIS_SOUL_PATH", "elsewhere.md")
    assert act_jobs.runner_env()["JARVIS_SOUL_PATH"] == "elsewhere.md"


def _digest_persona(monkeypatch, tmp_path, soul_text):
    path = tmp_path / "SOUL.md"
    if soul_text is not None:
        path.write_text(soul_text, encoding="utf-8")
    monkeypatch.setattr(persona, "soul_path", lambda: path)
    monkeypatch.chdir(REPO)  # _load_persona finds the repo-relative prompt file
    return morning_digest._load_persona("jarvis")


def test_digest_persona_substitutes_voice_and_keeps_sections(monkeypatch, tmp_path):
    out = _digest_persona(monkeypatch, tmp_path, "UNIQUE-VOICE-LINE")
    assert "{{voice}}" not in out
    assert "UNIQUE-VOICE-LINE" in out
    for heading in ("EMAIL TRIAGE", "MESSAGE TRIAGE", "CONSTRAINTS"):
        assert heading in out
    assert "PERSONALITY" not in out and "ADDRESS:" not in out


def test_digest_persona_uses_fallback_without_a_soul(monkeypatch, tmp_path):
    out = _digest_persona(monkeypatch, tmp_path, None)
    assert persona.FALLBACK in out and "{{voice}}" not in out


@pytest.mark.parametrize("path", [SEED, DIGEST_PERSONA], ids=lambda p: p.name)
def test_no_film_names_in_persona_files(path):
    text = path.read_text(encoding="utf-8")
    # All-caps names (FRIDAY) match case-sensitively so the weekday is not a hit.
    hits = [
        n
        for n in DENYLIST
        if re.search(
            rf"(?<!\w){re.escape(n)}(?!\w)", text, 0 if n.isupper() else re.IGNORECASE
        )
    ]
    assert hits == []
