"""A fake model for tests: it plays a script instead of thinking.

Each step is what "the model" answers on one request: a tool call, a list of
tool calls made at once, or a final text. The fake also records what it was
shown, so a test can check what reached the model.
"""

import asyncio
import json
from dataclasses import dataclass, field

from pydantic_ai.messages import ModelMessage, ModelResponse, TextPart, ToolCallPart, UserPromptPart
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, FunctionModel


@dataclass
class Script:
    steps: list[ToolCallPart | list[ToolCallPart] | str]
    tool_names_seen: set[str] = field(default_factory=set)
    tool_schemas_seen: dict[str, dict] = field(default_factory=dict)  # each tool's parameters, as the model sees them
    tool_descriptions_seen: dict[str, str] = field(default_factory=dict)
    user_texts_seen: list[list[str]] = field(default_factory=list)  # one list per model request
    instructions_seen: list[str | None] = field(default_factory=list)
    messages_seen: list[list[ModelMessage]] = field(default_factory=list)  # everything shown, per request
    _next: int = 0

    def _answer(self, messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        self.tool_names_seen |= {t.name for t in info.function_tools}
        self.tool_schemas_seen |= {t.name: t.parameters_json_schema for t in info.function_tools}
        self.tool_descriptions_seen |= {t.name: t.description or "" for t in info.function_tools}
        self.instructions_seen.append(info.instructions)
        self.messages_seen.append(list(messages))
        self.user_texts_seen.append([
            p.content for m in messages for p in m.parts
            if isinstance(p, UserPromptPart) and isinstance(p.content, str)
        ])
        step = self.steps[min(self._next, len(self.steps) - 1)]
        self._next += 1
        return ModelResponse(parts=step if isinstance(step, list) else [TextPart(step) if isinstance(step, str) else step])

    async def _stream(self, messages: list[ModelMessage], info: AgentInfo):
        for index, part in enumerate(self._answer(messages, info).parts):
            if isinstance(part, TextPart):
                yield part.content
            else:
                yield {index: DeltaToolCall(name=part.tool_name, json_args=json.dumps(part.args))}

    @property
    def model(self) -> FunctionModel:
        return FunctionModel(self._answer, stream_function=self._stream)


def scripted(*steps: ToolCallPart | list[ToolCallPart] | str) -> Script:
    return Script(list(steps))


def broken_model() -> FunctionModel:
    """A model whose provider fails on every request."""

    def broken(messages, info):
        raise RuntimeError("provider exploded")

    async def broken_stream(messages, info):
        raise RuntimeError("provider exploded")
        yield ""

    return FunctionModel(broken, stream_function=broken_stream)


def slow_model(seconds: float, reply: str) -> FunctionModel:
    """A model whose first request hangs for `seconds`; every request after it answers `reply` at once."""
    requests = []

    async def answer(messages, info):
        requests.append(messages)
        if len(requests) == 1:
            await asyncio.sleep(seconds)
        return ModelResponse(parts=[TextPart(reply)])

    async def stream(messages, info):
        yield (await answer(messages, info)).parts[0].content

    return FunctionModel(answer, stream_function=stream)
