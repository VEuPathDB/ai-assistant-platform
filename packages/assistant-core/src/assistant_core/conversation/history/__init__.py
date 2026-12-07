"""Message-history processors and the compaction an agent runs over its own run history."""

from assistant_core.conversation.history.context import (
    CLEARED_RESULT,
    context_compaction,
    history_tokens,
    is_summary_request,
)
from assistant_core.conversation.history.pairing import pair_orphans

HISTORY_PROCESSORS = (pair_orphans,)

__all__ = [
    "CLEARED_RESULT",
    "HISTORY_PROCESSORS",
    "context_compaction",
    "history_tokens",
    "is_summary_request",
    "pair_orphans",
]
