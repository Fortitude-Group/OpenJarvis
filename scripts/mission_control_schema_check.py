"""Check the live Mission Control board against the schema the HUD expects.

Reads both Notion data sources (Projects, Input Queue) and compares each
property's name, type and options with specs/001-jarvis-mission-control/
data-model.md. Read-only: it never writes to Notion. The token comes from
NOTION_TOKEN (process env, then the Windows user registry) and is never printed.

    uv run python scripts/mission_control_schema_check.py

Exit 0 when the board matches, 1 when anything differs or can't be read.
"""

from __future__ import annotations

import os
import sys
from typing import Dict, List, Optional, Tuple

import httpx

NOTION_VERSION = "2026-12-01"
API = "https://api.notion.com/v1"

# name -> (type, options or None)
Expected = Dict[str, Tuple[str, Optional[List[str]]]]

PROJECTS: Expected = {
    "Project": ("title", None),
    "Key": ("rich_text", None),
    "Stage": (
        "select",
        [
            "Idea",
            "Spec",
            "Building",
            "Pre-launch",
            "Live",
            "Marketing",
            "Parked",
            "Killed",
        ],
    ),
    "Type": ("select", ["Product", "Showcase", "Content", "Internal"]),
    "Priority": ("select", ["P1", "P2", "P3"]),
    "Next action": ("rich_text", None),
    "Last update": ("rich_text", None),
    "Repo": ("rich_text", None),
    "Site": ("url", None),
    "Inputs": ("relation", None),
    "Waiting on me": ("rollup", None),
    "Edited": ("last_edited_time", None),
}

ASKS: Expected = {
    "Ask": ("title", None),
    "Project": ("relation", None),
    "Status": ("status", ["Waiting on Rob", "Answered", "Done", "Dropped"]),
    "Type": (
        "select",
        [
            "Decision",
            "Approval",
            "Review",
            "Info needed",
            "Access needed",
            "Manual step",
        ],
    ),
    "Urgency": ("select", ["Blocking", "Soon", "Whenever"]),
    "Context": ("rich_text", None),
    "Options": ("rich_text", None),
    "Answer": ("rich_text", None),
    "Raised by": ("select", ["Jarvis", "Claude Code", "Claude", "Rob"]),
    "Due": ("date", None),
    "Ask ID": ("unique_id", None),
    "Open": ("formula", None),
    "Raised": ("created_time", None),
    "Edited": ("last_edited_time", None),
}

SOURCES = {
    "Projects": ("4294d362-b817-8135-a8ec-000b8f3dc66d", PROJECTS),
    "Input Queue": ("4294d362-b817-81b3-a3d7-000b76c8aec7", ASKS),
}


def token() -> str:
    value = os.environ.get("NOTION_TOKEN", "")
    if value:
        return value
    try:
        from openjarvis.server.act_jobs import user_env_value
    except Exception:
        return ""
    return user_env_value("NOTION_TOKEN")


def options_of(prop: dict) -> Optional[List[str]]:
    kind = prop.get("type", "")
    body = prop.get(kind) or {}
    if "options" in body:
        return [o.get("name", "") for o in body["options"]]
    return None


def compare(name: str, live: dict, expected: Expected) -> List[str]:
    problems: List[str] = []
    props = live.get("properties", {})
    for prop_name, (kind, options) in expected.items():
        prop = props.get(prop_name)
        if prop is None:
            problems.append(f"{name}: missing property {prop_name!r}")
            continue
        if prop.get("type") != kind:
            problems.append(
                f"{name}: {prop_name!r} is {prop.get('type')!r}, expected {kind!r}"
            )
            continue
        if options is not None:
            have = options_of(prop) or []
            missing = [o for o in options if o not in have]
            if missing:
                problems.append(f"{name}: {prop_name!r} lacks options {missing}")
    extra = sorted(set(props) - set(expected))
    if extra:
        print(f"  note: {name} also has {extra} (not used by the HUD)")
    return problems


def main() -> int:
    tok = token()
    if not tok:
        print("NOTION_TOKEN isn't set, so the board can't be checked.")
        return 1
    headers = {"Authorization": f"Bearer {tok}", "Notion-Version": NOTION_VERSION}
    problems: List[str] = []
    for name, (source_id, expected) in SOURCES.items():
        try:
            r = httpx.get(
                f"{API}/data_sources/{source_id}", headers=headers, timeout=15
            )
        except httpx.HTTPError as e:
            problems.append(f"{name}: request failed ({type(e).__name__})")
            continue
        if r.status_code != 200:
            body = r.json() if r.content else {}
            code, msg = body.get("code", ""), body.get("message", "")
            problems.append(f"{name}: HTTP {r.status_code} {code}: {msg}")
            continue
        live = r.json()
        print(f"{name}: {len(live.get('properties', {}))} properties")
        for prop_name, prop in sorted(live.get("properties", {}).items()):
            opts = options_of(prop)
            print(f"  {prop_name}: {prop.get('type')}" + (f" {opts}" if opts else ""))
        problems += compare(name, live, expected)
    if problems:
        print("\nDifferences from data-model.md:")
        for p in problems:
            print(f"  - {p}")
        return 1
    print("\nThe board matches data-model.md.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
