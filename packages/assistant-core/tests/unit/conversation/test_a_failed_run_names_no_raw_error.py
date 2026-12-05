from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

import pytest
from pydantic_ai.exceptions import ModelHTTPError, UsageLimitExceeded

from assistant_core.conversation import vercel_adapter
from assistant_core.conversation.vercel_adapter import PhaseStreamEmitter

_RAW = "Search not found: Search not found: ExportPred. Did you mean: ['GenesByExportPrediction']?"


class _LibraryError(Exception):
    pass


async def _raising(error: Exception) -> AsyncIterator[Any]:
    raise error
    yield


async def _error_texts(error: Exception) -> list[str]:
    emitter = PhaseStreamEmitter(message_id="msg-7f3a")
    return [
        chunk.model_dump(by_alias=True, mode="json")["errorText"]
        async for chunk in emitter.chunks(_raising(error))
        if chunk.type == "error"
    ]


async def test_a_tool_exception_reads_as_a_stopped_turn_with_its_reference() -> None:
    assert await _error_texts(_LibraryError(_RAW)) == [
        "This turn stopped on an error before it could finish. Reference: msg-7f3a."
    ]


async def test_the_raw_error_goes_to_the_log_with_the_reference(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    logged: list[dict[str, Any]] = []

    def _error(event: str, **fields: Any) -> None:
        logged.append({"event": event, **fields})

    monkeypatch.setattr(vercel_adapter.logger, "error", _error)

    await _error_texts(_LibraryError(_RAW))

    assert [(e["error_msg"], e["message_id"]) for e in logged] == [(_RAW, "msg-7f3a")]


async def test_a_run_error_keeps_its_own_words() -> None:
    errors = [
        ModelHTTPError(status_code=503, model_name="gpt-6-luna", body=None),
        UsageLimitExceeded("The next request would exceed the request_limit of 3"),
    ]

    assert [await _error_texts(e) for e in errors] == [[str(e)] for e in errors]
