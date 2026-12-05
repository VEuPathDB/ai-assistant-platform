from __future__ import annotations

from collections.abc import AsyncGenerator, Callable
from dataclasses import dataclass, field
from uuid import UUID, uuid4

import pytest

from assistant_core.conversation import event_stream

type _Frames = Callable[[UUID, int, object], AsyncGenerator[str]]


@dataclass
class _Closes:
    reasons: list[str] = field(default_factory=list)

    def subscription(self, *, resumed: bool) -> _Closes:
        del resumed
        return self

    def close(self, *, reason: str) -> None:
        self.reasons.append(reason)


def _frames_of(*frames: str) -> _Frames:
    async def _frames(
        conversation_id: UUID, after: int, subscription: object
    ) -> AsyncGenerator[str]:
        del conversation_id, after, subscription
        for frame in frames:
            yield frame

    return _frames


async def _closed_with(monkeypatch: pytest.MonkeyPatch, *frames: str) -> list[str]:
    closes = _Closes()
    monkeypatch.setattr(event_stream, "SseSubscription", closes.subscription)
    monkeypatch.setattr(event_stream, "_frames", _frames_of(*frames))
    async for _ in event_stream.iter_sse(conversation_id=uuid4(), after=0):
        pass
    return closes.reasons


async def test_a_tail_that_served_the_done_ends_with_its_turn(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reasons = await _closed_with(
        monkeypatch, 'id: 1\ndata: {"type":"start"}\n\n', "id: 2\ndata: [DONE]\n\n"
    )

    assert reasons == ["turn-end"]


async def test_a_tail_that_ends_without_a_done_says_its_thread_is_gone(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reasons = await _closed_with(monkeypatch, 'id: 1\ndata: {"type":"start"}\n\n')

    assert reasons == ["thread-gone"]
