"""The CLI and local UI execute exactly the same selection and assertions."""

import time
from collections.abc import Iterator
from contextlib import AbstractContextManager, nullcontext
from typing import Literal

import httpx
from pydantic import Field

from .audio import prepare
from .models import Model, ToolCall
from .providers.chat import Chat
from .providers.elevenlabs import ElevenLabs
from .providers.simulation import simulate
from .runner import Driver, ReplayError, Session, play
from .suite import Case, HostedTarget, HttpTarget, Line, OpenAITarget, ReplayTarget, Selection, Suite


class Verdict(Model):
    label: str
    passed: bool


class Result(Model):
    scenario: str
    environment: str
    mode: Literal["replay", "messages", "simulation", "openai", "http"]
    attempt: int
    status: Literal["passed", "failed", "error"] = "error"
    checks: list[Verdict] = Field(default_factory=list)
    error: str | None = None
    transcript: list[Line] = Field(default_factory=list)
    reason: str = ""
    elapsed_ms: int = 0
    metrics: dict[str, float] = {}

    def summary(self):
        data = self.model_dump(exclude={"transcript", "reason"})
        for index, check in enumerate(data["checks"], 1):
            if "“" in check["label"]:
                check["label"] = f"Reply check #{index}"
        return data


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


def messages(suite: Suite, case: Case, target: HostedTarget | OpenAITarget | HttpTarget, turns: int, result: Result):
    timeout = suite.config.defaults.timeout
    prompt = suite.prompt_for(case, target)
    session = Session()
    deadline = time.monotonic() + timeout
    caller = case.caller or []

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

    context: AbstractContextManager[Driver]
    if isinstance(target, HostedTarget):
        agent_id, key = target.credentials()
        agent = ElevenLabs(
            agent_id,
            api_key=key,
            environment=target.environment,
            branch_id=target.branch_id,
            prompt=prompt,
            dynamic_variables=target.dynamic_variables | case.dynamic_variables,
            max_turns=turns,
            timeout=timeout,
        )
        context = agent.open(caller, session)
    else:
        audio = prepare(suite.root, case.audio) if case.audio else None
        context = nullcontext(Chat(target, case, prompt, audio, deadline))
    with context as driver:
        play(caller, driver, session, invoke)
    result.transcript = [Line.model_validate(event) for event in session.history]
    result.metrics = session.metrics
    if case.audio:
        for name, value in result.metrics.items():
            limit = 0 if name == "spoke_during_silence" else getattr(case.audio, "max_" + name, None)
            if limit is not None:
                result.checks.append(Verdict(label=f"{name}: {value:.3g} ≤ {limit}", passed=value <= limit))


def execute(suite: Suite, selection: Selection, *, allow_live: bool) -> Iterator[Result]:
    suite.validate(selection, allow_live=allow_live)
    defaults = suite.config.defaults
    for name in selection.scenarios:
        case = suite.cases[name]
        for env in selection.environments:
            target = suite.config.environments[env]
            mode = target.provider
            if isinstance(target, HostedTarget):
                mode = "simulation" if case.behavior else "messages"
            for attempt in range(1, selection.repetitions + 1):
                result = Result(scenario=name, environment=env, mode=mode, attempt=attempt)
                start = time.monotonic()
                try:
                    turns = case.max_turns or defaults.max_turns
                    if isinstance(target, ReplayTarget):
                        result.transcript = suite.replays[env][name]
                    elif isinstance(target, HostedTarget) and case.behavior:
                        simulation = simulate(case, target, turns, defaults.timeout, suite.prompt_for(case, target))
                        result.transcript = simulation.transcript
                        result.reason = simulation.reason
                        result.checks.append(Verdict(label="ElevenLabs success criteria", passed=simulation.passed))
                    else:
                        messages(suite, case, target, turns, result)
                    result.checks.extend(check(case, result.transcript))
                    result.status = "passed" if all(item.passed for item in result.checks) else "failed"
                except ReplayError as exc:
                    result.error = str(exc)
                except httpx.HTTPStatusError as exc:
                    result.error = f"Request rejected (HTTP {exc.response.status_code})"
                except (httpx.HTTPError, ValueError, TypeError, KeyError, IndexError, AttributeError, OSError):
                    result.error = "Provider or local tool request failed or returned an invalid response"
                result.elapsed_ms = round((time.monotonic() - start) * 1000)
                yield result
