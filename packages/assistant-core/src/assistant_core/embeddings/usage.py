from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass


@dataclass(frozen=True)
class EmbeddingUsage:
    model: str
    input_tokens: int


type EmbeddingUsageReporter = Callable[[EmbeddingUsage], None]


@dataclass
class _Installed:
    reporter: EmbeddingUsageReporter | None = None


_installed = _Installed()


def use_embedding_usage_reporter(reporter: EmbeddingUsageReporter | None) -> None:
    _installed.reporter = reporter


def report_embedding_usage(usage: EmbeddingUsage) -> None:
    if _installed.reporter is not None:
        _installed.reporter(usage)
