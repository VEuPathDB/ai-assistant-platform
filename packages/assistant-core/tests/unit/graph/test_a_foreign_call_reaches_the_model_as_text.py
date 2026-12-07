from __future__ import annotations

from dataclasses import dataclass, field

from pydantic import BaseModel
from pydantic_ai import Agent
from pydantic_ai.messages import (
    ModelMessage,
    ModelRequest,
    ModelResponse,
    TextPart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.models.function import AgentInfo, FunctionModel

from assistant_core.graph.thread_history import ForeignCallsAsText


class _Count(BaseModel):
    genes: int


def count_genes(search_name: str) -> int:
    return len(search_name)


def _exchange(call: ToolCallPart, answer: str) -> list[ModelMessage]:
    return [
        ModelResponse(parts=[call]),
        ModelRequest(
            parts=[
                ToolReturnPart(
                    tool_name=call.tool_name,
                    content=answer,
                    tool_call_id=call.tool_call_id,
                )
            ]
        ),
    ]


def _history() -> list[ModelMessage]:
    return [
        ModelRequest(parts=[UserPromptPart(content="Count the kinases")]),
        *_exchange(ToolCallPart("propose_readings", {"plan": "kinases"}, "p1"), "1"),
        *_exchange(ToolCallPart("count_genes", {"search_name": "Kin"}, "c1"), "3"),
        *_exchange(ToolCallPart("final_result", {"genes": 3}, "f1"), "Final result"),
        ModelResponse(parts=[TextPart(content="3 genes.")]),
    ]


@dataclass
class _Sent:
    requests: list[list[ModelMessage]] = field(default_factory=list)

    def answer(self, messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        del info
        self.requests.append(list(messages))
        return ModelResponse(parts=[ToolCallPart("final_result", {"genes": 3})])


def _calls(messages: list[ModelMessage]) -> list[str]:
    return [
        part.tool_name
        for message in messages
        if isinstance(message, ModelResponse)
        for part in message.parts
        if isinstance(part, ToolCallPart)
    ]


async def test_only_a_call_to_a_tool_the_agent_lacks_is_sent_as_text() -> None:
    sent = _Sent()
    agent = Agent(FunctionModel(sent.answer), output_type=_Count, tools=[count_genes])

    result = await agent.run(
        "And the phosphatases?",
        message_history=_history(),
        capabilities=[ForeignCallsAsText()],
    )

    [request] = sent.requests
    assert _calls(request[:-1]) == ["count_genes", "final_result"]
    assert "Called propose_readings with" in str(request)
    assert _calls(result.all_messages()[: len(_history())]) == [
        "propose_readings",
        "count_genes",
        "final_result",
    ]
