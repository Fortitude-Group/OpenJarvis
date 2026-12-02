"""Notion transport for Mission Control: the sender, retries and the writers.

``NotionBoard`` holds everything that talks to Notion (Notion-Version
2026-12-01, rows addressed through data source IDs, research R1 and R2):

- ``_query`` is the one query and always passes ``filter_properties`` (as
  property IDs read once from each data source's schema).
- ``_patch_page`` and ``_create_page`` are the only writers. Each takes an
  allow-list, strips ``in_trash``/``is_archived``/``archived`` and raises
  before any request if a property is off the list or read-only (rules 1, 7).
  Nothing here can send DELETE.
- 429 retries once (Retry-After, capped at 2 s); 401/404 become spoken
  errors; a 503/529 on a write reads the row back before reporting.

The token comes from ``NOTION_TOKEN`` (env, then the user registry) and is
only ever sent as a header: never logged, returned or put in an exception.
"""

from __future__ import annotations

import logging
import os
import time
from typing import Any, Callable, Dict, Iterable, List, Optional
from urllib.parse import quote, unquote

import httpx

from openjarvis.server.act_jobs import user_env_value
from openjarvis.server.mission_control_rules import MissionControlError, plain

log = logging.getLogger("openjarvis.server.mission_control")

API = "https://api.notion.com/v1"
NOTION_VERSION = "2026-12-01"
PROJECTS = "4294d362-b817-8135-a8ec-000b8f3dc66d"
ASKS = "4294d362-b817-81b3-a3d7-000b76c8aec7"
MAX_PAGES = 10
READ_ONLY = frozenset({"Ask ID", "No.", "Open", "Waiting on me", "Edited", "Raised"})
TRASH_KEYS = ("in_trash", "is_archived", "archived")


class NotionHTTPError(Exception):
    """A non-2xx answer from Notion, raised by the sender."""

    def __init__(
        self, status: int, code: str = "", retry_after: Optional[float] = None
    ):
        super().__init__(f"Notion HTTP {status} {code}".strip())
        self.status = status
        self.code = code
        self.retry_after = retry_after


class NotionUnavailable(Exception):
    """Notion couldn't be reached or failed in a way Rob can't fix (502)."""

    def __init__(self, reason: str, status: Optional[int] = None) -> None:
        super().__init__(reason)
        self.status = status


def token() -> str:
    return os.environ.get("NOTION_TOKEN") or user_env_value("NOTION_TOKEN")


NOT_CONNECTED = ("not_connected", "Mission Control isn't connected yet, sir.")

Sender = Callable[[str, str, Optional[dict]], dict]


