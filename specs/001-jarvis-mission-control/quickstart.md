# Quickstart: validating Jarvis Mission Control, one persona, "Hey Jarvis"

How to prove the feature works from start to finish. Contracts: [mission-control-api](contracts/mission-control-api.md), [hud-tools](contracts/hud-tools.md), [persona-api](contracts/persona-api.md), [wake-sidecar](contracts/wake-sidecar.md).

## Prerequisites

- **Notion token**: a Notion internal integration named Jarvis, shared with the **Mission Control** page only. Rob sets its token in a new terminal with `setx NOTION_TOKEN "…"`. Never paste the token into a chat.
- **Anthropic key**: `ANTHROPIC_API_KEY` set in the user environment, for the tool model.
- **Packages**: `uv sync --inexact --extra desktop --extra inference-cloud --extra wake --extra dev`.
- **Wake models**: `uv run --extra wake python hud/wake_sidecar.py --download`.

## 1. Automated tests (no network: Notion, the cloud models and audio are all stand-ins)

```powershell
uv run --extra dev pytest tests/server/test_mission_control.py tests/server/test_persona.py tests/hud/test_wake_sidecar.py -q
cd frontend; npx vitest run src/hud
```

**Expected**: everything passes. One test per board rule, plus tests for the missing token, a duplicate ask, an ambiguous name and a foreign Origin.

## 2. Start everything

```powershell
E:\jarvis\start-jarvis.ps1 -Restart
```

**Expected**: the script prints `ok` for the backend, TTS sidecar, wake sidecar and frontend, then `HUD page is served` and `speech-to-text warmed up`.

## 3. Mission Control by voice (SC-004)

Say each line to the HUD and check the reply, then the board.

| Say | Hear (roughly) | Board after |
|---|---|---|
| "What's waiting on me?" | Count by urgency, at most three asks, then an offer of the rest | unchanged |
| "Answer the PQCExpose one: option one" | A read-back, then "Shall I send it?". Say "yes" | Answer = "option one", Status = Answered |
| "Move Quizly to Live" | "Quizly is now Live, sir." | Stage = Live |
| "What's the state of Omnis-QR?" | Stage, next action, last update, open asks | unchanged |
| "Move Quizly to Killed", then "no" | "That needs a yes… Left as it was, sir." | unchanged |

Then check the board's page history: no row was deleted or archived, and no read-only field was written (SC-009).

## 4. Latency (SC-001 to SC-003)

```powershell
uv run python -c "import json,statistics as s,os;r=[json.loads(l) for l in open(os.path.expandvars(r'%LOCALAPPDATA%\jarvis-hud\logs\latency.jsonl'))];[print(k,len(v),'p50',s.median(v),'p95',sorted(v)[int(len(v)*.95)-1 if len(v)>1 else 0],'over',sum(x>b for x in v)) for k,b in (('read',1500),('write',1000),('wake',300)) for v in [[sum(x['steps'].values()) if k=='wake' else x['steps'].get('transcript_to_first_audio',0) for x in r if x['kind']==k]] if v]"
```

**Expected**: the median and 95th percentile are within budget for each row. Rows over budget are reported with their numbers, not hidden.

## 5. One persona (SC-006)

1. Add the line `Always call a bug "a gremlin".` to `~/.openjarvis/SOUL.md`.
2. Reload the HUD and ask it about a bug.
3. Start an act task that fails.
4. Run the digest.

**Expected**: all three use "gremlin". Then remove the line.

## 6. Wake word (SC-003, SC-007, SC-008)

1. Click another window, so the HUD is unfocused, then say "Hey Jarvis" from across the room. **Expected**: a chime, the listening state, and a `wake` row in `latency.jsonl` under 300 ms.
2. While the sidecar holds the mic, press the HUD mic and speak. **Expected**: recording still works (FR-029).
3. Stop the wake sidecar and reload the HUD. **Expected**: the browser wake word, "Jarvis", still works (FR-033).
4. Leave everything running for one hour of normal office noise, with a few spoken replies from Jarvis. Then count the `wake` lines in the wake log that weren't real wakes. **Goal**: at most one.
