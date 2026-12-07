from __future__ import annotations

from collections.abc import Sequence
from typing import Any, Final

from pydantic_ai.messages import ModelMessage
from pydantic_ai_harness import (
    ClearToolResults,
    SlidingWindowCompaction,
    SummarizingCompaction,
    TieredCompaction,
)
from pydantic_ai_harness.compaction import estimate_token_count

CLEARED_RESULT: Final[str] = "[Earlier tool result cleared to save room.]"
SUMMARY_INSTRUCTIONS: Final[str] = (
    "You summarize the earlier part of a conversation. Keep every fact, "
    "identifier and number the conversation still needs."
)


def is_summary_request(instructions: str | None) -> bool:
    return instructions == SUMMARY_INSTRUCTIONS


def history_tokens(messages: Sequence[ModelMessage]) -> int:
    return estimate_token_count(messages)


def context_compaction(
    *, target_tokens: int, reference_tools: frozenset[str]
) -> TieredCompaction[Any]:
    keep_tokens = target_tokens // 4
    return TieredCompaction(
        tiers=[
            ClearToolResults(exclude_tools=reference_tools, placeholder=CLEARED_RESULT),
            SummarizingCompaction(
                keep_tokens=keep_tokens, instructions=SUMMARY_INSTRUCTIONS
            ),
            SlidingWindowCompaction(keep_tokens=keep_tokens),
        ],
        target_tokens=target_tokens,
    )