class NotionBoard:
    def __init__(
        self,
        send: Optional[Sender] = None,
        sleep: Callable[[float], Any] = time.sleep,
    ) -> None:
        self._send = send or self._http
        self._sleep = sleep
        self._schema: Dict[str, Dict[str, str]] = {}

    @staticmethod
    def _http(method: str, path: str, body: Optional[dict]) -> dict:
        tok = token()
        if not tok:
            raise MissionControlError(*NOT_CONNECTED)
        headers = {
            "Authorization": f"Bearer {tok}",
            "Notion-Version": NOTION_VERSION,
            "Content-Type": "application/json",
        }
        try:
            r = httpx.request(
                method, API + path, json=body, timeout=10, headers=headers
            )
        except httpx.HTTPError as e:
            raise NotionUnavailable(type(e).__name__) from None
        if r.status_code >= 400:
            try:
                code = r.json().get("code", "")
            except ValueError:
                code = ""
            retry = r.headers.get("Retry-After")
            raise NotionHTTPError(r.status_code, code, float(retry) if retry else None)
        return r.json() if r.content else {}

    def _call(self, method: str, path: str, body: Optional[dict] = None) -> dict:
        if not token():
            raise MissionControlError(*NOT_CONNECTED)
        for attempt in (0, 1):
            t0 = time.perf_counter()
            try:
                return self._send(method, path, body)
            except NotionHTTPError as e:
                if e.status == 429 and attempt == 0:
                    self._sleep(min(e.retry_after or 1, 2))
                    continue
                raise _mapped(e) from None
            finally:
                ms = (time.perf_counter() - t0) * 1000
                log.info("notion %s %s %.0f ms", method, path.split("?")[0], ms)
        raise AssertionError("unreachable")

    def _prop_ids(self, source: str, names: Iterable[str]) -> List[str]:
        if source not in self._schema:
            schema = self._call("GET", f"/data_sources/{source}")
            self._schema[source] = {
                n: p.get("id", "") for n, p in schema.get("properties", {}).items()
            }
        ids = []
        for n in names:
            if n not in self._schema[source]:
                raise NotionUnavailable(f"the board has no property called {n}")
            ids.append(self._schema[source][n])
        return ids

    def _props_query(self, source: str, names: Iterable[str]) -> str:
        return "&".join(
            "filter_properties[]=" + quote(unquote(i), safe="")
            for i in self._prop_ids(source, names)
        )

    def _query(
        self, source: str, names: List[str], filter: Optional[dict] = None
    ) -> List[dict]:
        """The one query: always passes filter_properties (research R1)."""
        path = f"/data_sources/{source}/query?{self._props_query(source, names)}"
        results: List[dict] = []
        cursor = None
        for _ in range(MAX_PAGES):
            body: Dict[str, Any] = {"page_size": 100}
            if filter:
                body["filter"] = filter
            if cursor:
                body["start_cursor"] = cursor
            r = self._call("POST", path, body)
            results.extend(r.get("results", []))
            cursor = r.get("next_cursor")
            if not r.get("has_more") or not cursor:
                break
        return results

    @staticmethod
    def _checked(props: Dict[str, Any], allowed: Iterable[str]) -> Dict[str, Any]:
        clean = {k: v for k, v in props.items() if k not in TRASH_KEYS}
        allowed = set(allowed)
        bad = sorted(k for k in clean if k not in allowed or k in READ_ONLY)
        if bad:
            raise ValueError(f"refusing to write {', '.join(bad)}")
        return clean

    def _patch_page(
        self,
        page_id: str,
        props: Dict[str, Any],
        allowed: Iterable[str],
        *,
        source: str,
    ) -> dict:
        """The only PATCH. A 503/529 reads the row back before reporting (R2)."""
        clean = self._checked(props, allowed)
        try:
            return self._call("PATCH", f"/pages/{page_id}", {"properties": clean})
        except NotionUnavailable as e:
            if e.status not in (503, 529):
                raise
            qs = self._props_query(source, clean)
            page = self._call("GET", f"/pages/{page_id}?{qs}")
            got = page.get("properties", {})
            if all(plain(got.get(k)) == plain(v) for k, v in clean.items()):
                return page
            raise NotionUnavailable(
                "Notion was down and the change didn't land"
            ) from None

    def _create_page(
        self,
        source: str,
        props: Dict[str, Any],
        allowed: Iterable[str],
        landed: Optional[Callable[[], Optional[dict]]] = None,
    ) -> dict:
        """The only create. ``landed`` finds the row if a 503/529 hides success."""
        clean = self._checked(props, allowed)
        body = {
            "parent": {"type": "data_source_id", "data_source_id": source},
            "properties": clean,
        }
        try:
            return self._call("POST", "/pages", body)
        except NotionUnavailable as e:
            if e.status not in (503, 529) or landed is None:
                raise
            page = landed()
            if page:
                return page
            raise NotionUnavailable(
                "Notion was down and the ask wasn't saved"
            ) from None


def _mapped(e: NotionHTTPError) -> Exception:
    if e.status == 401:
        return MissionControlError(
            "token_refused", "The Notion token has been refused."
        )
    if e.status == 404:
        return MissionControlError(
            "not_shared", "Mission Control isn't shared with the Jarvis integration."
        )
    if e.status == 429:
        return MissionControlError(
            "busy", "Notion is busy, sir. Try again in a moment."
        )
    if e.status in (503, 529):
        return NotionUnavailable("Notion is unavailable", e.status)
    return NotionUnavailable(f"Notion answered {e.status} {e.code}".strip(), e.status)
