"""Mission Control routes for the HUD (contracts/mission-control-api.md).

    GET  /v1/mission-control/briefing
    GET  /v1/mission-control/asks?status=&project=&limit=3
    POST /v1/mission-control/asks
    POST /v1/mission-control/asks/{id}/answer
    POST /v1/mission-control/asks/{id}/close
    GET  /v1/mission-control/projects?stage=&type=&limit=3
    GET  /v1/mission-control/projects/{key}
    POST /v1/mission-control/projects/{key}/stage
    POST /v1/mission-control/projects/{key}/report

Success is ``{data, message}`` with ``message`` ready to speak. Errors Rob can
act on are 400 ``{detail, code, data}``; Notion trouble is 502 ``{detail}``.
Every route is local-only (403 for a foreign Origin, 415 for a POST without
JSON), checked before the body is even validated.
"""

from __future__ import annotations

import logging
from datetime import date
from typing import Any, Callable, Literal, Optional

from fastapi import APIRouter, Depends, FastAPI, Path, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from openjarvis.server.act_routes import require_local_client
from openjarvis.server.mission_control import (
    MissionControlClient,
    MissionControlError,
    NotionUnavailable,
)

log = logging.getLogger(__name__)

Stage = Literal[
    "Idea", "Spec", "Building", "Pre-launch", "Live", "Marketing", "Parked", "Killed"
]
AskType = Literal[
    "Decision", "Approval", "Review", "Info needed", "Access needed", "Manual step"
]
Urgency = Literal["Blocking", "Soon", "Whenever"]
AskStatus = Literal["Waiting on Rob", "Answered", "Done", "Dropped", "open"]
ProjectType = Literal["Product", "Showcase", "Content", "Internal"]


class RaiseAsk(BaseModel):
    project: str = Field(min_length=1, max_length=120)
    ask: str = Field(min_length=1, max_length=300)
    type: AskType
    urgency: Urgency
    context: str = Field(default="", max_length=2000)
    options: str = Field(default="", max_length=2000)
    due: Optional[date] = None


class AnswerAsk(BaseModel):
    answer: str = Field(min_length=1, max_length=2000)
    utterance: str = Field(min_length=1, max_length=2000)
    confirmed: bool = False


class CloseAsk(BaseModel):
    status: Literal["Done", "Dropped"]


class SetStage(BaseModel):
    stage: Stage
    confirmed: bool = False


class Report(BaseModel):
    update: str = Field(min_length=1, max_length=200)
    next_action: Optional[str] = Field(default=None, max_length=2000)


def install(
    app: FastAPI, client: Optional[MissionControlClient] = None
) -> MissionControlClient:
    """Cache the client on app.state and feed /v1/hud/settings its project names."""
    client = client or MissionControlClient()
    app.state.mission_control = client
    app.state.project_names_provider = client.project_names
    return client


def _client(request: Request) -> MissionControlClient:
    client = getattr(request.app.state, "mission_control", None)
    return client if client is not None else install(request.app)


def _local(request: Request) -> None:
    require_local_client(request, body=request.method == "POST")


async def _run(request: Request, fn: Callable[..., dict], *args: Any) -> Any:
    try:
        return await run_in_threadpool(fn, *args)
    except MissionControlError as e:
        return JSONResponse(
            status_code=400,
            content={"detail": e.spoken, "code": e.code, "data": e.data},
        )
    except NotionUnavailable as e:
        log.warning("mission control: %s", e)
        reason = str(e).rstrip(".")
        return JSONResponse(
            status_code=502, content={"detail": f"I couldn't reach Notion: {reason}."}
        )


router = APIRouter(
    prefix="/v1/mission-control",
    tags=["mission-control"],
    dependencies=[Depends(_local)],
)


@router.get("/briefing")
async def briefing(request: Request) -> Any:
    return await _run(request, _client(request).briefing)


@router.get("/asks")
async def list_asks(
    request: Request,
    status: AskStatus = "Waiting on Rob",
    project: Optional[str] = Query(default=None, max_length=120),
    limit: int = Query(default=3, ge=1, le=20),
) -> Any:
    return await _run(
        request, _client(request).list_asks, status, project or None, limit
    )


@router.post("/asks")
async def raise_ask(payload: RaiseAsk, request: Request) -> Any:
    c = _client(request)
    return await _run(
        request,
        c.raise_ask,
        payload.project,
        payload.ask,
        payload.type,
        payload.urgency,
        payload.context,
        payload.options,
        payload.due,
    )


@router.post("/asks/{ask_id}/answer")
async def answer_ask(
    payload: AnswerAsk, request: Request, ask_id: int = Path(ge=1)
) -> Any:
    return await _run(
        request,
        _client(request).answer_ask,
        ask_id,
        payload.answer,
        payload.utterance,
        payload.confirmed,
    )


@router.post("/asks/{ask_id}/close")
async def close_ask(
    payload: CloseAsk, request: Request, ask_id: int = Path(ge=1)
) -> Any:
    return await _run(request, _client(request).close_ask, ask_id, payload.status)


@router.get("/projects")
async def list_projects(
    request: Request,
    stage: Optional[Stage] = None,
    type: Optional[ProjectType] = None,
    limit: int = Query(default=3, ge=1, le=20),
) -> Any:
    return await _run(request, _client(request).list_projects, stage, type, limit)


@router.get("/projects/{key}")
async def project(
    request: Request, key: str = Path(min_length=1, max_length=120)
) -> Any:
    return await _run(request, _client(request).project, key)


@router.post("/projects/{key}/stage")
async def set_stage(
    payload: SetStage, request: Request, key: str = Path(min_length=1, max_length=120)
) -> Any:
    return await _run(
        request, _client(request).set_stage, key, payload.stage, payload.confirmed
    )


@router.post("/projects/{key}/report")
async def report(
    payload: Report, request: Request, key: str = Path(min_length=1, max_length=120)
) -> Any:
    return await _run(
        request, _client(request).report, key, payload.update, payload.next_action
    )
