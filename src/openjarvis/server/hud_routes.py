"""Small routes the JARVIS HUD needs besides chat and speech.

    GET  /v1/hud/settings  -> {tool_model, cloud_models, project_names}
    POST /v1/hud/latency   one latency record per voice turn -> 204

The latency log is %LOCALAPPDATA%\\jarvis-hud\\logs\\latency.jsonl, one JSON
object per line, so every budget row in the spec can be measured and reported
(specs/001-jarvis-mission-control, FR-022).
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Literal, Optional

from fastapi import APIRouter, Request, Response
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field

from openjarvis.server.act_jobs import user_env_value
from openjarvis.server.act_routes import require_local_client

log = logging.getLogger(__name__)

DEFAULT_TOOL_MODEL = "claude-haiku-4-5"
LATENCY_LOG = (
    Path(os.environ.get("LOCALAPPDATA") or Path.home())
    / "jarvis-hud"
    / "logs"
    / "latency.jsonl"
)


class LatencyRecord(BaseModel):
    kind: Literal["read", "write", "chat", "wake"]
    steps: Dict[str, float] = Field(default_factory=dict)
    budget_ms: Optional[float] = None
    over: bool = False
    model: str = Field(default="", max_length=120)


def tool_model() -> str:
    return (
        os.environ.get("JARVIS_TOOL_MODEL")
        or user_env_value("JARVIS_TOOL_MODEL")
        or DEFAULT_TOOL_MODEL
    )


def _cloud_models(engine) -> List[str]:
    from openjarvis.server.cloud_router import is_cloud_model

    try:
        return [m for m in engine.list_models() if is_cloud_model(m)]
    except Exception as e:  # the HUD falls back to its own list
        log.warning("couldn't list cloud models: %s", e)
        return []


def _project_names(request: Request) -> List[str]:
    provider = getattr(request.app.state, "project_names_provider", None)
    if provider is None:
        return []
    try:
        return list(provider())
    except Exception as e:  # board not connected, Notion down: route on words only
        log.info("no project names for the HUD router: %s", e)
        return []


def _append(record: dict) -> None:
    LATENCY_LOG.parent.mkdir(parents=True, exist_ok=True)
    with LATENCY_LOG.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record) + "\n")


router = APIRouter(tags=["hud"])


@router.get("/v1/hud/settings")
async def hud_settings(request: Request) -> dict:
    require_local_client(request, body=False)
    engine = getattr(request.app.state, "engine", None)
    cloud = await asyncio.to_thread(_cloud_models, engine) if engine else []
    names = await run_in_threadpool(_project_names, request)
    return {"tool_model": tool_model(), "cloud_models": cloud, "project_names": names}


@router.get("/v1/persona")
async def get_persona(request: Request) -> dict:
    require_local_client(request, body=False)
    from openjarvis.server import persona

    text, source, path = await run_in_threadpool(persona.load_persona)
    return {"text": text, "source": source, "path": str(path)}


@router.post("/v1/hud/latency", status_code=204)
async def hud_latency(record: LatencyRecord, request: Request) -> Response:
    require_local_client(request, body=True)
    now = datetime.now().isoformat(timespec="milliseconds")
    row = {"ts": now, **record.model_dump()}
    await run_in_threadpool(_append, row)
    if record.over:
        log.warning("HUD %s turn over budget: %s", record.kind, record.steps)
    return Response(status_code=204)
