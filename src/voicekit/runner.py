"""The in-process conversation engine, shared by replay and hosted drivers."""

from __future__ import annotations

import hashlib
import json
import re
from abc import ABC, abstractmethod
from collections.abc import Callable, Iterable
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal, Protocol
from uuid import uuid4

from pydantic import BaseModel, TypeAdapter, ValidationError

from .models import Agent, Caller, Check, End, Event, Observation, Report, Scenario, ToolCall, ToolResult

MAX_EVENTS = 256


@dataclass
class Session:
    conversation_id: str = field(default_factory=lambda: uuid4().hex)
    now: datetime = datetime(2030, 1, 1, 12, tzinfo=UTC)
    history: list[dict] = field(default_factory=list, repr=False)
    scenario_id: str = ""
    tool_reply: Any = field(default=None, repr=False)


@dataclass(frozen=True)
class Tool:
    request: type[BaseModel]
    invoke: Callable[[BaseModel], ToolResult]
    inject: dict[str, Literal["conversation_id", "history", "now"]] = field(default_factory=dict)

    def execute(self, call: ToolCall, session: Session) -> ToolResult:
        if self.inject.keys() & call.arguments.keys() or call.arguments.keys() - self.request.model_fields.keys():
            raise ReplayError(f"Invalid arguments for {call.name}")
        context = {key: getattr(session, source) for key, source in self.inject.items()}
        try:
            request = self.request.model_validate({**call.arguments, **context}, strict=True)
        except ValidationError:
            raise ReplayError(f"Invalid arguments for {call.name}") from None
        return ToolResult.model_validate(self.invoke(request))


@dataclass
class Target:
    """One rendered configuration and its bindings, all sharing fresh fixture state."""

    prompt: str
    tools: dict[str, Tool]
    complete: Callable[[Session], None]
    observe: Callable[[], Observation]

    def fingerprint(self) -> str:
        if not self.prompt.strip() or re.search(r"\{\{.*?\}\}|\$\{.*?\}", self.prompt):
            raise ReplayError("Empty prompt or unresolved template variable")
        definitions = {}
        for name, tool in self.tools.items():
            if (
                not callable(tool.invoke)
                or tool.inject.keys() - tool.request.model_fields.keys()
                or set(tool.inject.values()) - {"conversation_id", "history", "now"}
            ):
                raise ReplayError("Invalid tool binding")
            definitions[name] = {"schema": tool.request.model_json_schema(), "inject": tool.inject}
        config = json.dumps({"prompt": self.prompt, "tools": definitions}, sort_keys=True)
        return hashlib.sha256(config.encode()).hexdigest()


class Driver(Protocol):
    def events(self, session: Session) -> Iterable[Event]: ...


class HostedAgent(ABC):
    """Set session.conversation_id before binding local tools.

    After yielding a ToolCall, a driver may read session.tool_reply when iteration resumes.
    """

    @abstractmethod
    def open(self, messages: list[str], session: Session) -> AbstractContextManager[Driver]: ...


@dataclass(frozen=True)
class Replay:
    steps: list[Event]

    @classmethod
    def from_json(cls, raw: bytes) -> Replay:
        return cls(TypeAdapter(list[Event]).validate_json(raw, strict=True))

    def events(self, session: Session) -> Iterable[Event]:
        return self.steps


class ReplayError(Exception):
    """Internal diagnostics must not contain prompt, arguments, or response data."""


def play(
    messages: list[str], driver: Driver, session: Session, invoke: Callable[[ToolCall], Any]
) -> tuple[list[tuple[int, str, str]], int]:
    results = []
    ids = set()
    turn = 0
    end = None
    for index, event in enumerate(driver.events(session)):
        if index >= MAX_EVENTS or end is not None:
            raise ReplayError("Conversation exceeds the event limit or continues after end")
        if isinstance(event, Caller):
            if event.index != turn or turn >= len(messages):
                raise ReplayError("Caller turns must be consumed once, in order")
            session.history.append({"role": "caller", "text": messages[turn]})
            turn += 1
        elif isinstance(event, Agent):
            session.history.append({"role": "agent", "text": event.text})
        elif isinstance(event, ToolCall):
            if event.call_id in ids:
                raise ReplayError("Duplicate tool call ID")
            ids.add(event.call_id)
            result = invoke(event)
            if isinstance(result, ToolResult):
                results.append((turn, event.name, result.status))
                result = result.model_dump()
                payload = result
            else:
                payload = {"value": result}
            session.tool_reply = result
            session.history.append(event.model_dump())
            session.history.append({**payload, "type": "tool_result", "call_id": event.call_id})
        elif isinstance(event, End):
            end = event
        else:
            raise ReplayError("Unsupported driver event")
    if not end or turn != len(messages):
        raise ReplayError("Missing caller turn or completion event")
    return results, end.deliveries


def _checks(
    scenario: Scenario, results: list[tuple[int, str, str]], state: Observation, session: Session
) -> list[Check]:
    checks = []

    def compare(name: str, expected: str | int, actual: str | int, turn: int | None = None) -> None:
        checks.append(Check(name=name, expected=expected, actual=actual, passed=expected == actual, turn=turn))

    expected = scenario.expect
    if len(results) < len(expected.tool_results):
        raise ReplayError(f"Missing tool results: expected {len(expected.tool_results)}, observed {len(results)}")
    missing = expected.effects.keys() - state.effects.keys()
    if missing:
        raise ReplayError(f"Missing effect measurements: {', '.join(sorted(missing))}")
    if len(results) != len(expected.tool_results):
        compare("tool_count", len(expected.tool_results), len(results))
    for wanted, (turn, name, status) in zip(expected.tool_results, results, strict=False):
        if name != wanted.name:
            compare("tool_name", wanted.name, name, turn)
        else:
            compare(f"{name}.status", wanted.status, status, turn)
    for key, count in expected.effects.items():
        compare(key, count, state.effects[key])
    if expected.reply_contains:
        replies = [entry["text"].casefold() for entry in session.history if entry.get("role") == "agent"]
        if not replies:
            raise ReplayError("Missing agent reply")
        for index, phrase in enumerate(expected.reply_contains, 1):
            present = any(phrase.casefold() in reply for reply in replies)
            compare(f"reply_contains[{index}]", "present", "present" if present else "missing")
    compare("outcome", expected.outcome, state.outcome)
    return checks


def run(scenario: Scenario, target: Target, driver: Driver, *, session: Session | None = None) -> Report:
    """Run trusted in-process bindings. Only status codes and counters belong in checks."""
    session = session or Session(scenario_id=scenario.id)
    report = Report(scenario_id=scenario.id, conversation_id=session.conversation_id, status="error")
    try:
        report.configuration_fingerprint = target.fingerprint()

        def invoke(event: ToolCall) -> ToolResult:
            if event.name not in target.tools:
                raise ReplayError(f"Unbound tool: {event.name}")
            return target.tools[event.name].execute(event, session)

        results, deliveries = play(scenario.caller, driver, session, invoke)
        for _ in range(deliveries):
            target.complete(session)
        report.checks = _checks(scenario, results, Observation.model_validate(target.observe()), session)
        report.status = "passed" if all(check.passed for check in report.checks) else "failed"
    except ReplayError as exc:
        report.error = str(exc)
    except Exception:
        report.error = "Target or driver failed; inspect the local bindings"
    return report
