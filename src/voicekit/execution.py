"""The CLI and local UI execute exactly the same selection and assertions."""

import time
from collections.abc import Iterator
from typing import Literal

import httpx
from pydantic import Field

from .models import Model, ToolCall
from .providers.elevenlabs import ElevenLabs
from .providers.simulation import simulate
from .runner import ReplayError, Session, play
from .suite import Case, HostedTarget, Line, ReplayTarget, Selection, Suite


class Verdict(Model):
    label: str
    passed: bool


class Result(Model):
    scenario: str
    environment: str
    mode: Literal["replay", "messages", "simulation"]
    attempt: int
    status: Literal["passed", "failed", "error"] = "error"
    checks: list[Verdict] = Field(default_factory=list)
    error: str | None = None
    transcript: list[Line] = Field(default_factory=list)
    reason: str = ""
    elapsed_ms: int = 0

    def summary(self):
        return self.model_dump(exclude={"transcript", "reason"})


def check(case: Case, lines: list[Line]) -> Iterator[Verdict]:
    calls = [line for line in lines if line.role == "tool"]
    replies = [line.text.casefold() for line in lines if line.role == "agent"]
    for name in case.expect.called:
        yield Verdict(label=f"Calls {name}", passed=any(call.text == name for call in calls))
    for name in case.expect.not_called:
        yield Verdict(label=f"Does not call {name}", passed=all(call.text != name for call in calls))
    for name, expected in case.expect.arguments.items():
        matches = any(call.text == name and call.arguments == expected for call in calls)
        yield Verdict(label=f"Calls {name} with expected arguments", passed=matches)
    for phrase in case.expect.reply_contains:
        yield Verdict(label=f"Mentions “{phrase}”", passed=any(phrase.casefold() in reply for reply in replies))
    for phrase in case.expect.reply_excludes:
        yield Verdict(label=f"Never says “{phrase}”", passed=all(phrase.casefold() not in reply for reply in replies))


def messages(case: Case, target: HostedTarget, turns: int, timeout: int, prompt: str | None) -> list[Line]:
    agent_id, key = target.credentials()
    agent = ElevenLabs(
        agent_id,
        api_key=key,
        environment=target.environment,
        branch_id=target.branch_id,
        prompt=prompt,
        dynamic_variables=case.dynamic_variables,
        max_turns=turns,
        timeout=timeout,
    )
    session = Session()
    deadline = time.monotonic() + timeout

    def invoke(call: ToolCall):
        if call.name in case.tools:
            return case.tools[call.name].response
        if call.name not in target.client_routes:
            raise ReplayError(f"Missing mock or local client route for {call.name}")
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise ReplayError("Client tool timed out")
        with httpx.Client(trust_env=False, timeout=min(remaining, 10)) as client:
            return client.post(target.client_routes[call.name], json=call.arguments).raise_for_status().json()

    with agent.open(case.caller, session) as driver:
        play(case.caller, driver, session, invoke)
    lines = []
    for event in session.history:
        if "role" in event:
            lines.append(Line.model_validate(event))
        elif event.get("type") == "tool_call":
            lines.append(Line(role="tool", text=event["name"], arguments=event["arguments"]))
    return lines


def execute(suite: Suite, selection: Selection, *, allow_live: bool) -> Iterator[Result]:
    suite.validate(selection, allow_live=allow_live)
    defaults = suite.config.defaults
    for name in selection.scenarios:
        case = suite.cases[name]
        for env in selection.environments:
            target = suite.config.environments[env]
            mode = "replay" if isinstance(target, ReplayTarget) else "simulation" if case.behavior else "messages"
            for attempt in range(1, selection.repetitions + 1):
                result = Result(scenario=name, environment=env, mode=mode, attempt=attempt)
                start = time.monotonic()
                try:
                    turns = case.max_turns or defaults.max_turns
                    if isinstance(target, ReplayTarget):
                        result.transcript = suite.replays[env][name]
                        callers = [line.text for line in result.transcript if line.role == "caller"]
                        if callers != case.caller or not any(line.role == "agent" for line in result.transcript):
                            raise ReplayError("Replay requires the same caller messages and at least one reply")
                    elif case.behavior:
                        simulation = simulate(case, target, turns, defaults.timeout, suite.prompts.get(env))
                        result.transcript = simulation.transcript
                        result.reason = simulation.reason
                        result.checks.append(Verdict(label="ElevenLabs success criteria", passed=simulation.passed))
                    else:
                        result.transcript = messages(case, target, turns, defaults.timeout, suite.prompts.get(env))
                    result.checks.extend(check(case, result.transcript))
                    result.status = "passed" if all(item.passed for item in result.checks) else "failed"
                except ReplayError as exc:
                    result.error = str(exc)
                except httpx.HTTPStatusError as exc:
                    result.error = f"Request rejected (HTTP {exc.response.status_code})"
                except (httpx.HTTPError, ValueError, TypeError, KeyError, AttributeError, OSError):
                    result.error = "Provider or local tool request failed or returned an invalid response"
                result.elapsed_ms = round((time.monotonic() - start) * 1000)
                yield result
