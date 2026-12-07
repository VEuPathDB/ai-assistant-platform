from __future__ import annotations

import asyncio
import contextlib
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID, uuid4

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
    ToolCallPart,
    UserPromptPart,
)

from assistant_core.graph.thread_history import (
    dump_thread_history,
    keep_the_stopped_history,
)

_NOTE = "This turn was stopped before it finished."
_CONFIG: RunnableConfig = {"configurable": {"thread_id": "stopped"}}


class _State(BaseModel):
    thread_messages_json: str = ""
    user_message_id: UUID | None = None
    user_prompt: str = ""
    turn_message_id: UUID | None = None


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

_UNSETTLED = dump_thread_history(
    [
        ModelRequest(parts=[UserPromptPart(content="Narrow them")]),
        ModelResponse(parts=[ToolCallPart(tool_name="count", tool_call_id="c1")]),
    ],
    stopped=True,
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


async def _stopped(
    hangs: _Hangs, turn: dict[str, Any] | None = None
) -> CompiledStateGraph[Any, Any, Any, Any]:
    graph = hangs.graph()
    await graph.aupdate_state(
        _CONFIG,
        {"thread_messages_json": _EARLIER, "user_message_id": uuid4()},
        as_node="answer",
    )
    started = asyncio.create_task(
        graph.ainvoke(
            {
                **(
                    {"user_message_id": uuid4(), "user_prompt": "Narrow them"}
                    if turn is None
                    else turn
                ),
                "turn_message_id": uuid4(),
            },
            config=_CONFIG,
        )
    )
    await hangs.entered.wait()
    started.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await started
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


async def test_a_note_follows_the_stopped_prompt_when_the_node_kept_none() -> None:
    graph = await _stopped(_Hangs(keeps=None))

    await keep_the_stopped_history(graph, _CONFIG, note=_NOTE)

    assert await _history(graph) == [
        "Find kinases",
        "40 kinases.",
        "Narrow them",
        _NOTE,
    ]


async def test_a_stop_with_no_note_and_nothing_kept_keeps_its_prompt() -> None:
    graph = await _stopped(_Hangs(keeps=None))

    await keep_the_stopped_history(graph, _CONFIG)

    assert await _history(graph) == ["Find kinases", "40 kinases.", "Narrow them"]


async def test_a_stopped_resume_adds_no_prompt_of_an_earlier_turn() -> None:
    graph = await _stopped(_Hangs(keeps=None), turn={})
    before = [
        snapshot.metadata
        async for snapshot in graph.aget_state_history(_CONFIG)
        if snapshot.metadata and snapshot.metadata["source"] == "input"
    ]
    assert before

    await keep_the_stopped_history(graph, _CONFIG, note=_NOTE)

    assert await _history(graph) == ["Find kinases", "40 kinases.", _NOTE]


@dataclass
class _WritesThenHangs:
    entered: asyncio.Event = field(default_factory=asyncio.Event)

    async def answer(self, state: _State) -> dict[str, str]:
        del state
        return {"thread_messages_json": _KEPT}

    async def finish(self, state: _State) -> None:
        del state
        self.entered.set()
        await asyncio.Event().wait()

    def graph(self) -> CompiledStateGraph[Any, Any, Any, Any]:
        graph: StateGraph[_State, None, _State, _State] = StateGraph(_State)
        graph.add_node("answer", self.answer)
        graph.add_node("finish", self.finish)
        graph.add_edge(START, "answer")
        graph.add_edge("answer", "finish")
        return graph.compile(checkpointer=InMemorySaver())


async def test_a_note_after_a_written_history_adds_no_second_prompt() -> None:
    hangs = _WritesThenHangs()
    graph = hangs.graph()
    started = asyncio.create_task(
        graph.ainvoke(
            {"user_message_id": uuid4(), "user_prompt": "Narrow them"},
            config=_CONFIG,
        )
    )
    await hangs.entered.wait()
    started.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await started

    await keep_the_stopped_history(graph, _CONFIG, note=_NOTE)

    assert await _history(graph) == ["Narrow them", "12 remain.", _NOTE]


async def test_a_turn_stopped_before_anything_settled_keeps_its_prompt() -> None:
    graph = await _stopped(_Hangs(keeps=_UNSETTLED))

    await keep_the_stopped_history(graph, _CONFIG)

    assert await _history(graph) == ["Narrow them"]


async def test_a_note_follows_the_prompt_of_a_turn_that_settled_nothing() -> None:
    graph = await _stopped(_Hangs(keeps=_UNSETTLED))

    await keep_the_stopped_history(graph, _CONFIG, note=_NOTE)

    assert await _history(graph) == ["Narrow them", _NOTE]


async def _finished() -> CompiledStateGraph[Any, Any, Any, Any]:
    graph = _Hangs(keeps=None).graph()
    await graph.aupdate_state(
        _CONFIG, _State(thread_messages_json=_EARLIER), as_node="answer"
    )
    return graph


async def test_a_note_ends_the_history_of_a_graph_with_no_task_left() -> None:
    graph = await _finished()
    assert (await graph.aget_state(_CONFIG)).tasks == ()

    await keep_the_stopped_history(graph, _CONFIG, note=_NOTE)

    assert await _history(graph) == ["Find kinases", "40 kinases.", _NOTE]
