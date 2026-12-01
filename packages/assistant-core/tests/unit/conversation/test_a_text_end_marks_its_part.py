"""A text-end's providerMetadata reaches the reduced part, as the AI SDK copies it."""

from __future__ import annotations

from typing import Any

from assistant_core.conversation.ui_message_reducer import reduce_chunks

_MARK = {"host": {"withdrawn": True}}


def _parts(*chunks: dict[str, Any]) -> list[dict[str, Any]]:
    message = reduce_chunks(
        [{"type": "start", "messageId": "m1"}, *chunks],
        default_message_id="m1",
    )
    return message["parts"]


def test_the_end_s_metadata_is_set_on_the_text_part() -> None:
    parts = _parts(
        {"type": "text-start", "id": "t1"},
        {"type": "text-delta", "id": "t1", "delta": "draft"},
        {"type": "text-end", "id": "t1", "providerMetadata": _MARK},
    )

    assert parts == [
        {"type": "text", "text": "draft", "providerMetadata": _MARK, "state": "done"},
    ]


def test_an_end_without_metadata_keeps_what_the_part_carries() -> None:
    earlier = {"host": {"source": "start"}}
    parts = _parts(
        {"type": "text-start", "id": "t1", "providerMetadata": earlier},
        {"type": "text-delta", "id": "t1", "delta": "kept"},
        {"type": "text-end", "id": "t1"},
    )

    assert parts[0]["providerMetadata"] == earlier


def test_a_reasoning_end_s_metadata_is_set_on_its_part() -> None:
    parts = _parts(
        {"type": "reasoning-start", "id": "r1"},
        {"type": "reasoning-delta", "id": "r1", "delta": "why"},
        {"type": "reasoning-end", "id": "r1", "providerMetadata": _MARK},
    )

    assert parts[0]["providerMetadata"] == _MARK
