"""Mission Control: Rob's Notion board (Projects + Input Queue) for the HUD.

Used by ``mission_control_routes``; the Notion transport and the two writers
are in ``mission_control_notion``, the pure rules in ``mission_control_rules``.
Board rules enforced across the three:

- Rule 1 and 7: ``_patch_page`` and ``_create_page`` are the only writers.
  Each takes an allow-list, strips ``in_trash``/``is_archived``/``archived``
  and raises before any request if a property is off the list or read-only.
  Nothing ever sends DELETE.
- Rule 2: only ``answer_ask`` may write ``Answer``, confirmed, in Rob's words.
- Rule 3: stage Killed needs ``confirmed``. Rule 4: one question per ask.
- Rule 5: names resolve to exactly one project or nothing is written.
- Rule 6: agent-written text comes back under ``board_text``, never acted on.

The token comes from ``NOTION_TOKEN`` (env, then the user registry) and is
only ever sent as a header: never logged, returned or put in an exception.
"""

from __future__ import annotations

import time
from datetime import date
from typing import Any, Callable, Dict, Iterable, List, Optional

from openjarvis.server.mission_control_notion import (
    API,
    ASKS,
    NOTION_VERSION,
    PROJECTS,
    READ_ONLY,
    NotionBoard,
    NotionHTTPError,
    NotionUnavailable,
    Sender,
    token,
)
from openjarvis.server.mission_control_rules import (
    MissionControlError,
    answer_in_utterance,
    ask_row,
    count_word,
    is_duplicate,
    one_question,
    parse_options,
    plain,
    plural,
    project_row,
    resolve_project,
    select_value,
    status_value,
    text_value,
    title_value,
)

CACHE_S = 60
STAGES = (
    "Idea",
    "Spec",
    "Building",
    "Pre-launch",
    "Live",
    "Marketing",
    "Parked",
    "Killed",
)
STATUSES = ("Waiting on Rob", "Answered", "Done", "Dropped")
OPEN = ("Waiting on Rob", "Answered")
URGENCY_RANK = {"Blocking": 0, "Soon": 1, "Whenever": 2}
PRIORITY_RANK = {"P1": 0, "P2": 1, "P3": 2}

PROJECT_PROPS = [
    "No.",
    "Project",
    "Key",
    "Stage",
    "Type",
    "Priority",
    "Next action",
    "Last update",
]
ASK_PROPS = [
    "Ask",
    "Ask ID",
    "Project",
    "Status",
    "Type",
    "Urgency",
    "Context",
    "Options",
    "Answer",
    "Due",
]

# Per-route allow-lists (rules 1, 2, 7). Answer is on exactly one of them.
STAGE_ALLOWED = frozenset({"Stage"})
REPORT_ALLOWED = frozenset({"Last update", "Next action"})
ANSWER_ALLOWED = frozenset({"Answer", "Status"})
CLOSE_ALLOWED = frozenset({"Status"})
CREATE_ALLOWED = frozenset(
    {
        "Ask",
        "Project",
        "Status",
        "Type",
        "Urgency",
        "Context",
        "Options",
        "Raised by",
        "Due",
    }
)
__all__ = [
    "MissionControlClient",
    "MissionControlError",
    "NotionHTTPError",
    "NotionUnavailable",
    "token",
    "API",
    "NOTION_VERSION",
    "PROJECTS",
    "ASKS",
    "READ_ONLY",
]


