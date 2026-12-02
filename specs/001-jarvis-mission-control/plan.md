# Implementation Plan: Jarvis runs Mission Control, speaks in one voice, and wakes on "Hey Jarvis"

**Branch**: `001-jarvis-mission-control` (work lands on `main`, as Rob doesn't use PRs) | **Date**: 2026-12-02 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `specs/001-jarvis-mission-control/spec.md`

## Summary

The feature has three slices that each ship on their own.

- **P1, Mission Control by voice**:
  - The HUD gets eight board tools, and a new backend router talks to Notion through a small dedicated client. Both copy the shape of the existing Govee lights feature.
  - Board rules 1 to 7 are enforced in code:
    - one allow-listed writer;
    - `confirmed` flags on the risky writes;
    - an answer check against the words Rob actually spoke;
    - `board_text` wrapping of other agents' text.
  - A spoken yes is collected by a HUD state machine, not by a model turn.
  - Tool turns go to a separate, cheap cloud model (`JARVIS_TOOL_MODEL`, default `claude-haiku-4-5`), chosen by a deterministic pre-router.
- **P2, one persona**: `GET /v1/persona` serves `~/.openjarvis/SOUL.md`, seeded from the tracked draft. The HUD, the act runner's system prompt and the digest persona all read it.
- **P3, "Hey Jarvis"**:
  - A fourth supervised sidecar on :8732 runs openWakeWord's `hey_jarvis` model locally on the CPU, through the onnx path. It shares the mic in WASAPI shared mode.
  - It pushes `wake` events over a WebSocket. The HUD answers with a chime and its existing recording path.
- **Everywhere**: each latency-budget step is measured into `latency.jsonl`.

## Technical Context

**Language/Version**: Python 3.13 (the uv-managed `.venv`, `requires-python >=3.10,<3.14`); ES2022 browser JavaScript (`frontend/public/*.js`); Node 22 ESM (`agent_runner/*.mjs`)

**Primary Dependencies**:
- Already present: FastAPI, uvicorn, httpx 0.28, Pydantic 2, the anthropic SDK (the `inference-cloud` extra).
- **New `wake` extra**: openwakeword 0.6.0, onnxruntime and sounddevice, all pinned to the versions the lock resolves.

**Storage**: no local database.
- The Notion board is the system of record.
- `latency.jsonl` and the sidecar logs go in `%LOCALAPPDATA%\jarvis-hud\logs`.
- The persona lives at `~/.openjarvis/SOUL.md`.
- The wake models go in `%LOCALAPPDATA%\jarvis-hud\models`, outside the repo.

**Testing**:
- pytest for the backend and the sidecar logic. It uses fake senders, as `test_lights.py` does, and never touches the live network or audio.
- vitest (`frontend/`, already configured) for the HUD modules: the tool registry, the collector, the pre-router and the confirmation state machine.
- `node --test` for `policy.mjs` `buildSystemAppend()`.

**Target Platform**: Windows 10/11 desktop (Rob's PC). The HUD runs in Chrome or Edge at `localhost:5173`.

**Project Type**: a local web service (FastAPI) plus a static browser HUD, plus local Python sidecars.

**Performance Goals**:

| Path | Budget |
|---|---|
| Read: transcript to first spoken word | ≤ 1.5 s |
| Write: transcript to spoken acknowledgement | ≤ 1.0 s |
| Wake phrase to listening state | < 300 ms |
| False wakes | ≤ 1 per hour |

**Constraints**:
- **Audio**: none leaves the machine before the wake word.
- **Token**: never logged.
- **Notion rate**: about 3 requests a second, with a 60-second key cache.
- **Board structure**: not changed.
- **Cost**: tool-model spend stays at "a few pounds a month" (research R4 estimates about £3.40).
- **Licence**: the wake model is non-commercial, so it is downloaded at install and never committed.

**Scale/Scope**: one user and one machine. Tens of projects and asks; dozens of voice turns a day.

## Constitution Check

*GATE: must pass before Phase 0 research. Re-checked after Phase 1 design.*

The constitution is `.specify/memory/constitution.md` v1.6.0.

| Principle | Status | How |
|---|---|---|
| Prime Directive and VI: Complete the Scope | ✅ | All three parts are planned in full, including the venv-hardening found while planning (R15). The stretch goals, the one-breath buffer and barge-in, are tasks of their own with a recorded reason if they are cut, not silently dropped. |
| I. Modular & Composable | ✅ | `mission_control.py` is a client with no FastAPI. `*_routes.py` are thin. `jarvis-tools.js` is the one shared tool registry, which lights and Mission Control both use rather than forking a collector. The persona loader is one function shared by the persona route, the act env and the digest. |
| II. Contract Stability & SemVer | ✅ | The new contracts are versioned 1.0.0 in `contracts/`. `/v1/lights` is unchanged. `window.JarvisLights` is kept as an alias. New dependencies are pinned in `uv.lock`. |
| III. Comprehensive Tests | ✅ | Each rule and invariant in `mission-control-api.md`, plus the error codes, the HUD state machine, the pre-router, the sidecar's cooldown and suppression, and the persona fallback. |
| IV. Deterministic & Observable | ✅ | The pre-router and name resolution are pure functions. "Today" in `/report` is injected, so tests can fix the date. Every turn writes a latency record, and every Notion call logs its duration and status (never the token). |
| V. Simplicity | ✅ | There is no tool framework: the registry is a small module. There is no LLM router. Confirmation is plain state, not a model turn. Complexity Tracking is empty. |
| VII. Tracker in sync | ⚠️ N/A, recorded | OpenJarvis has no ADO or issue board. `/speckit-taskstoissues` is available if Rob wants one. Commits reference the task IDs in `tasks.md`. |
| VIII. Fresh base | ✅ | Implementation starts with `git fetch` and `git pull --ff-only` on `main`. |
| IX. Ask, then wait | ✅ | The brainstorm's "ask before deciding" items are respected. Nothing sends audio before the wake word, nothing changes the board's structure, and the tool model's default is within the cost cap. Anything over £5 a month goes to Rob. |
| X. Production changes | ✅ | Nothing is deployed. The Notion board is live data, so tests use stand-ins only, and the live checks in the quickstart are Rob-visible voice turns. |
| XI. Mechanism first | ✅ | Every design claim is marked **(checked)** or **(assumed)** in research.md. The assumptions (the onnxruntime cp313 wheel, mic sharing, read latency) each have a verification task. |
| XII. Explain every number | ✅ | Spoken counts say what they count ("six waiting, one blocking"). Truncated lists say how many were left out (`more`). |
| XIII. Bound every wait | ✅ | Notion calls time out after 10 s, with one retry capped at 2 s. HUD fetches use `AbortSignal.timeout`. A pending confirmation expires in 20 s. The `speaking` flag clears after 30 s. Sidecar start-up waits are bounded in `start.ps1`. |

**Gate result**: PASS before research and PASS after design. There are no unjustified violations.

## Project Structure

### Documentation (this feature)

```text
specs/001-jarvis-mission-control/
├── spec.md
├── plan.md              # this file
├── research.md          # Phase 0
├── data-model.md        # Phase 1
├── quickstart.md        # Phase 1
├── contracts/
│   ├── mission-control-api.md
│   ├── hud-tools.md
│   ├── persona-api.md
│   └── wake-sidecar.md
├── checklists/requirements.md
└── tasks.md             # Phase 2 (/speckit-tasks)
```

### Source Code (repository root)

```text
src/openjarvis/server/
├── mission_control.py          # NEW  Notion client, rules, name resolution, spoken messages
├── mission_control_routes.py   # NEW  /v1/mission-control router
├── hud_routes.py               # NEW  /v1/persona, /v1/hud/settings, /v1/hud/latency
├── persona.py                  # NEW  load_persona(): soul_path -> (text, source, path)
├── act_jobs.py                 # EDIT runner_env() adds JARVIS_SOUL_PATH
└── app.py                      # EDIT register the two new routers
src/openjarvis/agents/
├── morning_digest.py           # EDIT _load_persona() fills {{voice}}
└── agent_runner/policy.mjs     # EDIT buildSystemAppend() reads the persona
configs/openjarvis/
├── SOUL.md                     # NEW  tracked persona seed (from docs/jarvis-SOUL-draft.md)
└── prompts/personas/jarvis.md  # EDIT triage rules + {{voice}} only
frontend/public/
├── jarvis-tools.js             # NEW  registry, collector, pre-router, confirmation state
├── jarvis-mission-control.js   # NEW  eight mc_* tools
├── jarvis-lights.js            # EDIT register via JarvisTools (alias kept)
└── jarvis-hud.html             # EDIT persona fetch, tool dispatch, tool model, wake socket, latency
frontend/src/hud/               # NEW  vitest tests for the public modules
hud/
├── wake_sidecar.py             # NEW  :8732 openWakeWord + sounddevice + WS
├── start.ps1                   # EDIT 4th server, --extra flags, import check, SOUL seed
└── keep-running.ps1            # unchanged (generic)
tests/server/
├── test_mission_control.py     # NEW
└── test_persona.py             # NEW
tests/hud/test_wake_sidecar.py  # NEW
pyproject.toml / uv.lock        # EDIT new `wake` extra (lead only)
```

**Structure Decision**: this follows the repo's existing layout. Backend features go in `src/openjarvis/server/` as a client module plus a routes module, the way lights does. HUD browser modules go in `frontend/public/`. HUD sidecars go in `hud/`. Tests mirror the source under `tests/`. No new top-level folders.

## Parallelisation notes for `/speckit-tasks`

- **Phase 0, setup and foundation (lead, serial)**:
  - Pull `main`.
  - Add the `wake` extra and lock it. This includes the onnxruntime cp313 check.
  - Check the live Notion schema against data-model.md. This reads the schema only and writes nothing.
  - Add the `JarvisTools` registry skeleton. It is shared, so the lead owns it.
- **Then three independent lanes, each in its own worktree**:
  - **Lane A**:
    - Owns `mission_control*.py`, `test_mission_control.py`, `jarvis-mission-control.js` and its vitest tests.
    - The HUD dispatch in `ask()` is the only part that touches `jarvis-hud.html`, so it goes last and is lead-merged.
  - **Lane B**: owns `persona.py`, `hud_routes.py` (persona part), `policy.mjs`, `morning_digest.py`, the `SOUL.md` seed, `jarvis.md` and `test_persona.py`.
  - **Lane C**: owns `wake_sidecar.py`, `test_wake_sidecar.py`, and the wake part of `start.ps1`.
- **Shared files, lead-merged**:
  - `jarvis-hud.html`: each lane supplies an isolated function, and the lead wires them in.
  - `app.py`, `start.ps1`, `pyproject.toml` and `uv.lock`.
- **Serial by nature**: the live voice checks in the quickstart, and the one-hour false-wake soak.

## Complexity Tracking

No violations, so nothing to justify.
