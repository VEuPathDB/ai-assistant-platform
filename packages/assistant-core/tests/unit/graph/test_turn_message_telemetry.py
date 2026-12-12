"""Metadata round-trip tests for legacy and enriched turn usage breakdowns."""

from __future__ import annotations

from decimal import Decimal
from uuid import uuid4

from assistant_core.graph.turn_message import _build_metadata
from assistant_core.graph.turn_state import TurnState
from assistant_core.persistence.repositories._message_metadata import MessageMetadata
from assistant_core.platform.telemetry import TurnTelemetry
from assistant_core.platform.types import PaidBy
from assistant_core.spec import TurnStart


def test_legacy_minimal_usage_metadata_parses_with_optional_breakdown_unset() -> None:
    meta = MessageMetadata.model_validate(
        {
            "traceId": "trace-1",
            "siteId": "plasmodb",
            "mode": "auto",
            "usage": {"totalTokens": 120, "costUsd": "0.0125"},
        }
    )

    assert meta.usage is not None
    assert meta.usage.total_tokens == 120
    assert meta.usage.cost_decimal() == Decimal("0.0125")
    assert meta.usage.input_uncached_tokens is None
    assert meta.usage.cache_read_tokens is None
    assert meta.usage.model_id is None
    assert meta.usage.paid_by is None


def test_turn_telemetry_serializes_in_message_metadata_and_resets_on_turn_start() -> (
    None
):
    telemetry = TurnTelemetry(
        input_uncached_tokens=300,
        cache_read_tokens=900,
        cache_write_tokens=100,
        output_visible_tokens=150,
        output_reasoning_tokens=50,
        embedding_tokens=40,
        requests=3,
        tool_calls=5,
        tool_retries=1,
        offered_tools_count=26,
        offered_tools_chars=18400,
        model_id="openai:gpt-5.4",
        reasoning_effort="medium",
        paid_by=PaidBy.DEPLOYMENT,
        wall_seconds=4.25,
        top_tool_payload_chars={"probe_search": 4200, "get_search_overview": 3100},
    )
    state = TurnState(
        conversation_id=uuid4(),
        user_id=uuid4(),
        site_id="plasmodb",
        mode="build",
        turn_trace_id="trace-2",
        turn_total_tokens=1540,
        turn_total_cost_usd=Decimal("0.0456"),
        turn_telemetry=telemetry,
    )

    dumped = _build_metadata(
        state=state,
        total_tokens=state.turn_total_tokens,
        cost_usd=state.turn_total_cost_usd,
    )
    assert dumped["usage"]["inputUncachedTokens"] == 300
    assert dumped["usage"]["cacheReadTokens"] == 900
    assert dumped["usage"]["topToolPayloadChars"] == {
        "probe_search": 4200,
        "get_search_overview": 3100,
    }

    parsed = MessageMetadata.model_validate(dumped)
    assert parsed.usage is not None
    assert parsed.usage.total_tokens == 1540
    assert parsed.usage.cost_decimal() == Decimal("0.0456")
    assert parsed.usage.output_reasoning_tokens == 50
    assert parsed.usage.offered_tools_count == 26
    assert parsed.usage.offered_tools_chars == 18400
    assert parsed.usage.paid_by is PaidBy.DEPLOYMENT
    assert parsed.usage.model_id == "openai:gpt-5.4"

    reset = TurnStart(
        conversation_id=uuid4(),
        user_id=uuid4(),
        site_id="plasmodb",
        mode="auto",
        turn_message_id=uuid4(),
        turn_start_event_id=1,
        is_resume=True,
    ).state_kwargs()
    assert reset["turn_telemetry"] is None
