from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any, Literal

from langgraph.errors import GraphBubbleUp
from pydantic_ai.exceptions import AgentRunError, ContentFilterError
from pydantic_ai.messages import (
    CapabilityLoadDeltaEvent,
    FunctionToolResultEvent,
    ModelSettingsDeltaEvent,
    OutputToolResultEvent,
    PartDeltaEvent,
    PartEndEvent,
    PartStartEvent,
    TextPart,
    ThinkingPart,
    ToolAvailabilityDeltaEvent,
    ToolReturnPart,
)
from pydantic_ai.ui.vercel_ai._event_stream import VercelAIEventStream
from pydantic_ai.ui.vercel_ai.request_types import SubmitMessage
from pydantic_ai.ui.vercel_ai.response_types import (
    BaseChunk,
    DoneChunk,
    ErrorChunk,
    FinishChunk,
    StartChunk,
    ToolApprovalRequestChunk,
    ToolInputAvailableChunk,
    ToolInputDeltaChunk,
    ToolInputErrorChunk,
    ToolInputStartChunk,
    ToolOutputAvailableChunk,
    ToolOutputDeniedChunk,
    ToolOutputErrorChunk,
)

from assistant_core.errors import ModelDeclinedError
from assistant_core.graph.stream_events import turn_withdrawn_event
from assistant_core.graph.tool_summary import summary_chunks
from assistant_core.platform.logging import get_logger

logger = get_logger(__name__)

# TODO(upstream): remove once pydantic-ai exposes
# ``VERCEL_AI_DSP_HEADERS`` from ``pydantic_ai.ui.vercel_ai`` (currently
# only available via the private ``_event_stream`` module).
VERCEL_AI_DSP_HEADERS: dict[str, str] = {
    "x-vercel-ai-ui-message-stream": "v1",
}


def _stopped_turn_text(reference: str | None) -> str:
    stopped = "This turn stopped on an error before it could finish."
    return stopped if reference is None else f"{stopped} Reference: {reference}."


DECLINED_BY_THE_MODEL = (
    "The model declined this request. Try rephrasing it, or pick a different model."
)


def declined_request(error: Exception) -> ModelDeclinedError | None:
    match error:
        case ModelDeclinedError():
            return error
        case ContentFilterError():
            return ModelDeclinedError(DECLINED_BY_THE_MODEL)
        case _:
            return None


_REFUSED_ARGUMENTS = "Sent with arguments the tool does not accept"


def _corrected(part: ToolReturnPart) -> list[BaseChunk]:
    match part:
        case ToolReturnPart(
            outcome="retried",
            content=str() as said,
            tool_call_id=call_id,
            tool_name=name,
        ):
            return summary_chunks(call_id, action=name, result=said, status="corrected")
        case ToolReturnPart(outcome="retried", tool_call_id=call_id, tool_name=name):
            return summary_chunks(
                call_id, action=name, result=_REFUSED_ARGUMENTS, status="corrected"
            )
        case _:
            return []


_PHASE_STUB_INPUT: SubmitMessage = SubmitMessage(
    trigger="submit-message",
    id="phase",
    messages=[],
)


@dataclass
class PinnedVercelAIEventStream(VercelAIEventStream[Any, Any]):
    # TODO(upstream): file against pydantic-ai. Base class uses a single
    # mutable ``self.message_id`` so an interleaved ``ThinkingPart`` between
    # a TextPart's start and its first delta routes the delta with the
    # wrong id (validator rejects:
    # ``Received reasoning-delta for missing reasoning part with ID ...``).
    # Suggested fix upstream: key id by ``event.index`` instead of
    # ``self.message_id``. Once fixed, delete this class and use
    # ``VercelAIEventStream`` directly in ``PhaseStreamEmitter``.

    prompt_message_id: str | None = None
    _index_to_message_id: dict[int, str] = field(default_factory=dict, init=False)

    async def on_error(
        self,
        error: Exception,
    ) -> AsyncIterator[BaseChunk]:
        # GraphBubbleUp is langgraph control flow; re-raise so Pregel sees it.
        if isinstance(error, GraphBubbleUp):
            raise error
        declined = declined_request(error)
        if declined is not None:
            async for chunk in self._withdraw(declined):
                yield chunk
            return
        logger.error(
            "pydantic-ai stream raised; converting to chat-visible ErrorChunk",
            exc_info=error,
            error_type=type(error).__name__,
            error_msg=str(error),
            message_id=self.server_message_id,
        )
        async for chunk in super().on_error(error):
            yield self._shown_error(chunk, error)

    def _shown_error(self, chunk: BaseChunk, error: Exception) -> BaseChunk:
        match chunk, error:
            case ErrorChunk(), AgentRunError():
                return chunk
            case ErrorChunk(), _:
                return ErrorChunk(error_text=_stopped_turn_text(self.server_message_id))
            case _:
                return chunk

    async def handle_function_tool_result(
        self,
        event: FunctionToolResultEvent,
    ) -> AsyncIterator[BaseChunk]:
        async for chunk in super().handle_function_tool_result(event):
            yield chunk
        for chunk in _corrected(event.part):
            yield chunk

    async def handle_output_tool_result(
        self,
        event: OutputToolResultEvent,
    ) -> AsyncIterator[BaseChunk]:
        async for chunk in super().handle_output_tool_result(event):
            yield chunk
        for chunk in _corrected(event.part):
            yield chunk

    async def _withdraw(self, declined: ModelDeclinedError) -> AsyncIterator[BaseChunk]:
        logger.warning(
            "the model declined the turn's request",
            model=declined.model_id,
            withdrawn=self.prompt_message_id,
        )
        yield turn_withdrawn_event(
            error_text=declined.text,
            message_id=self.prompt_message_id,
        )
        async for chunk in super().on_error(declined):
            yield chunk

    async def handle_part_start(
        self,
        event: PartStartEvent,
    ) -> AsyncIterator[BaseChunk]:
        async for chunk in super().handle_part_start(event):
            yield chunk
        if isinstance(event.part, (TextPart, ThinkingPart)):
            self._index_to_message_id[event.index] = self.message_id

    async def handle_part_delta(
        self,
        event: PartDeltaEvent,
    ) -> AsyncIterator[BaseChunk]:
        pinned = self._index_to_message_id.get(event.index)
        if pinned is None:
            async for chunk in super().handle_part_delta(event):
                yield chunk
            return
        saved = self.message_id
        self.message_id = pinned
        try:
            async for chunk in super().handle_part_delta(event):
                yield chunk
        finally:
            self.message_id = saved

    async def handle_part_end(
        self,
        event: PartEndEvent,
    ) -> AsyncIterator[BaseChunk]:
        pinned = self._index_to_message_id.get(event.index)
        if pinned is None:
            async for chunk in super().handle_part_end(event):
                yield chunk
            return
        saved = self.message_id
        self.message_id = pinned
        try:
            async for chunk in super().handle_part_end(event):
                yield chunk
        finally:
            self.message_id = saved


