"""What a tool says it did and returned, carried on its return metadata."""

from __future__ import annotations

import unicodedata
from collections.abc import Sequence
from typing import Any

from pydantic_ai.messages import ToolReturn
from pydantic_ai.tools import RunContext
from pydantic_ai.ui.vercel_ai.response_types import BaseChunk

from assistant_core.graph.stream_events import (
    CUT_MARK,
    TOOL_SUMMARY_LIMIT,
    ToolSummaryStatus,
    tool_summary_event,
)

_ASCII_PUNCTUATION = str.maketrans(
    {
        "\u2018": "'",
        "\u2019": "'",
        "\u201a": "'",
        "\u201b": "'",
        "\u2032": "'",
        "\u201c": '"',
        "\u201d": '"',
        "\u201e": '"',
        "\u201f": '"',
        "\u2033": '"',
        "\u2010": "-",
        "\u2011": "-",
        "\u2012": "-",
        "\u2013": "-",
        "\u2014": "-",
        "\u2015": "-",
        "\u2212": "-",
        "\u2026": "...",
        "\u00a0": " ",
    }
)


def truncate_summary(text: str, *, limit: int = TOOL_SUMMARY_LIMIT) -> str:
    """One summary line from text a user or a site wrote.

    The line is plain ASCII on one line, at most ``limit`` characters, cut on
    a word boundary and marked with three periods, and it carries no other
    trailing period. A summary chunk
    refuses anything else, so every echo of outside text passes through here.
    """
    translated = text.translate(_ASCII_PUNCTUATION)
    folded = (
        unicodedata.normalize("NFKD", translated).encode("ascii", "ignore").decode()
    )
    flat = " ".join(folded.split()).rstrip(". ")
    if len(flat) <= limit:
        return flat
    cut = flat[: limit - len(CUT_MARK) + 1]
    boundary = cut.rfind(" ")
    kept = cut[:boundary] if boundary > 0 else cut[: limit - len(CUT_MARK)]
    return kept.rstrip(" .,;:") + CUT_MARK


def pluralize(noun: str) -> str:
    """Return the English plural form of ``noun`` using regular orthography."""
    if not noun:
        return ""
    lower = noun.lower()
    if len(noun) > 1 and lower.endswith("y") and lower[-2] not in "aeiou":
        return f"{noun[:-1]}ies"
    if lower.endswith(("s", "x", "z", "ch", "sh")):
        return f"{noun}es"
    return f"{noun}s"


def count_noun(count: int, noun: str, plural: str | None = None) -> str:
    """A count with its noun in the number the count needs."""
    return (
        f"{count:,} {noun}" if count == 1 else f"{count:,} {plural or pluralize(noun)}"
    )


def summary_chunks(
    tool_call_id: str | None,
    *,
    action: str,
    result: str | None = None,
    status: ToolSummaryStatus = "ok",
) -> list[BaseChunk]:
    """The summary chunk for one call, or nothing when there is none to send.

    Both fields are normalized here, so a study title in Greek or a description
    over the limit never turns a tool call into a validation error. A summary
    that names no call is unreducible, and one whose action normalizes to
    nothing says nothing; both are dropped. A result that normalizes to nothing
    is no result.
    """
    said = truncate_summary(action)
    returned = truncate_summary(result) if result is not None else ""
    if tool_call_id is None or not said:
        return []
    return [
        tool_summary_event(
            tool_call_id=tool_call_id,
            action=said,
            result=returned or None,
            status=status,
        ),
    ]


def with_summary[T](
    value: T,
    *,
    action: str,
    result: str | None = None,
    ctx: RunContext[Any],
    status: ToolSummaryStatus = "ok",
    extra: Sequence[BaseChunk] = (),
) -> ToolReturn[T]:
    """Return a tool's value with its action, its result and any other chunks."""
    chunks: list[BaseChunk] = [
        *extra,
        *summary_chunks(ctx.tool_call_id, action=action, result=result, status=status),
    ]
    return ToolReturn(return_value=value, metadata=chunks)
