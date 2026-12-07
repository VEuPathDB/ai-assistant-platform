from __future__ import annotations

import asyncio
import contextlib
from dataclasses import dataclass, field
from typing import Any

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Command
from pydantic import BaseModel
from pydantic_ai.messages import (
    ModelMessage,
    ModelMessagesTypeAdapter,
    ModelRequest,
    ModelResponse,
    TextPart,
    UserPromptPart,
)

from assistant_core.graph.thread_history import keep_the_stopped_history

_NOTE = "This turn was stopped before it finished."
_CONFIG: RunnableConfig = {"configurable": {"thread_id": "stopped"}}


class _State(BaseModel):
    thread_messages_json: str = ""


def _dumped(messages: list[ModelMessage]) -> str:
    return ModelMessagesTypeAdapter.dump_json(messages).decode()


_EARLIER = _dumped(
    [
        ModelRequest(parts=[UserPromptPart(content="Find kinases")]),
        ModelResponse(parts=[TextPart(content="40 kinases.")]),
    ]
)
_KEPT = _dumped(
    [
        ModelRequest(parts=[UserPromptPart(content="Narrow them")]),
        ModelResponse(parts=[TextPart(content="12 remain.")]),
    ]
)


@dataclass
class _Hangs:
    keeps: str | None
    entered: asyncio.Event = field(default_factory=asyncio.Event)

    async def answer(self, state: _State) -> Command[Any]:
        del state
        try:
            self.entered.set()
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            if self.keeps is None:
                raise
            return Command(goto=END, update={"thread_messages_json": self.keeps})
        return Command(goto=END)

    def graph(self) -> CompiledStateGraph[Any, Any, Any, Any]:
        graph: StateGraph[_State, None, _State, _State] = StateGraph(_State)
        graph.add_node("answer", self.answer)
        graph.add_edge(START, "answer")
        return graph.compile(checkpointer=InMemorySaver())


async def _stopped(hangs: _Hangs) -> CompiledStateGraph[Any, Any, Any, Any]:
    graph = hangs.graph()
    turn = asyncio.create_task(
        graph.ainvoke(_State(thread_messages_json=_EARLIER), config=_CONFIG)
    )
    await hangs.entered.wait()
    turn.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await turn
    return graph


async def _history(graph: CompiledStateGraph[Any, Any, Any, Any]) -> list[str]:
    stored = _State.model_validate((await graph.aget_state(_CONFIG)).values)
    return [
        str(part.content)
        for message in ModelMessagesTypeAdapter.validate_json(
            stored.thread_messages_json
        )
        for part in message.parts
        if isinstance(part, TextPart | UserPromptPart)
    ]


async def test_the_history_a_stopped_node_kept_is_committed() -> None:
    graph = await _stopped(_Hangs(keeps=_KEPT))

    await keep_the_stopped_history(graph, _CONFIG)

    assert await _history(graph) == ["Narrow them", "12 remain."]


async def test_a_note_ends_the_kept_history() -> None:
    graph = await _stopped(_Hangs(keeps=_KEPT))

    await keep_the_stopped_history(graph, _CONFIG, note=_NOTE)

    assert await _history(graph) == ["Narrow them", "12 remain.", _NOTE]


async def test_a_note_ends_the_earlier_history_when_the_node_kept_none() -> None:
    graph = await _stopped(_Hangs(keeps=None))

    await keep_the_stopped_history(graph, _CONFIG, note=_NOTE)

    assert await _history(graph) == ["Find kinases", "40 kinases.", _NOTE]


async def test_a_stop_with_no_note_and_nothing_kept_leaves_the_history() -> None:
    graph = await _stopped(_Hangs(keeps=None))

    await keep_the_stopped_history(graph, _CONFIG)

    assert await _history(graph) == ["Find kinases", "40 kinases."]
