# Contract: Persona (`GET /v1/persona`) and its consumers

Version 1.0.0.

## `GET /v1/persona`

- Local only: it uses `require_local_client(body=False)`.
- Response: `200 {"text": "<markdown>", "source": "soul" | "fallback", "path": "<resolved soul_path>"}`.
- It reads the file on every call, with no cache. The file is small and edits must apply on the next HUD boot.
- On a missing, empty or unreadable file, `source` is `fallback`, `text` is the built-in one-line persona, and a warning is logged once per process.

## Consumers

| Consumer | How it gets the persona | Appends after it |
|---|---|---|
| HUD (`jarvis-hud.html`) | Fetches `GET /v1/persona` at boot. The hardcoded `SYSTEM` is the offline fallback. | The tool hint (lights, or the Mission Control rules) |
| Act runner (`agent_runner/policy.mjs`) | `buildSystemAppend()` reads `JARVIS_SOUL_PATH`, falling back to `~/.openjarvis/SOUL.md`, then to the built-in line | Its existing tools list and safety rules, unchanged |
| Morning digest (`morning_digest._load_persona`) | Replaces `{{voice}}` in `personas/jarvis.md` with the persona text | The triage and constraint sections of `jarvis.md` |

## Content rules

- The persona must contain no film scripts, film quotes or film character names (FR-027).
- A test scans `configs/openjarvis/SOUL.md` and `personas/jarvis.md` against a short denylist of those names.
