"""One provider-managed caller and evaluator per run, with mocked tools only."""

import json
import time

import httpx
from pydantic import BaseModel, TypeAdapter

from ..runner import ReplayError
from ..suite import Case, HostedTarget, Line
from .elevenlabs import BASE, Identifier


class Simulation(BaseModel):
    passed: bool
    reason: str
    transcript: list[Line]


def definition(case: Case, target: HostedTarget, turns: int) -> dict:
    return {
        "name": f"VoiceKit: {case.name}",
        "type": "simulation",
        "simulation_scenario": case.behavior,
        "simulation_max_turns": turns,
        "success_conditions": case.expectations,
        "dynamic_variables": target.dynamic_variables | case.dynamic_variables,
        "environment": target.environment,
        "simulation_environment": target.environment,
        "tool_mock_config": {"mocking_strategy": "all", "fallback_strategy": "raise_error"},
        "tool_mock_overrides": {
            target.tool_ids[name]: [
                {
                    "parameter_conditions": [],
                    "mock_result": mock.response if isinstance(mock.response, str) else json.dumps(mock.response),
                }
            ]
            for name, mock in case.tools.items()
        },
    }


def evaluate(run: dict, case: Case) -> Simulation:
    condition = run.get("condition_result") or {}
    if condition.get("result") == "unknown":
        raise ReplayError("ElevenLabs could not evaluate the simulation")
    rationale = condition.get("rationale") or {}
    lines = []
    for item in run.get("agent_responses") or []:
        if item["role"] not in {"user", "agent"}:
            raise ReplayError("Unknown transcript role")
        if item.get("message"):
            lines.append(Line(role="caller" if item["role"] == "user" else "agent", text=item["message"]))
        for call in item.get("tool_calls") or []:
            if call["tool_has_been_called"]:
                lines.append(Line(role="tool", text=call["tool_name"], arguments=json.loads(call["params_as_json"])))
    if any(case.expect.model_dump().values()) and not any(line.role == "agent" for line in lines):
        raise ReplayError("Missing agent transcript for deterministic checks")
    return Simulation(
        passed=run["status"] == "passed" and condition.get("result", "success") == "success",
        reason=rationale.get("summary") or "\n".join(rationale.get("messages", [])),
        transcript=lines,
    )


def simulate(case: Case, target: HostedTarget, turns: int, timeout: int, prompt: str | None) -> Simulation:
    agent_id, key = target.credentials()
    deadline = time.monotonic() + timeout
    identifier = TypeAdapter(Identifier)
    with httpx.Client(base_url=BASE, headers={"xi-api-key": key}, trust_env=False) as client:

        def request(method: str, path: str, **kwargs) -> dict:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise ReplayError("Simulation timed out; check the invocation in ElevenLabs")
            response = client.request(method, path, timeout=remaining, **kwargs)
            response.raise_for_status()
            return response.json()

        test = request("POST", "agent-testing/create", json=definition(case, target, turns))
        test_id = identifier.validate_python(test["id"])
        try:
            body: dict = {"tests": [{"test_id": test_id}]}
            if target.branch_id:
                body["branch_id"] = target.branch_id
            overrides: dict = {}
            if prompt:
                overrides["prompt"] = {"prompt": prompt}
            greeting = case.first_message if case.first_message is not None else target.first_message
            if greeting is not None:
                overrides["first_message"] = greeting
            if overrides:
                body["agent_config_override"] = {"conversation_config": {"agent": overrides}}
            batch = request("POST", f"agents/{agent_id}/run-tests", json=body)
            invocation = identifier.validate_python(batch["id"])
            while True:
                if batch["id"] != invocation or batch.get("cancelled"):
                    raise ReplayError("Unexpected or cancelled ElevenLabs invocation")
                runs = batch["test_runs"]
                if runs:
                    if len(runs) != 1 or runs[0]["test_id"] != test_id or runs[0]["agent_id"] != agent_id:
                        raise ReplayError("Unexpected ElevenLabs test result")
                    status = runs[0]["status"]
                    if status in {"passed", "failed"}:
                        return evaluate(runs[0], case)
                    if status != "pending":
                        raise ReplayError("ElevenLabs simulation did not complete")
                time.sleep(1)
                batch = request("GET", f"test-invocations/{invocation}")
        finally:
            # Only the temporary test returned by this create request, never an existing project test.
            try:
                client.delete(f"agent-testing/{test_id}", timeout=5).raise_for_status()
            except httpx.HTTPError as exc:
                raise ReplayError(f"Could not clean up temporary ElevenLabs test {test_id}") from exc
