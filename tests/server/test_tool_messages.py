"""Regression: /v1/chat/completions kept a tool result but dropped the
assistant's tool_calls, so Anthropic received a tool_result with no matching
tool_use and refused the request. The HUD's Mission Control reads send both."""

from __future__ import annotations

import pytest

pytest.importorskip("fastapi")

from openjarvis.core.types import Role  # noqa: E402
from openjarvis.server.models import ChatMessage  # noqa: E402
from openjarvis.server.routes import _to_messages  # noqa: E402


def test_assistant_tool_calls_survive_conversion():
    msgs = _to_messages(
        [
            ChatMessage(role="user", content="what's waiting on me?"),
            ChatMessage(
                role="assistant",
                content="",
                tool_calls=[
                    {
                        "id": "call_0",
                        "type": "function",
                        "function": {"name": "mc_briefing", "arguments": "{}"},
                    }
                ],
            ),
            ChatMessage(role="tool", content='{"waiting": []}', tool_call_id="call_0"),
        ]
    )
    assert [m.role for m in msgs] == [Role.USER, Role.ASSISTANT, Role.TOOL]
    tc = msgs[1].tool_calls
    assert tc is not None and len(tc) == 1
    assert (tc[0].id, tc[0].name, tc[0].arguments) == ("call_0", "mc_briefing", "{}")
    assert msgs[2].tool_call_id == "call_0"


def test_object_arguments_are_serialised_and_plain_messages_unchanged():
    msgs = _to_messages(
        [
            ChatMessage(
                role="assistant",
                tool_calls=[
                    {
                        "id": "c1",
                        "function": {
                            "name": "mc_project",
                            "arguments": {"project": "quizly"},
                        },
                    }
                ],
            ),
            ChatMessage(role="user", content="hi"),
        ]
    )
    assert msgs[0].tool_calls[0].arguments == '{"project": "quizly"}'
    assert msgs[1].tool_calls is None


def test_malformed_tool_calls_are_skipped_not_fatal():
    msgs = _to_messages(
        [ChatMessage(role="assistant", content="ok", tool_calls=[{"type": "function"}])]
    )
    assert msgs[0].tool_calls is None
    assert msgs[0].content == "ok"
