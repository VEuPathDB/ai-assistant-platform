"""The trim keeps only the history a new prompt can run over."""

from __future__ import annotations

import asyncio
from dataclasses import replace

import pytest
from pydantic import BaseModel
from pydantic_ai import Agent
from pydantic_ai.exceptions import UsageLimitExceeded
from pydantic_ai.messages import (
    ModelMessage,
    ModelMessagesTypeAdapter,
    ModelRequest,
    ModelResponse,
    TextPart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.models import ModelRequestParameters
from pydantic_ai.models.anthropic import AnthropicModel
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.models.google import GoogleModel
from pydantic_ai.models.openai import OpenAIChatModel
from pydantic_ai.providers.anthropic import AnthropicProvider
from pydantic_ai.providers.google import GoogleProvider
from pydantic_ai.providers.openai import OpenAIProvider
from pydantic_ai.usage import UsageLimits

from assistant_core.graph.thread_history import (
    RunMessagesTap,
    advanced_history,
    dump_thread_history,
    settled_history,
    thread_history,
    with_foreign_calls_as_text,
)
from assistant_core.graph.turn_state import PendingApproval


def _prompt(text: str) -> ModelRequest:
    return ModelRequest(parts=[UserPromptPart(content=text)])


def _answer(text: str) -> ModelResponse:
    return ModelResponse(parts=[TextPart(content=text)])


def test_a_settled_exchange_survives_the_trim() -> None:
    messages: list[ModelMessage] = [_prompt("hello"), _answer("hi")]

    assert settled_history(messages) == messages


def test_a_trailing_tool_call_is_trimmed() -> None:
    settled: list[ModelMessage] = [_prompt("hello"), _answer("hi")]
    messages: list[ModelMessage] = [
        *settled,
        _prompt("count them"),
        ModelResponse(parts=[ToolCallPart(tool_name="count", tool_call_id="c1")]),
    ]

    assert settled_history(messages) == settled


def test_a_stopped_turn_is_trimmed_to_its_prompt() -> None:
    settled: list[ModelMessage] = [_prompt("hello"), _answer("hi")]
    asked = _prompt("count them")
    messages: list[ModelMessage] = [
        *settled,
        asked,
        ModelResponse(parts=[ToolCallPart(tool_name="count", tool_call_id="c1")]),
    ]

    assert settled_history(messages, stopped=True) == [*settled, asked]


def test_a_first_turn_that_settled_nothing_keeps_its_prompt() -> None:
    asked = _prompt("count them")
    messages: list[ModelMessage] = [
        asked,
        ModelResponse(parts=[ToolCallPart(tool_name="count", tool_call_id="c1")]),
    ]

    assert settled_history(messages, stopped=True) == [asked]


def test_a_note_ends_the_kept_history_after_its_prompt() -> None:
    settled: list[ModelMessage] = [_prompt("hello"), _answer("hi")]
    asked = _prompt("count them")
    messages: list[ModelMessage] = [
        *settled,
        asked,
        ModelResponse(parts=[ToolCallPart(tool_name="count", tool_call_id="c1")]),
    ]

    kept = thread_history(dump_thread_history(messages, stopped=True, note="Stopped."))

    assert isinstance(kept[-1], ModelResponse)
    assert (kept[:-1], kept[-1].parts) == (
        [*settled, asked],
        [TextPart(content="Stopped.")],
    )


def test_the_kept_prompt_carries_no_tool_result() -> None:
    prompt = UserPromptPart(content="count them")
    asked = ModelRequest(
        parts=[
            ToolReturnPart(tool_name="count", content="3", tool_call_id="c0"),
            prompt,
        ]
    )
    messages: list[ModelMessage] = [
        asked,
        ModelResponse(parts=[ToolCallPart(tool_name="count", tool_call_id="c1")]),
    ]

    assert settled_history(messages, stopped=True) == [replace(asked, parts=[prompt])]


def test_a_trailing_suspended_answer_is_trimmed() -> None:
    """pydantic-ai refuses a new prompt over a suspended trailing response."""
    settled: list[ModelMessage] = [_prompt("hello"), _answer("hi")]
    suspended = ModelResponse(parts=[TextPart(content="thinking")], state="suspended")
    messages: list[ModelMessage] = [*settled, _prompt("go on"), suspended]

    assert settled_history(messages) == settled


def test_an_incomplete_trailing_answer_survives_the_trim() -> None:
    """Only the two states pydantic-ai refuses count as unsettled."""
    messages: list[ModelMessage] = [
        _prompt("hello"),
        ModelResponse(parts=[TextPart(content="hi")], state="incomplete"),
    ]

    assert settled_history(messages) == messages


def _calls(*call_ids: str) -> ModelResponse:
    return ModelResponse(
        parts=[
            ToolCallPart(tool_name="final_result", tool_call_id=call_id)
            for call_id in call_ids
        ],
    )


def _returned(*call_ids: str) -> ModelRequest:
    return ModelRequest(
        parts=[
            ToolReturnPart(
                tool_name="final_result",
                content="Final result processed.",
                tool_call_id=call_id,
            )
            for call_id in call_ids
        ],
    )


def test_a_call_whose_result_follows_it_ends_an_exchange() -> None:
    messages: list[ModelMessage] = [_prompt("hello"), _calls("c1"), _returned("c1")]

    assert settled_history(messages) == messages


def test_a_call_left_without_a_result_is_trimmed() -> None:
    settled: list[ModelMessage] = [_prompt("hello"), _answer("hi")]
    messages: list[ModelMessage] = [
        *settled,
        _prompt("count"),
        _calls("c1", "c2"),
        _returned("c1"),
    ]

    assert settled_history(messages) == settled


def test_a_stopped_turn_that_settled_a_call_keeps_no_second_prompt() -> None:
    messages: list[ModelMessage] = [
        _prompt("count"),
        _calls("c1"),
        _returned("c1"),
        _calls("c2"),
    ]

    assert settled_history(messages, stopped=True) == messages[:3]


def _calls_forever(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
    count = sum(isinstance(message, ModelResponse) for message in messages)
    return ModelResponse(
        parts=[ToolCallPart(tool_name="ping", tool_call_id=f"c{count + 1}")],
    )


def _pairs(messages: list[ModelMessage]) -> list[tuple[str, str]]:
    calls = [
        call.tool_call_id
        for message in messages
        if isinstance(message, ModelResponse)
        for call in message.tool_calls
    ]
    returns = [
        part.tool_call_id
        for message in messages
        if isinstance(message, ModelRequest)
        for part in message.parts
        if isinstance(part, ToolReturnPart)
    ]
    return list(zip(calls, returns, strict=True))


async def test_a_run_stopped_by_its_limit_keeps_its_messages() -> None:
    agent = Agent(FunctionModel(_calls_forever))

    @agent.tool_plain
    def ping() -> str:
        return "pong"

    tap = RunMessagesTap()
    with pytest.raises(UsageLimitExceeded):
        await agent.run(
            "go",
            usage_limits=UsageLimits(tool_calls_limit=3),
            capabilities=[tap],
        )

    kept = settled_history(tap.messages)
    first = kept[0]
    assert isinstance(first, ModelRequest)
    assert [
        part.content for part in first.parts if isinstance(part, UserPromptPart)
    ] == ["go"]
    assert _pairs(kept) == [("c1", "c1"), ("c2", "c2"), ("c3", "c3")]
    assert isinstance(kept[-1], ModelRequest)
    response = kept[-2]
    assert isinstance(response, ModelResponse)
    assert {call.tool_call_id for call in response.tool_calls} == {
        part.tool_call_id for part in kept[-1].parts if isinstance(part, ToolReturnPart)
    }


async def test_a_cancelled_run_keeps_its_settled_messages() -> None:
    agent = Agent(FunctionModel(_calls_forever))
    waiting = asyncio.Event()
    never = asyncio.Event()
    calls = 0

    @agent.tool_plain
    async def ping() -> str:
        nonlocal calls
        calls += 1
        if calls == 2:
            waiting.set()
            await never.wait()
        return "pong"

    tap = RunMessagesTap()
    run = asyncio.create_task(agent.run("go", capabilities=[tap]))
    await waiting.wait()
    run.cancel()
    with pytest.raises(asyncio.CancelledError):
        await run

    kept = settled_history(tap.messages)
    assert _pairs(kept) == [("c1", "c1")]
    assert isinstance(kept[-1], ModelRequest)


def _history_with_a_call(tool_name: str) -> list[ModelMessage]:
    return [
        _prompt("find readings"),
        ModelResponse(
            parts=[
                TextPart(content="Reading the catalog."),
                ToolCallPart(
                    tool_name=tool_name,
                    args={"plan": "kinases"},
                    tool_call_id="p1",
                ),
            ],
        ),
        ModelRequest(
            parts=[
                ToolReturnPart(
                    tool_name=tool_name,
                    content="2 readings offered",
                    tool_call_id="p1",
                ),
            ],
        ),
        _answer("Two readings."),
    ]


def test_a_foreign_call_becomes_text() -> None:
    converted = with_foreign_calls_as_text(
        _history_with_a_call("propose_readings"),
        frozenset({"get_record_types"}),
    )

    parts = [part for message in converted for part in message.parts]
    assert not [
        part
        for part in parts
        if isinstance(part, ToolCallPart | ToolReturnPart)
        and part.tool_name == "propose_readings"
    ]
    response = converted[1]
    assert isinstance(response, ModelResponse)
    call_text = " ".join(
        part.content for part in response.parts if isinstance(part, TextPart)
    )
    assert "propose_readings" in call_text
    assert '"plan":"kinases"' in call_text
    request = converted[2]
    assert isinstance(request, ModelRequest)
    result_text = " ".join(
        str(part.content) for part in request.parts if isinstance(part, UserPromptPart)
    )
    assert "propose_readings" in result_text
    assert "2 readings offered" in result_text


def test_an_offered_call_is_untouched() -> None:
    history: list[ModelMessage] = _history_with_a_call("propose_readings")

    assert (
        with_foreign_calls_as_text(history, frozenset({"propose_readings"})) == history
    )


async def test_a_run_cancelled_while_the_model_answers_keeps_its_tool_results() -> None:
    waiting = asyncio.Event()
    never = asyncio.Event()

    async def answers_once(
        messages: list[ModelMessage], info: AgentInfo
    ) -> ModelResponse:
        if len(messages) > 1:
            waiting.set()
            await never.wait()
        return _calls_forever(messages, info)

    agent = Agent(FunctionModel(answers_once))

    @agent.tool_plain
    def ping() -> str:
        return "pong"

    tap = RunMessagesTap()
    run = asyncio.create_task(agent.run("go", capabilities=[tap]))
    await waiting.wait()
    run.cancel()
    with pytest.raises(asyncio.CancelledError):
        await run

    kept = settled_history(tap.messages)
    assert _pairs(kept) == [("c1", "c1")]
    assert isinstance(kept[-1], ModelRequest)


def test_an_offered_call_beside_a_foreign_one_stays_a_call() -> None:
    history: list[ModelMessage] = [
        _prompt("find readings"),
        ModelResponse(
            parts=[
                ToolCallPart(tool_name="propose_readings", tool_call_id="p1"),
                ToolCallPart(tool_name="get_record_types", tool_call_id="g1"),
            ],
        ),
        ModelRequest(
            parts=[
                ToolReturnPart(
                    tool_name="propose_readings", content="offered", tool_call_id="p1"
                ),
                ToolReturnPart(
                    tool_name="get_record_types", content="gene", tool_call_id="g1"
                ),
            ],
        ),
    ]

    converted = with_foreign_calls_as_text(history, frozenset({"get_record_types"}))

    assert all(message.parts for message in converted)
    response = converted[1]
    request = converted[2]
    assert isinstance(response, ModelResponse)
    assert isinstance(request, ModelRequest)
    assert [call.tool_call_id for call in response.tool_calls] == ["g1"]
    assert [
        (part.tool_name, part.tool_call_id)
        for part in request.parts
        if isinstance(part, ToolReturnPart)
    ] == [("get_record_types", "g1")]
    assert any(
        isinstance(part, TextPart) and "propose_readings" in part.content
        for part in response.parts
    )
    assert any(
        isinstance(part, UserPromptPart) and "propose_readings" in str(part.content)
        for part in request.parts
    )


def _refused_history(refusal: ModelRequest) -> list[ModelMessage]:
    return [
        _prompt("find readings"),
        ModelResponse(
            parts=[ToolCallPart(tool_name="propose_readings", tool_call_id="p1")],
        ),
        refusal,
    ]


def _prompt_texts(message: ModelMessage) -> list[str]:
    return [
        str(part.content) for part in message.parts if isinstance(part, UserPromptPart)
    ]


def test_a_refused_foreign_call_reads_as_refused() -> None:
    refusal = ModelRequest(
        parts=[
            ToolReturnPart(
                tool_name="propose_readings",
                content="plan is required",
                tool_call_id="p1",
                outcome="retried",
            ),
        ],
    )

    converted = with_foreign_calls_as_text(_refused_history(refusal), frozenset())

    assert _prompt_texts(converted[2]) == [
        "propose_readings was refused: plan is required"
    ]


def test_a_stored_foreign_retry_prompt_reads_as_refused() -> None:
    stored = (
        '[{"kind":"request","parts":[{"part_kind":"retry-prompt",'
        '"tool_name":"propose_readings","content":"plan is required",'
        '"tool_call_id":"p1"}]}]'
    )
    [refusal] = ModelMessagesTypeAdapter.validate_json(stored)
    assert isinstance(refusal, ModelRequest)

    converted = with_foreign_calls_as_text(_refused_history(refusal), frozenset())

    assert _prompt_texts(converted[2]) == [
        "propose_readings was refused: plan is required"
    ]


def _dumped(messages: list[ModelMessage]) -> str:
    return ModelMessagesTypeAdapter.dump_json(messages).decode()


def _parked(prior: list[ModelMessage], call_id: str) -> PendingApproval:
    return PendingApproval(
        phase="agent",
        tool_call_id=call_id,
        tool_name="ask",
        prior_messages_json=_dumped(prior),
    )


_EARLIER: list[ModelMessage] = [_prompt("find kinases"), _answer("40 kinases.")]
_READ = _calls("r1")
_READ_RETURNED = _returned("r1")
_ASK = ModelResponse(parts=[ToolCallPart(tool_name="ask", tool_call_id="ask")])
_ANSWERED = ModelRequest(
    parts=[ToolReturnPart(tool_name="ask", content="yes", tool_call_id="ask")]
)
_PARKED_RUN: list[ModelMessage] = [
    *_EARLIER,
    _prompt("read my account"),
    _READ,
    _READ_RETURNED,
    _ASK,
]
_BETWEEN: list[ModelMessage] = [_prompt("and the genes?"), _answer("12 genes.")]
_READ_ANSWER = _answer("Read.")
_STOPPED = _answer("Stopped.")


def test_a_fresh_turn_keeps_its_settled_run() -> None:
    kept = advanced_history("", _PARKED_RUN, resumed=None, stopped=True)

    assert thread_history(kept) == _PARKED_RUN[:-1]


def test_a_resumed_run_follows_the_turns_the_thread_held() -> None:
    stored = [*_PARKED_RUN[:-1], *_BETWEEN]
    resumed = [*_PARKED_RUN, _ANSWERED, _READ_ANSWER]

    kept = (
        thread_history(
            advanced_history(
                _dumped(stored),
                resumed,
                resumed=_parked(_PARKED_RUN, "ask"),
                stopped=False,
            )
        )
        or []
    )

    told = kept[len(stored)]
    assert (kept[: len(stored)], kept[len(stored) + 1 :]) == (
        stored,
        [_ASK, _ANSWERED, _READ_ANSWER],
    )
    assert isinstance(told, ModelRequest)
    assert _prompt_texts(told) == ["The task from an earlier message finished."]


def test_a_resumed_run_past_a_compaction_starts_at_the_parked_call() -> None:
    summary: list[ModelMessage] = [_prompt("Summary of the thread."), _answer("Ok.")]
    resumed = [*summary, _ASK, _ANSWERED, _READ_ANSWER]

    kept = advanced_history(
        _dumped(_PARKED_RUN[:-1]),
        resumed,
        resumed=_parked(_PARKED_RUN, "ask"),
        stopped=False,
    )

    assert thread_history(kept) == [
        *_PARKED_RUN[:-1],
        _ASK,
        _ANSWERED,
        _READ_ANSWER,
    ]


def test_a_resumed_run_whose_compaction_dropped_the_call_adds_only_new_messages() -> (
    None
):
    first = _PARKED_RUN[0]
    assert isinstance(first, ModelRequest)
    summary = _prompt("Summary of the thread.")
    compacted: list[ModelMessage] = [
        replace(first, parts=list(first.parts)),
        summary,
        _READ_ANSWER,
    ]

    kept = (
        thread_history(
            advanced_history(
                _dumped(_PARKED_RUN[:-1]),
                compacted,
                resumed=_parked(_PARKED_RUN, "ask"),
                stopped=False,
            )
        )
        or []
    )

    assert kept == [*_PARKED_RUN[:-1], summary, _READ_ANSWER]
    assert [text for m in kept for text in _prompt_texts(m)].count("find kinases") == 1


def test_a_resumed_run_that_parks_again_keeps_its_settled_part() -> None:
    again = ModelResponse(parts=[ToolCallPart(tool_name="ask", tool_call_id="ask2")])
    resumed = [*_PARKED_RUN, _ANSWERED, again]

    kept = advanced_history(
        _dumped(_PARKED_RUN[:-1]),
        resumed,
        resumed=_parked(_PARKED_RUN, "ask"),
        stopped=True,
    )

    assert thread_history(kept) == [*_PARKED_RUN[:-1], _ASK, _ANSWERED]


def test_a_resumed_run_that_settled_nothing_leaves_the_thread_with_a_note() -> None:
    stored = _dumped(_PARKED_RUN[:-1])

    kept = advanced_history(
        stored,
        _PARKED_RUN,
        resumed=_parked(_PARKED_RUN, "ask"),
        stopped=True,
        note="Stopped.",
    )

    *held, noted = thread_history(kept) or []
    assert isinstance(noted, ModelResponse)
    assert (held, noted.parts) == (_PARKED_RUN[:-1], _STOPPED.parts)


def _after_a_later_turn() -> list[ModelMessage]:
    kept = advanced_history(
        _dumped([*_PARKED_RUN[:-1], *_BETWEEN]),
        [*_PARKED_RUN, _ANSWERED, _READ_ANSWER],
        resumed=_parked(_PARKED_RUN, "ask"),
        stopped=False,
    )
    return [*(thread_history(kept) or []), _prompt("and now?")]


class _Turn(BaseModel):
    role: str
    parts: list[dict[str, object]]


async def test_a_task_answered_after_a_later_turn_maps_for_gemini() -> None:
    model = GoogleModel("gemini-3.8-flash", provider=GoogleProvider(api_key="test-key"))

    _, contents = await model._map_messages(
        _after_a_later_turn(), ModelRequestParameters()
    )

    turns = [_Turn.model_validate(content) for content in contents]
    calling = [
        n
        for n, turn in enumerate(turns)
        if any("function_call" in part for part in turn.parts)
    ]
    assert calling
    assert [turns[n - 1].role for n in calling] == ["user"] * len(calling)


async def test_a_task_answered_after_a_later_turn_maps_for_anthropic_and_openai() -> (
    None
):
    history = _after_a_later_turn()
    anthropic = AnthropicModel(
        "claude-sonnet-5", provider=AnthropicProvider(api_key="test-key")
    )
    openai = OpenAIChatModel(
        "gpt-5.6-luna", provider=OpenAIProvider(api_key="test-key")
    )

    _, claude = await anthropic._map_message(history, ModelRequestParameters(), {})
    chat = await openai._map_messages(history, ModelRequestParameters())

    assert (len(claude) > 0, len(chat) > 0) == (True, True)


def test_a_resumed_answer_in_words_said_before_is_still_added() -> None:
    earlier = _answer("Read.")
    stored = [*_PARKED_RUN[:-1], _prompt("and again?"), earlier]

    kept = (
        thread_history(
            advanced_history(
                _dumped(stored),
                [*_PARKED_RUN, _ANSWERED, _READ_ANSWER],
                resumed=_parked(_PARKED_RUN, "ask"),
                stopped=False,
            )
        )
        or []
    )

    assert kept[-3:] == [_ASK, _ANSWERED, _READ_ANSWER]
