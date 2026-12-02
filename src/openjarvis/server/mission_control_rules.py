"""Pure rules for Mission Control: no network, no state.

Parsing Notion property values, project name resolution (rule 5), the
"only words Rob spoke" check (rule 2), the one-question check (rule 4), the
duplicate check and the option parser. Split out of ``mission_control`` to
keep each file small; see specs/001-jarvis-mission-control/data-model.md.
"""

from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List, Optional

NUMBER_WORDS = {
    w: str(i)
    for i, w in enumerate(
        "zero one two three four five six seven eight nine ten eleven twelve "
        "thirteen fourteen fifteen sixteen seventeen eighteen nineteen twenty".split()
    )
}
COUNT_WORDS = {v: k for k, v in NUMBER_WORDS.items()}
COUNT_WORDS["0"] = "no"
NAME_STOPWORDS = {"the", "project"}


class MissionControlError(Exception):
    """Something Rob can act on. ``spoken`` is one sentence fit to say aloud."""

    def __init__(self, code: str, spoken: str, data: Optional[dict] = None) -> None:
        super().__init__(spoken)
        self.code = code
        self.spoken = spoken
        self.data = data or {}

    def __repr__(self) -> str:
        return f"MissionControlError({self.code!r}, {self.spoken!r})"


def count_word(n: int, capital: bool = False) -> str:
    w = COUNT_WORDS.get(str(n), str(n))
    return w.capitalize() if capital else w


def plural(n: int, noun: str) -> str:
    return noun if n == 1 else noun + "s"


def or_list(items: List[str]) -> str:
    if len(items) <= 1:
        return "".join(items)
    return ", ".join(items[:-1]) + " or " + items[-1]


# ---------------------------------------------------------------- words


def words(text: str) -> List[str]:
    t = str(text or "").lower().replace("'", "").replace("’", "")
    return re.findall(r"[a-z0-9]+", t)


def answer_tokens(text: str) -> List[str]:
    return [NUMBER_WORDS.get(w, w) for w in words(text)]


def answer_in_utterance(answer: str, utterance: str) -> bool:
    """Rule 2: every word of the answer must be one Rob said this turn."""
    a = answer_tokens(answer)
    return bool(a) and set(a) <= set(answer_tokens(utterance))


def one_question(text: str) -> bool:
    """Rule 4: 1-300 characters, at most one '?', and only at the very end."""
    t = str(text or "").strip()
    if not 1 <= len(t) <= 300:
        return False
    n = t.count("?")
    return n == 0 or (n == 1 and t.endswith("?"))


def _norm_title(text: str) -> str:
    return " ".join(words(text))


def is_duplicate(new: str, open_asks: Iterable[dict]) -> Optional[dict]:
    """The first open ask whose title matches, or is a token Jaccard >= 0.8."""
    n = _norm_title(new)
    ns = set(words(new))
    for a in open_asks:
        old = a.get("ask", "")
        if _norm_title(old) == n:
            return a
        os_ = set(words(old))
        if ns and os_ and len(ns & os_) / len(ns | os_) >= 0.8:
            return a
    return None


def parse_options(text: str) -> List[str]:
    """'1. Ship now 2. Wait' -> ['Ship now', 'Wait']. Unnumbered text stays whole."""
    t = str(text or "").strip()
    if not t:
        return []
    parts = re.split(r"(?:^|\s)\d+[.)]\s+", t)
    if len(parts) > 1:
        return [p.strip() for p in parts if p.strip()]
    lines = [ln.strip(" -*•\t") for ln in t.splitlines()]
    return [ln for ln in lines if ln]


# ---------------------------------------------------------------- names


def squash(text: str) -> str:
    """Lower case, drop 'the'/'project', punctuation, hyphens and spaces."""
    return "".join(w for w in words(text) if w not in NAME_STOPWORDS)


def _distance(a: str, b: str) -> int:
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


# "4", "project 4", "project four", "number 4", "PROJ-4": a project's board number.
_PROJECT_NO = re.compile(
    r"^(?:the\s+)?(?:project|proj)?[\s-]*(?:number|no\.?)?[\s-]*"
    r"([a-z]+(?:[\s-][a-z]+)?|\d+)$"
)
_TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50}


def project_number(spoken: str) -> Optional[int]:
    """The board number Rob said ("22", "twenty two"), or None for a name."""
    m = _PROJECT_NO.match(str(spoken or "").strip().lower())
    if not m:
        return None
    said = m.group(1)
    if said.isdigit():
        return int(said)
    parts = re.split(r"[\s-]", said)
    if len(parts) == 1 and parts[0] in NUMBER_WORDS:
        return int(NUMBER_WORDS[parts[0]])
    if len(parts) == 2 and parts[0] in _TENS:
        unit = NUMBER_WORDS.get(parts[1], "")
        if unit.isdigit() and 0 < int(unit) < 10:
            return _TENS[parts[0]] + int(unit)
    return None