_TOOL_OUTPUT_CHUNKS = (
    ToolOutputAvailableChunk,
    ToolOutputErrorChunk,
    ToolOutputDeniedChunk,
    ToolApprovalRequestChunk,
)


_HISTORY_DELTAS = (
    ModelSettingsDeltaEvent,
    ToolAvailabilityDeltaEvent,
    CapabilityLoadDeltaEvent,
)


async def _without_history_deltas(events: AsyncIterator[Any]) -> AsyncIterator[Any]:
    async for event in events:
        if not isinstance(event, _HISTORY_DELTAS):
            yield event


@dataclass
class DeferredToolHint:
    tool_call_id: str
    tool_name: str
    tool_args: dict[str, Any]


@dataclass
class PhaseStreamEmitter:
    # Strips turn-level ``StartChunk``/``FinishChunk``/``DoneChunk`` markers
    # so multiple phase runs can be concatenated into one v6 stream.

    message_id: str
    sdk_version: Literal[5, 6] = 6
    deferred_hints: list[DeferredToolHint] = field(default_factory=list)
    prompt_message_id: str | None = None
    _stream: PinnedVercelAIEventStream = field(init=False)
    _started_tool_call_ids: set[str] = field(default_factory=set, init=False)

    def __post_init__(self) -> None:
        self._stream = PinnedVercelAIEventStream(
            run_input=_PHASE_STUB_INPUT,
            sdk_version=self.sdk_version,
            server_message_id=self.message_id,
            prompt_message_id=self.prompt_message_id,
        )
        self._stream.message_id = self.message_id

    async def chunks(
        self,
        events: AsyncIterator[Any],
    ) -> AsyncIterator[BaseChunk]:
        async for chunk in self._stream.transform_stream(
            _without_history_deltas(events)
        ):
            if isinstance(chunk, (StartChunk, FinishChunk, DoneChunk)):
                continue
            for synthetic in self._synthesize_missing_start(chunk):
                yield synthetic
            yield chunk

    def _synthesize_missing_start(
        self,
        chunk: BaseChunk,
    ) -> list[BaseChunk]:
        if isinstance(chunk, ToolInputStartChunk):
            self._started_tool_call_ids.add(chunk.tool_call_id)
            return []
        # ToolInputDeltaChunk / ToolInputAvailableChunk / ToolInputErrorChunk
        # always follow a ToolInputStartChunk emitted by the upstream stream
        # in normal turns; for resume turns where pydantic-ai's CallToolsNode
        # skips part-event replay, the delta/output chunks for the deferred
        # call land first. Backfill the missing start (and an
        # input-available stub) so the browser parser accepts them.
        if isinstance(chunk, _TOOL_OUTPUT_CHUNKS) and not isinstance(
            chunk,
            ToolApprovalRequestChunk,
        ):
            tool_call_id = chunk.tool_call_id
            if tool_call_id in self._started_tool_call_ids:
                return []
            self._started_tool_call_ids.add(tool_call_id)
            hint = next(
                (h for h in self.deferred_hints if h.tool_call_id == tool_call_id),
                None,
            )
            if hint is None:
                return []
            return [
                ToolInputStartChunk(
                    tool_call_id=tool_call_id,
                    tool_name=hint.tool_name,
                ),
                ToolInputAvailableChunk(
                    tool_call_id=tool_call_id,
                    tool_name=hint.tool_name,
                    input=hint.tool_args,
                ),
            ]
        if isinstance(
            chunk,
            (ToolInputDeltaChunk, ToolInputAvailableChunk, ToolInputErrorChunk),
        ):
            self._started_tool_call_ids.add(chunk.tool_call_id)
        return []
