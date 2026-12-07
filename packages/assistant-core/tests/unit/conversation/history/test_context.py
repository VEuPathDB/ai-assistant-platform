from __future__ import annotations

from pydantic_ai import Agent
from pydantic_ai.exceptions import ModelAPIError
from pydantic_ai.messages import (
    CompactionPart,
    ModelMessage,
    ModelRequest,
    ModelResponse,
    TextPart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.models.function import AgentInfo, FunctionModel

from assistant_core.conversation.history import CLEARED_RESULT, context_compaction

_OVERVIEW = "get_search_overview"
_LITERATURE = "literature"
_RESULT_CHARS = 8_000
_PAIRS = 12
_MODEL_NAME = "function"


def _result(n: int) -> str:
    word = f"value{n} "
    return (word * (_RESULT_CHARS // len(word) + 1))[:_RESULT_CHARS]


def _history(names: list[str]) -> list[ModelMessage]:
    messages: list[ModelMessage] = [
        ModelRequest(parts=[UserPromptPart(content="rank the candidates")])
    ]
    for n, name in enumerate(names):
        messages.append(
            ModelResponse(
                parts=[ToolCallPart(tool_name=name, args={}, tool_call_id=f"c{n}")]
            )
        )
        messages.append(
            ModelRequest(
                parts=[
                    ToolReturnPart(
                        tool_name=name, content=_result(n), tool_call_id=f"c{n}"
                    )
                ]
            )
        )
    messages.append(ModelResponse(parts=[TextPart(content="read them")]))
    return messages


def _mixed() -> list[ModelMessage]:
    return _history([_OVERVIEW] + [_LITERATURE] * (_PAIRS - 1))


def _returns(messages: list[ModelMessage]) -> dict[str, ToolReturnPart]:
    return {
        part.tool_call_id: part
        for message in messages
        if isinstance(message, ModelRequest)
        for part in message.parts
        if isinstance(part, ToolReturnPart)
    }


def _is_summary_request(info: AgentInfo) -> bool:
    return info.instructions is not None and "summarization" in info.instructions


class _Recorder:
    def __init__(self, *, summary_fails: bool = False) -> None:
        self.sent: list[list[ModelMessage]] = []
        self.summary_fails = summary_fails

    def __call__(self, messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        if _is_summary_request(info):
            if self.summary_fails:
                message = "the summary failed"
                raise ModelAPIError(_MODEL_NAME, message)
            return ModelResponse(parts=[TextPart(content="SUMMARY")])
        self.sent.append(list(messages))
        return ModelResponse(parts=[TextPart(content="done")])


def _agent(recorder: _Recorder, *, target_tokens: int) -> Agent[None, str]:
    return Agent(
        FunctionModel(recorder),
        capabilities=[
            context_compaction(
                target_tokens=target_tokens, reference_tools=frozenset({_OVERVIEW})
            )
        ],
    )


async def test_a_reference_result_stays_whole_past_the_target() -> None:
    recorder = _Recorder()
    history = _mixed()

    await _agent(recorder, target_tokens=20_000).run(
        "continue", message_history=history
    )

    returns = _returns(recorder.sent[0])
    assert returns["c0"].tool_name == _OVERVIEW
    assert returns["c0"].content == _result(0)
    cleared = [
        part
        for part in returns.values()
        if part.tool_name == _LITERATURE and part.content == CLEARED_RESULT
    ]
    assert len(cleared) >= 1


async def test_nothing_is_cleared_under_the_target() -> None:
    recorder = _Recorder()

    await _agent(recorder, target_tokens=400_000).run(
        "continue", message_history=_mixed()
    )

    returns = _returns(recorder.sent[0])
    assert {key: part.content for key, part in returns.items()} == {
        f"c{n}": _result(n) for n in range(_PAIRS)
    }


async def test_the_summary_tier_runs_when_clearing_is_not_enough() -> None:
    recorder = _Recorder()

    result = await _agent(recorder, target_tokens=20_000).run(
        "continue", message_history=_history([_OVERVIEW] * _PAIRS)
    )

    summaries = [
        part
        for message in recorder.sent[0]
        if isinstance(message, ModelRequest)
        for part in message.parts
        if isinstance(part, CompactionPart)
    ]
    assert len(summaries) == 1
    assert "SUMMARY" in (summaries[0].content or "")
    assert result.usage.requests == 2


async def test_a_failed_summary_falls_to_the_sliding_window() -> None:
    recorder = _Recorder(summary_fails=True)
    history = _history([_OVERVIEW] * _PAIRS)

    result = await _agent(recorder, target_tokens=20_000).run(
        "continue", message_history=history
    )

    assert result.output == "done"
    assert len(recorder.sent[0]) < len(history)
