# Contract: Mission Control API (`/v1/mission-control`)

Version 1.0.0. Internal to this machine, consumed only by the HUD.

**Common rules**:

- **Local only**: every route calls `require_local_client`. A foreign `Origin` gets 403, and a POST without JSON gets 415.
- **Success**: `200 {"data": <object>, "message": "<one sentence, ready to speak>"}`.
- **Errors the user can act on**: `400 {"detail": "<spoken sentence>", "code": "<code>"}`. The codes are:

| code | When | Example detail |
|---|---|---|
| `not_connected` | `NOTION_TOKEN` is missing | "Mission Control isn't connected yet, sir." |
| `not_shared` | Notion 404 | "Mission Control isn't shared with the Jarvis integration." |
| `token_refused` | Notion 401 | "The Notion token has been refused." |
| `ambiguous` | Two or more projects match (`data.candidates` lists them) | "Did you mean Omnis-QR or Omnis-QR Pro?" |
| `not_found` | No project or ask matches (`data.closest` lists the nearest) | "I can't find a project called Quizzly. Closest is Quizly." |
| `needs_confirmation` | `Killed` or `/answer` sent without `confirmed: true` | "That needs a yes from you first, sir." |
| `not_your_words` | The answer contains words that aren't in the utterance | "I can only record words you said, sir." |
| `duplicate` | An open ask on the same project already asks this (`data.existing` holds it) | "There's already an open ask for that: ask 12." |
| `bad_state` | Answering a closed ask, for example | "That one is already Answered, sir." |
| `one_question` | The ask text holds more than one question | "One question per ask, sir." |

- **Errors the user can't act on**: `502 {"detail": "I couldn't reach Notion: …"}`.
- **Tokens**: the credential never appears in any response, log line or exception message.

## Routes

### `GET /briefing`

```json
{"data": {
  "open_by_urgency": {"Blocking": 1, "Soon": 3, "Whenever": 2},
  "waiting": [{"id": 12, "project": "PQCExpose", "urgency": "Blocking",
               "board_text": {"ask": "…", "options": ["…", "…"]}}],
  "waiting_more": 3,
  "answered_not_picked_up": 2,
  "projects_by_stage": {"Building": 4, "Live": 2}
 },
 "message": "Six waiting, one of them blocking."}
```

`waiting` holds at most three items, ordered Blocking → Soon → Whenever and then oldest first. `waiting_more` is the count left out.

### `GET /asks?status=&project=&limit=3`

- `status` is one of the four statuses, or `open`, which means Waiting on Rob or Answered. The default is `Waiting on Rob`.
- `project` is a spoken name, resolved as in [data-model.md](../data-model.md).
- Returns `data.asks[]` (the same item shape as `waiting`) and `data.more`.

### `POST /asks`

```json
{"project": "quizly", "ask": "Which App Store screenshots should lead?", "type": "Decision",
 "urgency": "Soon", "context": "", "options": "1. Gameplay 2. Results", "due": null}
```

- `Raised by` is set to `Jarvis` and `Status` to `Waiting on Rob`.
- Returns `data.id`.
- Can fail with `duplicate` or `one_question`.

### `POST /asks/{id}/answer`

```json
{"answer": "option one", "utterance": "answer the PQCExpose one: option one", "confirmed": true}
```

- Writes only `Answer` and `Status=Answered`.
- Can fail with `needs_confirmation`, `not_your_words` or `bad_state`.
- `answer` and `utterance` are each at most 2,000 characters.

### `POST /asks/{id}/close`

`{"status": "Done" | "Dropped"}` writes only `Status`.

### `GET /projects?stage=&type=&limit=3`

Returns `data.projects[]` with `{key, title, stage, type, priority, next_action, last_update, open_asks}`, plus `data.more`.

### `GET /projects/{key}`

`{key}` may be a spoken name, which is resolved. Returns one project and its open asks (`board_text` wrapped).

### `POST /projects/{key}/stage`

- Body: `{"stage": "<one of 8>", "confirmed": false}`.
- `Killed` without `confirmed: true` returns `needs_confirmation`, and nothing is written.

### `POST /projects/{key}/report`

- Body: `{"update": "<one line, at most 200 characters>", "next_action": "<optional>"}`.
- Writes `Last update = "<today>: <update>"`, plus `Next action` if it is given.

### `GET /v1/hud/settings` (in `hud_routes.py`)

`{"tool_model": "claude-haiku-4-5", "cloud_models": [...], "project_names": ["quizly", "Quizly", ...]}`

- `cloud_models` lists what the backend can route right now, because the matching key is set.
- `project_names` feeds the HUD's pre-router. If the board isn't connected it is empty, and no error is raised.

### `POST /v1/hud/latency` (in `hud_routes.py`)

The body is a latency record as defined in [data-model.md](../data-model.md). It is appended to `latency.jsonl` and returns `204`.

## Invariants (each has a test)

1. No request body sent to Notion contains `in_trash`, `is_archived` or `archived`, and no `DELETE` is ever sent (rule 1).
2. Only `/answer` sends an `Answer` property (rule 2).
3. Stage `Killed` without `confirmed: true` sends nothing to Notion (rule 3).
4. `POST /asks` with two questions sends nothing (rule 4).
5. An ambiguous project name sends no write (rule 5).
6. Reads never send a write, whatever the board text says (rule 6).
7. No write contains `Ask ID`, `Open`, `Waiting on me`, `Edited` or `Raised` (rule 7).
8. A missing token returns `not_connected` without making any network call.
