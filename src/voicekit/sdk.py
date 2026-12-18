"""Drive a synchronous Python agent with tool spies, without loading a project."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from functools import wraps
from inspect import isawaitable, iscoroutine
from typing import Any

from pydantic import TypeAdapter

from .models import Conversation, Name, Observation, ToolCall
from .runner import MAX_EVENTS, HostedAgent, ReplayError, Session, play

Handler = Callable[..., Any]
Agent = Callable[[str, Mapping[str, Handler]], str | Observation | None]
_conversation = TypeAdapter(Conversation)
_name = TypeAdapter(Name)


@dataclass(frozen=True)
class AgentResult:
    """Observed tool names in call order, including repeats, and the final turn's outcome."""

    tool_calls: tuple[str, ...]
    outcome: str | None = field(repr=False)
    effects: dict[str, int] = field(default_factory=dict)
    replies: tuple[str, ...] = field(default=(), repr=False)
    conversation_id: str | None = field(default=None, repr=False)

    def tool_called(self, name: str) -> bool:
        return name in self.tool_calls

    def tool_not_called(self, name: str) -> bool:
        return not self.tool_called(name)


def _synchronous(value: Any) -> Any:
    if isawaitable(value):
        if iscoroutine(value):
            value.close()
        raise TypeError("test_agent requires synchronous agent and tool callbacks")
    return value


def test_agent(
    agent: Agent | HostedAgent,
    conversation: list[str],
    tools: Mapping[str, Handler] | None = None,
    *,
    observe: Callable[[], Observation] | None = None,
) -> AgentResult:
    """Call a Python callback or drive a hosted conversation with local client tools.

    Supply trusted local functions or mocks. Only calls through the supplied mapping are
    observed. Exceptions propagate to the test. Hosted runs send inputs and tool results
    to the provider. Only the application, not generated speech, can attest to an outcome.
    """
    messages = _conversation.validate_python(conversation, strict=True)
    calls: list[str] = []

    def spy(name: str, handler: Handler) -> Handler:
        _name.validate_python(name, strict=True)
        if not callable(handler):
            raise TypeError(f"Tool {name} must be callable")

        @wraps(handler)
        def invoke(*args, **kwargs):
            if len(calls) + len(messages) >= MAX_EVENTS:
                raise ValueError("Conversation exceeds the event limit")
            calls.append(name)
            return _synchronous(handler(*args, **kwargs))

        return invoke

    bindings = {name: spy(name, fn) for name, fn in (tools or {}).items()}
    answer = None
    replies = ()
    conversation_id = None
    if isinstance(agent, HostedAgent):
        session = Session()

        def dispatch(call: ToolCall) -> Any:
            if call.name not in bindings:
                raise ReplayError(f"Unbound client tool: {call.name}")
            return bindings[call.name](**call.arguments)

        with agent.open(messages, session) as driver:
            play(messages, driver, session, dispatch)
        replies = tuple(event["text"] for event in session.history if event.get("role") == "agent")
        conversation_id = session.conversation_id
    else:
        for message in messages:
            answer = _synchronous(agent(message, bindings))
            if answer is not None and not isinstance(answer, str | Observation):
                raise TypeError("Agent must return a string, Observation, or None")
    if observe is not None:
        answer = Observation.model_validate(_synchronous(observe()))
    if isinstance(answer, Observation):
        return AgentResult(tuple(calls), answer.outcome, answer.effects.copy(), replies, conversation_id)
    return AgentResult(tuple(calls), answer, replies=replies, conversation_id=conversation_id)


# pytest also collects functions imported into a test module under a test_* name.
test_agent.__test__ = False
