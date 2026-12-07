from __future__ import annotations

from typing import Any, Final

from pydantic_ai_harness import (
    ClearToolResults,
    SlidingWindowCompaction,
    SummarizingCompaction,
    TieredCompaction,
)

CLEARED_RESULT: Final[str] = (
    "[This tool result was cleared to save room. Call the tool again to read it.]"
)


def context_compaction(
    *, target_tokens: int, reference_tools: frozenset[str]
) -> TieredCompaction[Any]:
    keep_tokens = target_tokens // 4
    return TieredCompaction(
        tiers=[
            ClearToolResults(exclude_tools=reference_tools, placeholder=CLEARED_RESULT),
            SummarizingCompaction(keep_tokens=keep_tokens),
            SlidingWindowCompaction(keep_tokens=keep_tokens),
        ],
        target_tokens=target_tokens,
    )
