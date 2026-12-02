"""Small routes the JARVIS HUD needs besides chat and speech.

    GET  /v1/hud/settings  -> {tool_model, cloud_models, project_names}
    POST /v1/hud/latency   one latency record per voice turn -> 204
    GET  /v1/hud/latency   the last N records, oldest first (the HUD's charts)
    GET  /v1/hud/gpu       live NVIDIA load, VRAM, temperature and power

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
    # What Rob said and what Jarvis answered, kept short, so a turn that went
    # wrong can be read back from the log rather than guessed at.
    said: str = Field(default="", max_length=300)
    reply: str = Field(default="", max_length=400)
    tools: List[str] = Field(default_factory=list, max_length=8)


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


def _recent(limit: int) -> List[dict]:
    try:
        lines = LATENCY_LOG.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    out: List[dict] = []
    for line in reversed(lines):
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
        if len(out) >= limit:
            break
    return out[::-1]


_nvml_handle = None


def gpu_reading() -> Optional[dict]:
    """One NVML reading of GPU 0, or None when there's no NVIDIA card."""
    global _nvml_handle
    try:
        import pynvml

        if _nvml_handle is None:
            pynvml.nvmlInit()
            _nvml_handle = pynvml.nvmlDeviceGetHandleByIndex(0)
        h = _nvml_handle
        mem = pynvml.nvmlDeviceGetMemoryInfo(h)
        name = pynvml.nvmlDeviceGetName(h)
        try:
            limit = pynvml.nvmlDeviceGetPowerManagementLimit(h) / 1000
        except pynvml.NVMLError:
            limit = None
        return {
            "name": name.decode() if isinstance(name, bytes) else name,
            "util": pynvml.nvmlDeviceGetUtilizationRates(h).gpu,
            "mem_used_mb": mem.used // 2**20,
            "mem_total_mb": mem.total // 2**20,
            "temp_c": pynvml.nvmlDeviceGetTemperature(h, pynvml.NVML_TEMPERATURE_GPU),
            "power_w": round(pynvml.nvmlDeviceGetPowerUsage(h) / 1000, 1),
            "power_limit_w": limit,
        }
    except Exception as e:  # no driver, no card, no pynvml: the HUD hides the row
        log.debug("no GPU reading: %s", e)
        _nvml_handle = None
        return None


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


@router.get("/v1/hud/latency")
async def hud_latency_recent(request: Request, limit: int = 30) -> dict:
    require_local_client(request, body=False)
    limit = max(1, min(limit, 200))
    return {"records": await run_in_threadpool(_recent, limit)}


@router.get("/v1/hud/gpu")
async def hud_gpu(request: Request) -> dict:
    require_local_client(request, body=False)
    reading = await run_in_threadpool(gpu_reading)
    return {"ok": True, **reading} if reading else {"ok": False}