class MissionControlClient(NotionBoard):
    """The operations behind each route, over ``NotionBoard``'s transport."""

    def __init__(
        self,
        send: Optional[Sender] = None,
        today: Callable[[], date] = date.today,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Any] = time.sleep,
    ) -> None:
        super().__init__(send, sleep)
        self._today = today
        self._clock = clock
        self._projects: List[dict] = []
        self._projects_at: Optional[float] = None

    # ------------------------------------------------------------ lookups

    def projects(self) -> List[dict]:
        """All projects, cached for 60 seconds (the key cache)."""
        now = self._clock()
        if self._projects_at is None or now - self._projects_at >= CACHE_S:
            rows = self._query(PROJECTS, PROJECT_PROPS)
            self._projects = [project_row(p) for p in rows]
            self._projects_at = now
        return self._projects

    def project_names(self) -> List[str]:
        out: List[str] = []
        for p in self.projects():
            out.extend(n for n in (p["key"], p["title"]) if n)
        return out

    def _resolve(self, spoken: str) -> dict:
        return resolve_project(self.projects(), spoken)

    def _asks(
        self, statuses: Iterable[str], project_id: Optional[str] = None
    ) -> List[dict]:
        by_status = [{"property": "Status", "status": {"equals": s}} for s in statuses]
        f: Dict[str, Any] = by_status[0] if len(by_status) == 1 else {"or": by_status}
        if project_id:
            f = {
                "and": [
                    f,
                    {"property": "Project", "relation": {"contains": project_id}},
                ]
            }
        asks = [ask_row(p) for p in self._query(ASKS, ASK_PROPS, f)]
        asks.sort(
            key=lambda a: (
                a["status"] != "Waiting on Rob",
                URGENCY_RANK.get(a["urgency"], 3),
                a["created"],
            )
        )
        return asks

    def _ask(self, ask_id: int) -> dict:
        f = {"property": "Ask ID", "unique_id": {"equals": int(ask_id)}}
        rows = self._query(ASKS, ASK_PROPS, f)
        if not rows:
            raise MissionControlError(
                "not_found", f"I can't find ask {ask_id}, sir.", {"closest": []}
            )
        return ask_row(rows[0])

    def _item(self, a: dict) -> dict:
        titles = {p["page_id"]: p["title"] for p in self._projects}
        board = {
            "ask": a["ask"],
            "context": a["context"],
            "options": parse_options(a["options"]),
            "answer": a["answer"],
        }
        return {
            "id": a["id"],
            "project": next((titles[i] for i in a["project_ids"] if i in titles), ""),
            "status": a["status"],
            "type": a["type"],
            "urgency": a["urgency"],
            "board_text": {k: v for k, v in board.items() if v},
        }

    # ------------------------------------------------------------ reads

    def briefing(self) -> dict:
        projects = self.projects()
        asks = self._asks(OPEN)
        waiting = [a for a in asks if a["status"] == "Waiting on Rob"]
        by_urgency: Dict[str, int] = {}
        for a in waiting:
            by_urgency[a["urgency"] or "Unset"] = (
                by_urgency.get(a["urgency"] or "Unset", 0) + 1
            )
        by_stage: Dict[str, int] = {}
        for p in projects:
            by_stage[p["stage"] or "Unset"] = by_stage.get(p["stage"] or "Unset", 0) + 1
        n, b = len(waiting), by_urgency.get("Blocking", 0)
        if n == 0:
            message = "Nothing is waiting on you, sir."
        elif b == 0:
            message = f"{count_word(n, True)} waiting, none of them blocking."
        elif n == 1:
            message = "One waiting, and it's blocking."
        elif b == n:
            message = f"{count_word(n, True)} waiting, all of them blocking."
        else:
            message = (
                f"{count_word(n, True)} waiting, {count_word(b)} of them blocking."
            )
        return {
            "data": {
                "open_by_urgency": by_urgency,
                "waiting": [self._item(a) for a in waiting[:3]],
                "waiting_more": max(0, n - 3),
                "answered_not_picked_up": sum(
                    1 for a in asks if a["status"] == "Answered"
                ),
                "projects_by_stage": by_stage,
            },
            "message": message,
        }

    def list_asks(
        self,
        status: str = "Waiting on Rob",
        project: Optional[str] = None,
        limit: int = 3,
    ) -> dict:
        self.projects()
        proj = self._resolve(project) if project else None
        statuses = OPEN if status == "open" else (status,)
        asks = self._asks(statuses, proj["page_id"] if proj else None)
        n = len(asks)
        phrase = {"Waiting on Rob": "waiting on you", "open": "open"}.get(
            status, f"marked {status}"
        )
        where = f" for {proj['title']}" if proj else ""
        lead = count_word(n, True) if n else "No"
        return {
            "data": {
                "asks": [self._item(a) for a in asks[:limit]],
                "more": max(0, n - limit),
            },
            "message": f"{lead} {plural(n, 'ask')} {phrase}{where}, sir.",
        }

    def _open_counts(self) -> Dict[str, int]:
        counts: Dict[str, int] = {}
        for a in self._asks(OPEN):
            for pid in a["project_ids"]:
                counts[pid] = counts.get(pid, 0) + 1
        return counts

    @staticmethod
    def _public(p: dict, open_asks: int) -> dict:
        out = {k: v for k, v in p.items() if k != "page_id"}
        out["open_asks"] = open_asks
        return out

    def list_projects(
        self, stage: Optional[str] = None, type: Optional[str] = None, limit: int = 3
    ) -> dict:
        rows = [
            p
            for p in self.projects()
            if (not stage or p["stage"] == stage) and (not type or p["type"] == type)
        ]
        rows.sort(
            key=lambda p: (PRIORITY_RANK.get(p["priority"], 3), p["title"].lower())
        )
        counts = self._open_counts()
        n = len(rows)
        where = (f" at {stage}" if stage else "") + (f" of type {type}" if type else "")
        lead = count_word(n, True) if n else "No"
        return {
            "data": {
                "projects": [
                    self._public(p, counts.get(p["page_id"], 0)) for p in rows[:limit]
                ],
                "more": max(0, n - limit),
            },
            "message": f"{lead} {plural(n, 'project')}{where}, sir.",
        }

    def project(self, key: str) -> dict:
        p = self._resolve(key)
        asks = self._asks(OPEN, p["page_id"])
        n = len(asks)
        tail = f"{count_word(n)} open {plural(n, 'ask')}"
        prio = f", priority {p['priority']}" if p["priority"] else ""
        where = f"{p['title']} is at {p['stage'] or 'no stage'}{prio}"
        return {
            "data": {
                "project": self._public(p, n),
                "asks": [self._item(a) for a in asks[:3]],
                "more_asks": max(0, n - 3),
            },
            "message": f"{where}, with {tail}, sir.",
        }

    # ------------------------------------------------------------ writes

    def raise_ask(
        self,
        project: str,
        ask: str,
        type: str,
        urgency: str,
        context: str = "",
        options: str = "",
        due: Optional[date] = None,
    ) -> dict:
        ask = (ask or "").strip()
        if not one_question(ask):
            raise MissionControlError("one_question", "One question per ask, sir.")
        p = self._resolve(project)
        existing = is_duplicate(ask, self._asks(OPEN, p["page_id"]))
        if existing:
            raise MissionControlError(
                "duplicate",
                f"There's already an open ask for that: ask {existing['id']}.",
                {"existing": self._item(existing)},
            )
        props = {
            "Ask": title_value(ask),
            "Project": {"relation": [{"id": p["page_id"]}]},
            "Status": status_value("Waiting on Rob"),
            "Type": select_value(type),
            "Urgency": select_value(urgency),
            "Context": text_value(context or ""),
            "Options": text_value(options or ""),
            "Raised by": select_value("Jarvis"),
        }
        if due:
            props["Due"] = {"date": {"start": due.isoformat()}}

        def landed() -> Optional[dict]:
            found = is_duplicate(ask, self._asks(OPEN, p["page_id"]))
            return (
                {"properties": {"Ask ID": {"unique_id": {"number": found["id"]}}}}
                if found
                else None
            )

        page = self._create_page(ASKS, props, CREATE_ALLOWED, landed)
        n = plain(page.get("properties", {}).get("Ask ID"))
        return {"data": {"id": n}, "message": f"Raised ask {n} on {p['title']}, sir."}

    def answer_ask(
        self, ask_id: int, answer: str, utterance: str, confirmed: bool
    ) -> dict:
        if not confirmed:
            raise MissionControlError(
                "needs_confirmation", "That needs a yes from you first, sir."
            )
        if not answer_in_utterance(answer, utterance):
            raise MissionControlError(
                "not_your_words", "I can only record words you said, sir."
            )
        a = self._ask(ask_id)
        if a["status"] != "Waiting on Rob":
            raise MissionControlError(
                "bad_state",
                f"That one is already {a['status']}, sir.",
                {"status": a["status"]},
            )
        props = {
            "Answer": text_value(answer.strip()),
            "Status": status_value("Answered"),
        }
        self._patch_page(a["page_id"], props, ANSWER_ALLOWED, source=ASKS)
        return {
            "data": {"id": a["id"], "status": "Answered"},
            "message": f"Recorded '{answer.strip()}' against ask {a['id']}, sir.",
        }

    def close_ask(self, ask_id: int, status: str) -> dict:
        a = self._ask(ask_id)
        if a["status"] in ("Done", "Dropped"):
            return {
                "data": {"id": a["id"], "status": a["status"]},
                "message": f"Ask {a['id']} is already {a['status']}, sir.",
            }
        self._patch_page(
            a["page_id"], {"Status": status_value(status)}, CLOSE_ALLOWED, source=ASKS
        )
        return {
            "data": {"id": a["id"], "status": status},
            "message": f"Ask {a['id']} is marked {status}, sir.",
        }

    def set_stage(self, key: str, stage: str, confirmed: bool = False) -> dict:
        if stage == "Killed" and not confirmed:
            raise MissionControlError(
                "needs_confirmation", "That needs a yes from you first, sir."
            )
        p = self._resolve(key)
        if p["stage"] == stage:
            return {
                "data": {"key": p["key"], "stage": stage},
                "message": f"{p['title']} is already {stage}, sir.",
            }
        self._patch_page(
            p["page_id"], {"Stage": select_value(stage)}, STAGE_ALLOWED, source=PROJECTS
        )
        p["stage"] = stage  # keep the cache true without another query
        return {
            "data": {"key": p["key"], "stage": stage},
            "message": f"{p['title']} is now {stage}, sir.",
        }

    def report(self, key: str, update: str, next_action: Optional[str] = None) -> dict:
        p = self._resolve(key)
        line = f"{self._today().isoformat()}: {update.strip()}"
        props = {"Last update": text_value(line)}
        if next_action:
            props["Next action"] = text_value(next_action.strip())
        self._patch_page(p["page_id"], props, REPORT_ALLOWED, source=PROJECTS)
        p["last_update"] = line
        if next_action:
            p["next_action"] = next_action.strip()
        return {
            "data": {"key": p["key"], "last_update": line},
            "message": f"Noted on {p['title']}, sir.",
        }
