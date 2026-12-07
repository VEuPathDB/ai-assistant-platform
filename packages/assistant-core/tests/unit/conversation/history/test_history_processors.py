"""The processor list the package exports, run as one pipeline."""

from __future__ import annotations

from pydantic_ai.messages import (
    ModelMessage,
    ModelRequest,
    ModelResponse,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)

from assistant_core.conversation.history import HISTORY_PROCESSORS, pair_orphans


def _run(messages: list[ModelMessage]) -> list[ModelMessage]:
    out = list(messages)
    for processor in HISTORY_PROCESSORS:
        out = processor(out)
    return out


def _returns(messages: list[ModelMessage]) -> list[ToolReturnPart]:
    return [
        part
        for msg in messages
        for part in msg.parts
        if isinstance(part, ToolReturnPart)
    ]


def test_the_processors_only_pair() -> None:
    assert (pair_orphans,) == HISTORY_PROCESSORS


def test_the_pipeline_answers_an_orphaned_call_with_a_placeholder() -> None:
    """A call the stream never answered leaves the pipeline paired."""
    messages: list[ModelMessage] = [
        ModelRequest(parts=[UserPromptPart(content="do the thing")]),
        ModelResponse(
            parts=[ToolCallPart(tool_name="echo", args={}, tool_call_id="c1")]
        ),
    ]

    out = _run(messages)

    returns = _returns(out)
    assert [part.tool_call_id for part in returns] == ["c1"]
    assert "not executed" in str(returns[0].content)
