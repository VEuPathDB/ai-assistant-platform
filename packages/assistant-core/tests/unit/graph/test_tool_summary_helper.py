"""``with_summary`` puts a call's action and result onto that call's metadata."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

import pytest
from pydantic import BaseModel
from pydantic_ai import Agent, RunContext
from pydantic_ai.messages import (
    ModelMessage,
    ModelResponse,
    TextPart,
    ToolCallPart,
    ToolReturn,
    ToolReturnPart,
)
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, FunctionModel
from pydantic_ai.ui.vercel_ai.response_types import DataChunk
from pydantic_ai.usage import RunUsage

from assistant_core.graph.stream_events import (
    TOOL_SUMMARY_LIMIT,
    ToolSummaryPayload,
)
from assistant_core.graph.tool_summary import (
    count_noun,
    pluralize,
    truncate_summary,
    with_summary,
)


class _Value(BaseModel):
    total: int


def _stub_model() -> FunctionModel:
    def _fn(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        del messages, info
        return ModelResponse(parts=[TextPart(content="ok")])

    async def _stream(
        messages: list[ModelMessage],
        info: AgentInfo,
    ) -> AsyncIterator[str | dict[int, DeltaToolCall]]:
        del messages, info
        yield "ok"

    return FunctionModel(_fn, stream_function=_stream, model_name="test")


def _ctx(tool_call_id: str | None = "call_a1") -> RunContext[None]:
    return RunContext(
        deps=None,
        model=_stub_model(),
        usage=RunUsage(),
        tool_call_id=tool_call_id,
    )


def _summaries(metadata: Any) -> list[DataChunk]:
    return [
        chunk
        for chunk in metadata
        if isinstance(chunk, DataChunk) and chunk.type == "data-tool-summary"
    ]


def test_summary_chunk_names_the_call() -> None:
    value = _Value(total=3)
    returned = with_summary(
        value, action="Searched studies for heat shock", result="3 studies", ctx=_ctx()
    )

    assert returned.return_value is value
    chunks = _summaries(returned.metadata)
    assert len(chunks) == 1
    assert chunks[0].data == {
        "toolCallId": "call_a1",
        "action": "Searched studies for heat shock",
        "result": "3 studies",
        "status": "ok",
    }


def test_a_call_with_no_result_sends_its_action_alone() -> None:
    returned = with_summary(_Value(total=1), action="Opened the study", ctx=_ctx())

    assert _summaries(returned.metadata)[0].data == {
        "toolCallId": "call_a1",
        "action": "Opened the study",
        "status": "ok",
    }


def test_a_result_that_normalizes_to_nothing_is_no_result() -> None:
    returned = with_summary(
        _Value(total=1), action="Opened the study", result=" ... ", ctx=_ctx()
    )

    assert "result" not in _summaries(returned.metadata)[0].data


def test_status_travels() -> None:
    returned = with_summary(
        _Value(total=0),
        action="Searched studies for heat shock",
        result="No study",
        ctx=_ctx(),
        status="empty",
    )
    assert _summaries(returned.metadata)[0].data["status"] == "empty"


def test_failed_status_travels() -> None:
    returned = with_summary(
        _Value(total=0),
        action="Read the options of missing_param",
        result="Unknown parameter missing_param",
        ctx=_ctx(),
        status="failed",
    )
    assert _summaries(returned.metadata)[0].data["status"] == "failed"


def test_extra_chunks_come_before_the_summary() -> None:
    figure = DataChunk(type="data-eda.viz", data={})
    returned = with_summary(
        _Value(total=1),
        action="Filtered samples",
        result="6 of 12 Sample",
        ctx=_ctx(),
        extra=[figure],
    )
    assert returned.metadata[0] is figure
    assert returned.metadata[-1].type == "data-tool-summary"


def test_no_call_id_drops_the_summary_and_keeps_the_extras() -> None:
    figure = DataChunk(type="data-eda.viz", data={})
    returned = with_summary(
        _Value(total=1),
        action="Filtered samples",
        result="6 of 12 Sample",
        ctx=_ctx(tool_call_id=None),
        extra=[figure],
    )
    assert returned.metadata == [figure]
    assert _summaries(returned.metadata) == []


@pytest.mark.parametrize(
    "raw",
    [
        "Heat shock response in sensitive mutants " * 6,
        "Plasmodium falciparum \u03b1-tubulin, Smith\u2019s isolate",
        "first line\nsecond line\n",
        "The subset selects six samples.",
        "  spaced   out  ",
    ],
)
def test_a_line_from_outside_text_is_always_a_valid_summary(raw: str) -> None:
    """A study title never turns a tool call into a validation error."""
    value = _Value(total=1)
    returned = with_summary(value, action=raw, result=raw, ctx=_ctx())

    assert returned.return_value is value
    data = _summaries(returned.metadata)[0].data
    assert isinstance(data["action"], str)
    assert isinstance(data["result"], str)
    ToolSummaryPayload(
        tool_call_id="call_a1", action=data["action"], result=data["result"]
    )


def test_an_action_that_normalizes_to_nothing_emits_no_chunk() -> None:
    figure = DataChunk(type="data-eda.viz", data={})
    for raw in ("   ", "...", "\n\n", "\u00a0", "\u2603"):
        returned = with_summary(
            _Value(total=1), action=raw, result="3 studies", ctx=_ctx(), extra=[figure]
        )
        assert _summaries(returned.metadata) == [], raw
        assert returned.metadata == [figure]


def test_truncate_cuts_on_a_word_boundary_and_marks_the_cut() -> None:
    text = "the quick brown fox " * 20
    cut = truncate_summary(text)
    assert len(cut) <= TOOL_SUMMARY_LIMIT
    assert cut.endswith("brown...")
    assert "  " not in cut


def test_a_cut_reason_ends_on_a_whole_word_and_a_mark() -> None:
    reason = (
        "Verify the updated version and the original organism, fungal exclusion, "
        "and signal peptide steps"
    )
    assert truncate_summary(reason, limit=80) == (
        "Verify the updated version and the original organism, fungal exclusion, and..."
    )


def test_a_text_within_the_limit_carries_no_mark() -> None:
    assert truncate_summary("Signal peptide AND no fungal ortholog", limit=80) == (
        "Signal peptide AND no fungal ortholog"
    )


def test_truncate_collapses_newlines() -> None:
    assert truncate_summary("first\nsecond") == "first second"


def test_truncate_drops_a_trailing_period() -> None:
    assert truncate_summary("I should read the search first.") == (
        "I should read the search first"
    )


def test_truncate_folds_text_to_ascii() -> None:
    assert truncate_summary("P. falciparum \u2014 alpha\u2010tubulin caf\u00e9") == (
        "P. falciparum - alpha-tubulin cafe"
    )


def test_truncate_preserves_smart_apostrophes_quotes_and_dashes() -> None:
    assert (
        truncate_summary(
            "I\u2019m checking whether I\u2019ll find \u201csecretory\u201d genes"
        )
        == "I'm checking whether I'll find \"secretory\" genes"
    )
    assert (
        truncate_summary(
            "alpha\u2013beta \u2014 don\u2019t skip \u2018signal\u2019\u00a0peptides"
        )
        == "alpha-beta - don't skip 'signal' peptides"
    )
    assert truncate_summary("wait\u2026 next step") == "wait... next step"


def test_every_truncated_line_is_a_valid_summary() -> None:
    """Whatever a site or a user wrote, the line the chunk carries is legal."""
    for raw in (
        "x" * 400,
        "ends with a period.",
        "two\nlines and a curly \u2019quote\u2019",
        "\u03b1-tubulin \u2014 heat shock",
    ):
        with_summary(
            _Value(total=1),
            action=truncate_summary(raw),
            result=truncate_summary(raw),
            ctx=_ctx(),
        )


async def _plain(ctx: RunContext[None]) -> _Value:
    """Return the value with no summary."""
    del ctx
    return _Value(total=3)


async def _summarized(ctx: RunContext[None]) -> ToolReturn[_Value]:
    """Return the same value with a summary beside it."""
    return with_summary(
        _Value(total=3),
        action="Searched studies for heat shock",
        result="3 studies",
        ctx=ctx,
    )


@pytest.mark.asyncio
async def test_the_model_reads_the_same_tool_return() -> None:
    """A summarized tool writes the same ``content`` into the history."""

    def _call_then_answer(
        messages: list[ModelMessage], info: AgentInfo
    ) -> ModelResponse:
        del info
        called = any(
            isinstance(part, ToolReturnPart)
            for message in messages
            for part in message.parts
        )
        if called:
            return ModelResponse(parts=[TextPart(content="done")])
        return ModelResponse(
            parts=[
                ToolCallPart(tool_name="_plain", args={}, tool_call_id="p1"),
                ToolCallPart(tool_name="_summarized", args={}, tool_call_id="s1"),
            ],
        )

    agent: Agent[None, str] = Agent(
        FunctionModel(_call_then_answer, model_name="test"),
        output_type=str,
        tools=[_plain, _summarized],
    )
    result = await agent.run("go")
    returns = {
        part.tool_call_id: part
        for message in result.all_messages()
        for part in message.parts
        if isinstance(part, ToolReturnPart)
    }
    assert returns["p1"].content == returns["s1"].content


def test_pluralize_handles_consonant_y_vowel_y_and_sibilants() -> None:
    assert pluralize("") == ""
    assert pluralize("memory") == "memories"
    assert pluralize("strategy") == "strategies"
    assert pluralize("study") == "studies"
    assert pluralize("entity") == "entities"
    assert pluralize("pathway") == "pathways"
    assert pluralize("day") == "days"
    assert pluralize("search") == "searches"
    assert pluralize("match") == "matches"
    assert pluralize("box") == "boxes"
    assert pluralize("class") == "classes"
    assert pluralize("buzz") == "buzzes"
    assert pluralize("dish") == "dishes"
    assert pluralize("gene") == "genes"


def test_count_noun_formats_counts_plurals_and_overrides() -> None:
    assert count_noun(0, "memory") == "0 memories"
    assert count_noun(1, "memory") == "1 memory"
    assert count_noun(2, "memory") == "2 memories"
    assert count_noun(0, "search") == "0 searches"
    assert count_noun(1, "search") == "1 search"
    assert count_noun(2, "search") == "2 searches"
    assert count_noun(2, "pathway") == "2 pathways"
    assert count_noun(1200, "gene") == "1,200 genes"
    assert count_noun(1, "spectrum", "spectra") == "1 spectrum"
    assert count_noun(2, "spectrum", "spectra") == "2 spectra"
