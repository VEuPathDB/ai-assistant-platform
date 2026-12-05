from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass

import httpx2
from anthropic import AsyncAnthropic
from openai import AsyncOpenAI
from pydantic import BaseModel, ConfigDict, JsonValue
from pydantic_ai import Agent, RunContext
from pydantic_ai.capabilities import ProcessHistory
from pydantic_ai.messages import ModelMessagesTypeAdapter
from pydantic_ai.models import Model
from pydantic_ai.models.anthropic import AnthropicModel
from pydantic_ai.models.openai import OpenAIResponsesModel
from pydantic_ai.providers.anthropic import AnthropicProvider
from pydantic_ai.providers.openai import OpenAIProvider

from assistant_core.conversation.history import HISTORY_PROCESSORS
from assistant_core.models.settings import build_model_settings

_NEW_ROWS = "- Drop step a"
_BREAKPOINTS = frozenset({"cache_control", "prompt_cache_breakpoint"})


class _OpenAIBody(BaseModel):
    model_config = ConfigDict(extra="ignore")

    input: list[JsonValue]
    instructions: str | None = None
    tools: list[JsonValue] = []


class _AnthropicBody(BaseModel):
    model_config = ConfigDict(extra="ignore")

    system: list[JsonValue] = []
    tools: list[JsonValue] = []
    messages: list[JsonValue]


@dataclass
class _Board:
    rows: str


def _responses_reply(n: int, item: dict[str, object]) -> dict[str, object]:
    return {
        "id": f"resp_{n}",
        "object": "response",
        "created_at": 0,
        "model": "gpt-5.6-luna",
        "status": "completed",
        "parallel_tool_calls": True,
        "tool_choice": "auto",
        "tools": [],
        "output": [item],
        "usage": {
            "input_tokens": 1,
            "input_tokens_details": {"cached_tokens": 0},
            "output_tokens": 1,
            "output_tokens_details": {"reasoning_tokens": 0},
            "total_tokens": 2,
        },
    }


def _responses_answer(n: int) -> dict[str, object]:
    return _responses_reply(
        n,
        {
            "type": "message",
            "id": f"msg_{n}",
            "role": "assistant",
            "status": "completed",
            "content": [{"type": "output_text", "text": "done", "annotations": []}],
        },
    )


_RESPONSES_REPLIES = [
    _responses_reply(
        1,
        {
            "type": "function_call",
            "id": "fc_1",
            "call_id": "call_1",
            "name": "offer_rows",
            "arguments": "{}",
            "status": "completed",
        },
    ),
    _responses_answer(2),
    _responses_answer(3),
]


def _messages_reply(n: int, block: dict[str, object], stop: str) -> dict[str, object]:
    return {
        "id": f"msg_{n}",
        "type": "message",
        "role": "assistant",
        "model": "claude-sonnet-5",
        "content": [block],
        "stop_reason": stop,
        "stop_sequence": None,
        "usage": {"input_tokens": 1, "output_tokens": 1},
    }


_MESSAGES_REPLIES = [
    _messages_reply(
        1,
        {"type": "tool_use", "id": "toolu_1", "name": "offer_rows", "input": {}},
        "tool_use",
    ),
    _messages_reply(2, {"type": "text", "text": "done"}, "end_turn"),
    _messages_reply(3, {"type": "text", "text": "done"}, "end_turn"),
]


def _transport(
    sent: list[bytes], replies: list[dict[str, object]]
) -> httpx2.AsyncClient:
    def _answer(request: httpx2.Request) -> httpx2.Response:
        sent.append(request.content)
        return httpx2.Response(200, json=replies[len(sent) - 1])

    return httpx2.AsyncClient(transport=httpx2.MockTransport(_answer))


def _openai(sent: list[bytes]) -> OpenAIResponsesModel:
    client = AsyncOpenAI(
        api_key="test-key",
        http_client=_transport(sent, _RESPONSES_REPLIES),
        max_retries=0,
    )
    return OpenAIResponsesModel(
        "gpt-5.6-luna", provider=OpenAIProvider(openai_client=client)
    )


