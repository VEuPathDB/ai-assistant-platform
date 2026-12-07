from __future__ import annotations

from pydantic_ai import Agent, RunContext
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
from pydantic_ai_harness import SummarizingCompaction

from assistant_core.conversation.history import (
    CLEARED_RESULT,
    context_compaction,
    history_tokens,
    is_summary_request,
)
from assistant_core.conversation.history.context import SUMMARY_INSTRUCTIONS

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


class _Recorder:
    def __init__(self, *, summary_fails: bool = False) -> None:
        self.sent: list[list[ModelMessage]] = []
        self.summary_fails = summary_fails
        self.summary_attempts = 0

    def __call__(self, messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        if is_summary_request(info.instructions):
            self.summary_attempts += 1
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
    assert recorder.summary_attempts == 1
    assert len(recorder.sent[0]) < len(history)


def test_a_cleared_result_states_the_fact_only() -> None:
    assert CLEARED_RESULT == "[Earlier tool result cleared to save room.]"


class _Pin:
    def __init__(self) -> None:
        self.value = "pin A"


class _PinRecorder:
    def __init__(self) -> None:
        self.sent: list[tuple[list[ModelMessage], str | None]] = []
        self.summary_attempts = 0

    def __call__(self, messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        if is_summary_request(info.instructions):
            self.summary_attempts += 1
            return ModelResponse(parts=[TextPart(content="SUMMARY")])
        self.sent.append((list(messages), info.instructions))
        step = len(self.sent)
        if step == 1:
            return ModelResponse(
                parts=[ToolCallPart(tool_name="flip", args={}, tool_call_id="flip")]
            )
        if step == 2:
            return ModelResponse(
                parts=[ToolCallPart(tool_name=_OVERVIEW, args={}, tool_call_id="big")]
            )
        return ModelResponse(parts=[TextPart(content="done")])


def _sent_text(messages: list[ModelMessage], instructions: str | None) -> str:
    prompts = [
        part.content
        for message in messages
        if isinstance(message, ModelRequest)
        for part in message.parts
        if isinstance(part, UserPromptPart) and isinstance(part.content, str)
    ]
    return "\n".join([instructions or "", *prompts])


async def test_compaction_keeps_the_latest_appended_instruction() -> None:
    recorder = _PinRecorder()
    agent: Agent[_Pin, str] = Agent(
        FunctionModel(recorder),
        deps_type=_Pin,
        capabilities=[
            context_compaction(
                target_tokens=20_000, reference_tools=frozenset({_OVERVIEW})
            )
        ],
    )

    def pin(ctx: RunContext[_Pin]) -> str:
        return ctx.deps.value

    agent.instructions(name="pin", on_change="append")(pin)

    @agent.tool
    def flip(ctx: RunContext[_Pin]) -> str:
        ctx.deps.value = "pin B"
        return "flipped"

    @agent.tool_plain(name=_OVERVIEW)
    def overview() -> str:
        return _result(99) * 8

    await agent.run("continue", deps=_Pin(), message_history=_history([_OVERVIEW] * 4))

    messages, instructions = recorder.sent[-1]
    assert "pin B" in _sent_text(*recorder.sent[1])
    assert recorder.summary_attempts == 1
    assert any(
        isinstance(part, CompactionPart)
        for message in messages
        if isinstance(message, ModelRequest)
        for part in message.parts
    )
    assert "pin B" in _sent_text(messages, instructions)
    assert "pin A" not in _sent_text(messages, instructions)


async def test_the_summary_request_is_the_one_marked() -> None:
    recorder = _Recorder()

    await _agent(recorder, target_tokens=20_000).run(
        "continue", message_history=_history([_OVERVIEW] * _PAIRS)
    )

    assert recorder.summary_attempts == 1
    assert [is_summary_request(None), is_summary_request("rank them")] == [
        False,
        False,
    ]


def test_the_summary_keeps_the_harness_guidance() -> None:
    assert SummarizingCompaction().instructions == SUMMARY_INSTRUCTIONS


def test_history_tokens_grow_with_the_history() -> None:
    short = history_tokens(_history([_OVERVIEW]))

    assert history_tokens(_history([_OVERVIEW] * _PAIRS)) > short * (_PAIRS - 1)