def resolve_project(projects: List[dict], spoken: str) -> dict:
    """Rule 5: exactly one project, or Ambiguous / NotFound. Never a guess."""
    no = project_number(spoken)
    if no is not None:
        hits = [p for p in projects if p.get("no") == no]
        if len(hits) == 1:
            return hits[0]
        raise MissionControlError(
            "not_found", f"There's no project {no} on the board, sir.", {"closest": []}
        )
    q = squash(spoken)
    qwords = [w for w in words(spoken) if w not in NAME_STOPWORDS]
    rows = [(p, squash(p.get("key", "")), squash(p.get("title", ""))) for p in projects]
    tests = (
        lambda k, t: k == q,
        lambda k, t: t == q,
        lambda k, t: k.startswith(q) or t.startswith(q),
        lambda k, t: all(w in k for w in qwords) or all(w in t for w in qwords),
    )
    if q:
        for test in tests:
            hits = [p for p, k, t in rows if (k or t) and test(k, t)]
            if len(hits) == 1:
                return hits[0]
            if hits:
                titles = [h["title"] for h in hits]
                raise MissionControlError(
                    "ambiguous",
                    f"Did you mean {or_list(titles)}?",
                    {
                        "candidates": [
                            {"key": h["key"], "title": h["title"]} for h in hits
                        ]
                    },
                )
    ranked = sorted(rows, key=lambda r: min(_distance(q, r[1]), _distance(q, r[2])))
    closest = [p["title"] for p, _, _ in ranked[:3]]
    name = str(spoken or "").strip() or "that"
    tail = f" Closest is {closest[0]}." if closest else ""
    raise MissionControlError(
        "not_found",
        f"I can't find a project called {name}.{tail}",
        {"closest": closest},
    )


# ---------------------------------------------------------------- Notion values

_VALUE_KEYS = (
    "title",
    "rich_text",
    "select",
    "status",
    "relation",
    "unique_id",
    "date",
    "url",
    "number",
    "checkbox",
    "created_time",
    "last_edited_time",
)


def plain(prop: Optional[dict]) -> Any:
    """A Notion property value (response or request shape) as a plain value."""
    if not prop:
        return None
    kind = prop.get("type") or next((k for k in _VALUE_KEYS if k in prop), None)
    v = prop.get(kind)
    if kind in ("title", "rich_text"):
        return "".join(
            x.get("plain_text") or (x.get("text") or {}).get("content", "")
            for x in v or []
        )
    if kind in ("select", "status"):
        return (v or {}).get("name", "")
    if kind == "relation":
        return [r.get("id") for r in v or []]
    if kind == "unique_id":
        return (v or {}).get("number")
    if kind == "date":
        return (v or {}).get("start")
    return v


def project_row(page: dict) -> Dict[str, Any]:
    p = page.get("properties", {})
    return {
        "page_id": page.get("id", ""),
        "no": plain(p.get("No.")),
        "title": plain(p.get("Project")) or "",
        "key": plain(p.get("Key")) or "",
        "stage": plain(p.get("Stage")) or "",
        "type": plain(p.get("Type")) or "",
        "priority": plain(p.get("Priority")) or "",
        "next_action": plain(p.get("Next action")) or "",
        "last_update": plain(p.get("Last update")) or "",
    }


def ask_row(page: dict) -> Dict[str, Any]:
    p = page.get("properties", {})
    return {
        "page_id": page.get("id", ""),
        "id": plain(p.get("Ask ID")),
        "ask": plain(p.get("Ask")) or "",
        "project_ids": plain(p.get("Project")) or [],
        "status": plain(p.get("Status")) or "",
        "type": plain(p.get("Type")) or "",
        "urgency": plain(p.get("Urgency")) or "",
        "context": plain(p.get("Context")) or "",
        "options": plain(p.get("Options")) or "",
        "answer": plain(p.get("Answer")) or "",
        "due": plain(p.get("Due")),
        "created": page.get("created_time", ""),
    }


# Request-shape builders for writes.
def title_value(text: str) -> dict:
    return {"title": [{"text": {"content": text}}]}


def text_value(text: str) -> dict:
    return {"rich_text": [{"text": {"content": text}}] if text else []}


def select_value(name: str) -> dict:
    return {"select": {"name": name}}


def status_value(name: str) -> dict:
    return {"status": {"name": name}}