def _anthropic(sent: list[bytes]) -> AnthropicModel:
    client = AsyncAnthropic(
        api_key="test-key",
        http_client=_transport(sent, _MESSAGES_REPLIES),
        max_retries=0,
    )
    return AnthropicModel(
        "claude-sonnet-5", provider=AnthropicProvider(anthropic_client=client)
    )


def rows_section(ctx: RunContext[_Board]) -> str:
    return f"## Open rows\n{ctx.deps.rows}"


def _agent(model: Model, model_id: str) -> Agent[_Board, str]:
    agent: Agent[_Board, str] = Agent(
        model,
        instructions="You build strategies.",
        model_settings=build_model_settings(model_id),
        deps_type=_Board,
        capabilities=[ProcessHistory[_Board](p) for p in HISTORY_PROCESSORS],
    )
    agent.instructions(name="rows_section", on_change="append")(rows_section)

    @agent.tool
    def offer_rows(ctx: RunContext[_Board]) -> str:
        """Offer new rows."""
        ctx.deps.rows = _NEW_ROWS
        return "Stored rows."

    return agent


async def _run(
    build: Callable[[list[bytes]], Model], model_id: str
) -> list[dict[str, JsonValue]]:
    sent: list[bytes] = []
    await _agent(build(sent), model_id).run(
        "narrow it", deps=_Board(rows="- Finish the rest")
    )
    return [json.loads(body) for body in sent]


def _unmarked(value: JsonValue) -> JsonValue:
    match value:
        case dict():
            return {k: _unmarked(v) for k, v in value.items() if k not in _BREAKPOINTS}
        case list():
            return [_unmarked(item) for item in value]
        case _:
            return value


def _marked(value: JsonValue) -> bool:
    match value:
        case dict():
            return bool(_BREAKPOINTS & value.keys()) or any(
                _marked(v) for v in value.values()
            )
        case list():
            return any(_marked(item) for item in value)
        case _:
            return False


async def test_an_openai_section_change_keeps_the_request_prefix() -> None:
    first, second = (
        _OpenAIBody.model_validate(body)
        for body in await _run(_openai, "openai:gpt-5.6-luna")
    )

    assert first.instructions is None
    assert second.instructions is None
    assert _marked(first.input[0])
    assert second.tools == first.tools
    assert second.input[: len(first.input)] == first.input
    assert _NEW_ROWS in json.dumps(second.input[len(first.input) :])


async def test_an_anthropic_section_change_keeps_the_request_prefix() -> None:
    raw = await _run(_anthropic, "anthropic:claude-sonnet-5")
    first, second = (_AnthropicBody.model_validate(body) for body in raw)

    for body in (first, second):
        assert _marked(body.system[-1])
        assert _marked(body.tools[-1])
        assert _marked(body.messages[-1])
    assert second.system == first.system
    assert second.tools == first.tools
    earlier = _unmarked(first.messages)
    assert _unmarked(second.messages[: len(first.messages)]) == earlier
    assert _NEW_ROWS in json.dumps(second.messages[len(first.messages) :])


async def test_a_run_resumed_from_stored_history_keeps_the_prefix() -> None:
    sent: list[bytes] = []
    board = _Board(rows="- Finish the rest")
    agent = _agent(_openai(sent), "openai:gpt-5.6-luna")
    ran = await agent.run("narrow it", deps=board)
    stored = ModelMessagesTypeAdapter.validate_json(
        ModelMessagesTypeAdapter.dump_json(ran.all_messages())
    )

    await agent.run("go on", deps=board, message_history=stored)

    _, second, third = (_OpenAIBody.model_validate(json.loads(body)) for body in sent)
    assert third.instructions == second.instructions
    assert third.input[: len(second.input)] == second.input
