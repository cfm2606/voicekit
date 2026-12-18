import json

import pytest
from pydantic import BaseModel, ValidationError

from voicekit import Observation, Replay, Scenario, Target, Tool, ToolResult, run


class Request(BaseModel):
    value: int
    conversation_id: str
    history: list[dict]


CALLER = {"type": "caller", "index": 0}
AGENT = {"type": "agent", "text": "PRIVATE"}
CALL = {"type": "tool_call", "call_id": "ref", "name": "lookup", "arguments": {"value": 1}}
END = {"type": "end"}


def replay(*events):
    return Replay.from_json(json.dumps(events).encode())


@pytest.fixture
def scenario():
    return Scenario(
        version=1,
        id="example",
        fixture="empty",
        caller=["PRIVATE"],
        expect={"tool_results": [{"name": "lookup", "status": "ok"}], "effects": {"jobs": 0}, "outcome": "done"},
    )


@pytest.fixture
def target():
    def lookup(request):
        assert request.value == 1
        assert request.history[0] == {"role": "caller", "text": "PRIVATE"}
        return ToolResult(status="ok", data={"key": "PRIVATE", "id": request.conversation_id})

    def complete(session):
        call, result = session.history[-2:]
        assert call["call_id"] == result["call_id"]
        assert result["data"]["id"] == session.conversation_id
        assert session.now.year == 2030

    return Target(
        prompt="A synthetic task",
        tools={"lookup": Tool(Request, lookup, {"conversation_id": "conversation_id", "history": "history"})},
        complete=complete,
        observe=lambda: Observation(outcome="done", effects={"jobs": 0}),
    )


def test_current_results_reach_completion_without_leaking_payloads(scenario, target):
    report = run(scenario, target, replay(CALLER, AGENT, CALL, END))
    assert report.status == "passed"
    assert report.checks[0].turn == 1
    assert "PRIVATE" not in report.model_dump_json()


@pytest.mark.parametrize(
    "events",
    [
        [CALLER, CALL],
        [CALLER, END, CALL],
        [CALLER, CALLER, END],
        [END],
        [CALLER, CALL, CALL, END],
        [CALLER, {**CALL, "name": "unbound"}, END],
        [CALLER, {**CALL, "arguments": {}}, END],
        [CALLER, {**CALL, "arguments": {"value": "1"}}, END],
        [CALLER, {**CALL, "arguments": {"value": 1, "extra": 2}}, END],
        [CALLER, *([AGENT] * 256), END],
    ],
)
def test_bad_replay_is_incomplete(scenario, target, events):
    report = run(scenario, target, replay(*events))
    assert report.status == "error"
    assert "PRIVATE" not in report.model_dump_json()


def test_missing_evidence_is_not_zero(scenario, target):
    target.complete = lambda session: None
    assert run(scenario, target, replay(CALLER, END)).status == "error"
    target.observe = lambda: Observation(outcome="done", effects={})
    assert run(scenario, target, replay(CALLER, CALL, END)).status == "error"


def test_failed_status_or_extra_call_fails(scenario, target):
    scenario.expect.tool_results[0].status = "other"
    result = run(scenario, target, replay(CALLER, CALL, END))
    assert result.status == "failed"
    assert not result.checks[0].passed
    scenario.expect.tool_results[0].status = "ok"
    extra = {**CALL, "call_id": "again"}
    assert run(scenario, target, replay(CALLER, CALL, extra, END)).status == "failed"


def test_replay_cannot_supply_a_tool_result():
    with pytest.raises(ValidationError):
        replay(CALLER, {**CALL, "result": {"status": "ok"}}, END)


@pytest.mark.parametrize("version", [True, 1.0, 2, "1"])
def test_version_is_a_supported_integer(scenario, version):
    with pytest.raises(ValidationError):
        Scenario.model_validate({**scenario.model_dump(), "version": version})
