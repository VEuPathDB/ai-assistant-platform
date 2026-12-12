"""The msgpack allowlist binds at construction, so every decode enforces it."""

from __future__ import annotations

from langgraph.checkpoint.serde.event_hooks import (
    SerdeEvent,
    register_serde_event_listener,
)
from pydantic import BaseModel
from pydantic_ai.ui.vercel_ai.request_types import FileUIPart, TextUIPart

from assistant_core.conversation.serde import (
    CORE_CHECKPOINT_TYPES,
    build_checkpoint_serde,
    checkpoint_types,
)
from assistant_core.platform.telemetry import TurnTelemetry
from assistant_core.platform.types import PaidBy


class _DeclaredState(BaseModel):
    label: str


class _UndeclaredState(BaseModel):
    label: str


def test_a_core_type_survives_a_round_trip() -> None:
    serde = build_checkpoint_serde()
    part = TextUIPart(text="hello")

    assert serde.loads_typed(serde.dumps_typed(part)) == part


def test_a_file_part_of_the_user_message_survives_a_round_trip() -> None:
    serde = build_checkpoint_serde()
    part = FileUIPart(
        media_type="image/png",
        filename="blot.png",
        url="data:image/png;base64,iVBORw0KGgotcHJvYmUtaW1hZ2U=",
    )

    assert serde.loads_typed(serde.dumps_typed(part)) == part


def test_a_declared_assistant_type_survives_a_round_trip() -> None:
    serde = build_checkpoint_serde((_DeclaredState,))
    value = _DeclaredState(label="kept")

    assert serde.loads_typed(serde.dumps_typed(value)) == value


def test_an_undeclared_type_does_not_come_back_as_itself() -> None:
    """A type on no spec is returned as its payload, never rebuilt."""
    serde = build_checkpoint_serde()

    decoded = serde.loads_typed(serde.dumps_typed(_UndeclaredState(label="lost")))

    assert not isinstance(decoded, _UndeclaredState)


def test_the_union_is_the_core_types_plus_what_the_assistants_declare() -> None:
    assert checkpoint_types((_DeclaredState,)) == (
        *CORE_CHECKPOINT_TYPES,
        _DeclaredState,
    )


def test_turn_telemetry_and_paid_by_survive_round_trip_without_serde_warnings() -> None:
    serde = build_checkpoint_serde()
    telemetry = TurnTelemetry(
        input_uncached_tokens=100,
        offered_tools_count=41,
        reasoning_effort="medium",
        paid_by=PaidBy.DEPLOYMENT,
    )
    events: list[SerdeEvent] = []
    unregister = register_serde_event_listener(events.append)
    try:
        decoded = serde.loads_typed(serde.dumps_typed(telemetry))
    finally:
        unregister()

    assert decoded == telemetry
    assert events == []
