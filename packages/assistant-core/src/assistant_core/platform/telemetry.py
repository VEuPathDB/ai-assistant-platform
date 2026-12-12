"""Turn usage breakdown persisted on assistant message metadata."""

from __future__ import annotations

from pydantic import ConfigDict

from assistant_core.platform.pydantic_base import CamelModel
from assistant_core.platform.types import PaidBy, ReasoningEffort


class TurnTelemetry(CamelModel):
    """Optional token, cost-payer, and tool-surface metrics for one turn."""

    model_config = ConfigDict(extra="ignore")

    input_uncached_tokens: int | None = None
    cache_read_tokens: int | None = None
    cache_write_tokens: int | None = None
    output_visible_tokens: int | None = None
    output_reasoning_tokens: int | None = None
    embedding_tokens: int | None = None
    requests: int | None = None
    tool_calls: int | None = None
    tool_retries: int | None = None
    offered_tools_count: int | None = None
    offered_tools_chars: int | None = None
    model_id: str | None = None
    reasoning_effort: ReasoningEffort | None = None
    paid_by: PaidBy | None = None
    wall_seconds: float | None = None
    top_tool_payload_chars: dict[str, int] | None = None
