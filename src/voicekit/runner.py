"""Bounded provider event loop for scripted conversations."""

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any, Protocol

from .models import Agent, Caller, End, Event, ToolCall


class ReplayError(Exception):
    """Safe to display; never include private provider or tool payloads."""


@dataclass
class Session:
    conversation_id: str = ""
    history: list[dict] = field(default_factory=list, repr=False)
    tool_reply: Any = field(default=None, repr=False)
    metrics: dict[str, float] = field(default_factory=dict)


class Driver(Protocol):
    def events(self, session: Session) -> Iterable[Event]: ...


def play(messages: list[str], driver: Driver, session: Session, invoke: Callable[[ToolCall], Any]) -> None:
    ids: set[str] = set()
    turn = 0
    ended = False
    for index, event in enumerate(driver.events(session)):
        if index >= 256 or ended:
            raise ReplayError("Unexpected event after completion or event budget exceeded")
        if isinstance(event, Caller):
            if event.index != turn or turn >= len(messages):
                raise ReplayError("Unexpected caller turn")
            session.history.append({"role": "caller", "text": messages[turn]})
            turn += 1
        elif isinstance(event, Agent):
            session.history.append({"role": "agent", "text": event.text})
        elif isinstance(event, ToolCall):
            if event.call_id in ids:
                raise ReplayError("Duplicate tool call ID")
            if len(ids) >= 16:
                raise ReplayError("Client tool budget exceeded")
            ids.add(event.call_id)
            session.tool_reply = invoke(event)
            session.history.append({"role": "tool", "text": event.name, "arguments": event.arguments})
        elif isinstance(event, End):
            ended = True
    if not ended or turn != len(messages):
        raise ReplayError("Incomplete conversation")
