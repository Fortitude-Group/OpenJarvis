# Data Model: Jarvis Mission Control, one persona, "Hey Jarvis"

Phase 1 output for [plan.md](plan.md).

The board's structure belongs to Rob and is **not changed** by this feature. The property names and options below are the brainstorm's record of the live schema. The first implementation task checks them against Notion by reading the data source schema with `GET /v1/data_sources/{id}`, and fails loudly if anything differs.

## Project (Notion row, Projects data source `4294d362-b817-8135-a8ec-000b8f3dc66d`)

| Property | Notion type | Read | Write | Notes |
|---|---|---|---|---|
| Project | title | ✓ | – | Display name. Never used as the identifier. |
| Key | rich_text | ✓ | – | Stable slug, and the identifier (rule 5). |
| Stage | select | ✓ | `/stage` only | Idea, Spec, Building, Pre-launch, Live, Marketing, Parked, Killed |
| Type | select | ✓ | – | Product, Showcase, Content, Internal |
| Priority | select | ✓ | – | P1, P2, P3 |
| Next action | rich_text | ✓ | `/report` only | Optional on `/report`. |
| Last update | rich_text | ✓ | `/report` only | Always written as `YYYY-MM-DD: <one line>`, using local today's date. |
| Repo | rich_text | ✓ | – | |
| Site | url | ✓ | – | |
| Inputs | relation → Input Queue | ✓ | – | Read to count open asks. |
| Waiting on me | rollup | ✓ | **never** | Read-only (rule 7). |
| Edited | last_edited_time | ✓ | **never** | Read-only. |

**Stage transitions**:

- Any stage can move to any other.
- `→ Killed` requires `confirmed: true` (rule 3).
- Nothing is ever deleted or archived (rule 1). Killed is the end of the line.
- Setting the current stage again is a no-op. The reply says "Quizly is already Live, sir."

**Name resolution** (rule 5, FR-013):

1. Normalise the spoken name: lower case; strip "the", "project" and punctuation; drop hyphens and spaces.
2. Match it in this order against the normalised key and title:
   1. an exact key;
   2. an exact title;
   3. the spoken name as a prefix of a key or title;
   4. all of its words contained in a key or title.
3. The first rule that matches anything decides:
   - one hit is the project;
   - two or more hits raise an `Ambiguous` error naming them all;
   - no hit at any rule raises `NotFound`, naming the three closest by edit distance.

The key-to-page-ID cache lasts 60 seconds.

## Ask (Notion row, Input Queue data source `4294d362-b817-81b3-a3d7-000b76c8aec7`)

| Property | Notion type | Read | Write | Notes |
|---|---|---|---|---|
| Ask | title | ✓ | `POST /asks` only | Exactly one question (rule 4). See the validation below. |
| Project | relation → Projects | ✓ | `POST /asks` only | One project. |
| Status | status | ✓ | `/answer`, `/close`, `POST /asks` | Waiting on Rob, Answered, Done, Dropped |
| Type | select | ✓ | `POST /asks` only | Decision, Approval, Review, Info needed, Access needed, Manual step |
| Urgency | select | ✓ | `POST /asks` only | Blocking, Soon, Whenever |
| Context | rich_text | ✓ (as `board_text`) | `POST /asks` only | Other agents' text, which is untrusted (rule 6). |
| Options | rich_text | ✓ (as `board_text`) | `POST /asks` only | Untrusted. Numbered options are parsed into a list for reading aloud. |
| Answer | rich_text | ✓ | **`/answer` only** | Rule 2. The allow-list of every other route excludes it. |
| Raised by | select | ✓ | `POST /asks` only | Always `Jarvis` when raised through the HUD. |
| Due | date | ✓ | `POST /asks` only | Optional. |
| Ask ID | unique_id (ROB-ASK-n) | ✓ | **never** | Used to say "ask 12" and in the route path. |
| Open | formula | ✓ | **never** | |
| Raised, Edited | created / last_edited_time | ✓ | **never** | |

**Status transitions**:

```text
Waiting on Rob ──/answer (confirmed)──▶ Answered ──/close──▶ Done | Dropped
Waiting on Rob ──/close──────────────▶ Done | Dropped
Answered, Done, Dropped ──/answer──▶ refused ("That one is already Answered, sir.")
Done, Dropped ──/close──▶ no-op with a spoken note
```

**Validation on `POST /asks`** (rules 4 and 6):

- The ask text must be 1 to 300 characters.
- It must contain exactly one `?`, or none if it is phrased as an imperative.
- It must not join two clauses with `? ` followed by more text.
- The duplicate check: an ask counts as a duplicate when it is **open** (Waiting on Rob or Answered) on the **same project**, and its normalised title matches the new one, or the token-set Jaccard similarity between them is at least 0.8.

**Route path ID**: `{id}` in `/asks/{id}` is the number from `ROB-ASK-n`, so it can be spoken. The server resolves it to a page ID with a query filtered on that unique ID.

## Persona

| Field | Notes |
|---|---|
| text | The full Markdown of `soul_path` (a UTF-8 file). |
| source | `soul` if read from the file, `fallback` if the file is missing, empty or unreadable. |
| path | The resolved `soul_path`, so the user can see which file is in use. |

The seed lives at `configs/openjarvis/SOUL.md` and is copied to `soul_path` only when the target is missing or is the stock stub.

## Wake event (sidecar → HUD)

| Field | Type | Notes |
|---|---|---|
| type | `"wake"` | |
| score | float 0..1 | openWakeWord score of the frame that fired. |
| threshold | float | The threshold in force, which is higher while Jarvis is speaking. |
| t_detect | float (epoch ms) | When the end of the triggering frame was processed. |
| suppressed | bool | Always false on a sent event. Suppressed detections are logged only. |

## Latency record (`latency.jsonl`, one per line)

| Field | Notes |
|---|---|
| ts | ISO time |
| kind | `read`, `write`, `chat` or `wake` |
| steps | An object of step name to milliseconds. The step names are `transcript_to_first_byte`, `tool_call_complete`, `http_ms`, `transcript_to_first_audio` and `wake_to_listening`. |
| budget_ms | 1500 for read, 1000 for write, 300 for wake, null for chat |
| over | true when the measured key step is over budget |
| model | The model used for the turn. |

## Settings

| Name | Source | Default | Used by |
|---|---|---|---|
| `NOTION_TOKEN` | env, then the user registry | none, so the routes answer "not connected" | backend |
| `JARVIS_TOOL_MODEL` | env, then the user registry | `claude-haiku-4-5` | backend (served to the HUD) |
| `JARVIS_SOUL_PATH` | set by `act_jobs.runner_env()` from config | `soul_path` | act runner |
| `JARVIS_WAKE_THRESHOLD` | env | 0.5 | wake sidecar |
| `JARVIS_WAKE_COOLDOWN_S` | env | 2.0 | wake sidecar |
| `JARVIS_WAKE_DEVICE` | env | the WASAPI default input | wake sidecar |
