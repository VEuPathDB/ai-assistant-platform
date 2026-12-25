"""Consecutive deltas of one part, held so the log writes them as one row."""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

DELTA_FIELDS: dict[str, str] = {
    "text-delta": "delta",
    "reasoning-delta": "delta",
    "tool-input-delta": "inputTextDelta",
}
DELTA_KINDS = frozenset(DELTA_FIELDS)


def _without_delta(chunk: dict[str, Any], field_name: str) -> dict[str, Any]:
    return {field: value for field, value in chunk.items() if field != field_name}


def merged_delta(held: dict[str, Any], chunk: dict[str, Any]) -> dict[str, Any] | None:
    """The one delta that carries both texts, or None when the two do not merge.

    Two deltas merge when they share the same delta kind and every field
    except the delta text field is equal.
    """
    chunk_type = chunk.get("type")
    if not isinstance(chunk_type, str):
        return None
    field_name = DELTA_FIELDS.get(chunk_type)
    if field_name is None:
        return None
    if _without_delta(held, field_name) != _without_delta(chunk, field_name):
        return None
    return {**held, field_name: held[field_name] + chunk[field_name]}


class DeltaBatch:
    """The one delta a writer holds, and when the window that holds it ends."""

    def __init__(
        self,
        *,
        window_seconds: float,
        now: Callable[[], float] = time.monotonic,
    ) -> None:
        self.window_seconds = window_seconds
        self._now = now
        self._held: dict[str, Any] | None = None
        self._opened_at = 0.0

    @property
    def held(self) -> dict[str, Any] | None:
        return self._held

    def hold(self, chunk: dict[str, Any]) -> bool:
        """Hold a delta and open its window. Any other chunk is not held."""
        if chunk.get("type") not in DELTA_KINDS:
            return False
        self._held = chunk
        self._opened_at = self._now()
        return True

    def absorb(self, chunk: dict[str, Any]) -> bool:
        """Join the chunk to the held delta while its window is open."""
        if self._held is None:
            return False
        if self._now() - self._opened_at >= self.window_seconds:
            return False
        merged = merged_delta(self._held, chunk)
        if merged is None:
            return False
        self._held = merged
        return True

    def clear(self) -> None:
        self._held = None


__all__ = ["DELTA_KINDS", "DeltaBatch", "merged_delta"]
