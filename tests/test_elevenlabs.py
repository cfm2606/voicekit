"""Exercise the production HTTP client without a credential or network."""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from unittest.mock import Mock

import httpx
import pytest

from voicekit import Observation, test_agent
from voicekit.cli import main
from voicekit.providers import ElevenLabs, ElevenLabsError
from voicekit.runner import ReplayError

AGENT_ID = "agent_example"
TOOLS = {"tool_demo": {"type": "client", "name": "lookup", "expects_response": True}}


def completed(text="Found sample-1.", turn_id="turn_1"):
    return {"turn_id": turn_id, "status": "completed", "output": [{"role": "agent", "text": text}]}


def action(call_id="1st_call", name="lookup"):
    return {
        "type": "client_tool_call",
        "tool_call_id": call_id,
        "tool_name": name,
        "parameters": {"reference": "sample-1"},
    }


def waiting(*actions):
    return {"turn_id": "turn_1", "status": "requires_action", "required_actions": actions}


class Provider:
    def __init__(self):
        self.requests = []
        self.responses = []
        self.tools = dict(TOOLS)
        self.prompt = {"tool_ids": list(self.tools)}

    def handle(self, request):
        assert request.url.host == "api.elevenlabs.io"
        assert request.url.scheme == "https"
        assert request.headers["xi-api-key"] == "synthetic-key"
        path = request.url.path.removeprefix("/v1/convai/")
        body = json.loads(request.content) if request.content else None
        self.requests.append((request.method, path, dict(request.url.params), body))
        if path == f"agents/{AGENT_ID}":
            return httpx.Response(
                200,
                json={
                    "agent_id": AGENT_ID,
                    "branch_id": "branch_test",
                    "conversation_config": {"agent": {"prompt": self.prompt}},
                },
            )
        if path.startswith("tools/"):
            tool_id = path.split("/")[1]
            return httpx.Response(200, json={"id": tool_id, "tool_config": self.tools[tool_id]})
        if path == "conversations":
            return httpx.Response(200, json={"conversation_id": "conv_synthetic"})
        if path == "conversations/conv_synthetic/stop":
            return httpx.Response(200, json={"status": "interrupted", "turn_id": "turn_1"})
        assert path == "conversations/conv_synthetic/messages"
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item if isinstance(item, httpx.Response) else httpx.Response(200, json=item)


@pytest.fixture
def provider(monkeypatch):
    fake = Provider()
    monkeypatch.setenv("ELEVENLABS_TEST_API_KEY", "synthetic-key")
    monkeypatch.setenv("ELEVENLABS_TEST_AGENT_ID", AGENT_ID)
    monkeypatch.delenv("ELEVENLABS_TEST_ENVIRONMENT", raising=False)
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", lambda _, request: fake.handle(request))
    return fake


def test_real_message_protocol_with_two_turns_and_local_results(provider):
    provider.responses = [waiting(action()), completed(), completed("Still open", "turn_2")]
    lookup = Mock(return_value={"open": True})
    agent = ElevenLabs(branch_id="branch_test", environment="qa", dynamic_variables={"name": "Example"}, prompt="Test")
    result = test_agent(
        agent,
        ["Check sample-1", "And now?"],
        {"lookup": lookup},
        observe=lambda: Observation(outcome="existing", effects={"lookups": lookup.call_count}),
    )
    assert result.conversation_id == "conv_synthetic"
    assert result.replies == ("Found sample-1.", "Still open")
    assert "sample-1" not in repr(result)
    assert result.tool_calls == ("lookup",)
    assert result.outcome == "existing" and result.effects == {"lookups": 1}
    lookup.assert_called_once_with(reference="sample-1")
    assert provider.requests[0][:3] == ("GET", f"agents/{AGENT_ID}", {"branch_id": "branch_test"})
    assert provider.requests[1][:3] == ("GET", "tools/tool_demo", {"environment": "qa"})
    assert provider.requests[2] == (
        "POST",
        "conversations",
        {},
        {
            "agent": {
                "type": "persisted",
                "agent_id": AGENT_ID,
                "branch_id": "branch_test",
                "overrides": {"prompt": "Test"},
            },
            "environment": "qa",
            "dynamic_variables": {"name": "Example"},
        },
    )
    assert provider.requests[3][3] == {
        "input": [{"type": "user_message", "content": [{"type": "text", "text": "Check sample-1"}]}]
    }
    assert provider.requests[4][3] == {
        "input": [
            {
                "type": "client_tool_result",
                "tool_call_id": "1st_call",
                "is_error": False,
                "result": json.dumps({"open": True}),
            }
        ]
    }
    assert provider.requests[5][3]["input"][0]["content"][0]["text"] == "And now?"


def test_multiple_actions_and_sequential_rounds(provider):
    provider.responses = [waiting(action("a"), action("b")), waiting(action("c")), completed()]
    lookup = Mock(side_effect=["one", "two", "three"])
    result = test_agent(ElevenLabs(), ["Check"], {"lookup": lookup})
    assert result.tool_calls == ("lookup",) * 3
    assert result.outcome is None
    assert [x["result"] for x in provider.requests[4][3]["input"]] == ["one", "two"]
    assert provider.requests[5][3]["input"][0]["result"] == "three"


def test_failure_fixture_can_reach_the_agent(provider):
    provider.responses = [waiting(action()), completed("The lookup is temporarily unavailable.")]
    result = test_agent(ElevenLabs(), ["Check"], {"lookup": Mock(return_value={"status": "error"})})
    assert provider.requests[-1][3]["input"][0]["is_error"] is True
    assert "unavailable" in result.replies[-1]


def test_text_only_agent_needs_no_tool_definitions(provider, monkeypatch):
    provider.prompt = {"built_in_tools": {"end_call": {"type": "system"}}}
    provider.responses = [completed("Hello!")]
    monkeypatch.setenv("ELEVENLABS_TEST_ENVIRONMENT", "sandbox")
    result = test_agent(ElevenLabs(), ["Hello"])
    assert result.replies == ("Hello!",)
    assert not result.tool_calls
    assert provider.requests[1][3]["environment"] == "sandbox"


def test_profile_is_reusable_and_does_not_mutate_agent(provider, tmp_path):
    config = tmp_path / "profile.json"
    config.write_text(json.dumps({"agent_id": AGENT_ID, "tool_ids": [], "language": "es"}))
    agent = ElevenLabs(config=config)
    assert not provider.requests
    provider.responses = [completed("Hola"), completed("Hola")]
    for _ in range(2):
        assert test_agent(agent, ["Hola"]).replies == ("Hola",)
    created = [body for method, path, _, body in provider.requests if method == "POST" and path == "conversations"]
    assert len(created) == 2
    assert created[0]["agent"]["overrides"] == {"tool_ids": [], "language": "es"}


def test_missing_test_credentials_no_production_fallback(provider, monkeypatch):
    monkeypatch.delenv("ELEVENLABS_TEST_API_KEY")
    monkeypatch.setenv("ELEVENLABS_API_KEY", "unused")
    with pytest.raises(ElevenLabsError, match="TEST_API_KEY"):
        test_agent(ElevenLabs(), ["Hello"])
    monkeypatch.delenv("ELEVENLABS_TEST_AGENT_ID")
    with pytest.raises(ElevenLabsError, match="TEST_AGENT_ID"):
        ElevenLabs()
    assert not provider.requests


@pytest.mark.parametrize(
    "settings", [{"environment": "prod"}, {"environment": "production"}, {"max_turns": 0}, {"agent_id": "../tools"}]
)
def test_rejects_invalid_settings(provider, settings):
    with pytest.raises(ElevenLabsError):
        ElevenLabs(**settings)
    assert not provider.requests


@pytest.mark.parametrize("setting", ["webhook", "mcp", "transfer", "no-response"])
def test_rejects_external_tools_before_creating_conversation(provider, setting):
    if setting == "mcp":
        provider.prompt["mcp_server_ids"] = ["mcp_demo"]
    elif setting == "transfer":
        provider.prompt["built_in_tools"] = {"transfer_to_number": {"type": "system"}}
    elif setting == "no-response":
        provider.tools["tool_demo"] = {"type": "client", "name": "lookup", "expects_response": False}
    else:
        provider.tools["tool_demo"] = {"type": setting, "name": "lookup"}
    with pytest.raises(ElevenLabsError):
        test_agent(ElevenLabs(), ["Hello"])
    assert all(method == "GET" for method, *_ in provider.requests)


@pytest.mark.parametrize(
    "reply",
    [
        {"status": "completed", "turn_id": "turn_1"},
        {"status": "failed", "turn_id": "turn_1", "error": {"message": "PRIVATE"}},
        {"status": "timed_out", "turn_id": "turn_1"},
        {"status": "requires_action", "turn_id": "turn_1"},
        {"status": "interrupted", "turn_id": "turn_1"},
        {"bad": "PRIVATE"},
        httpx.Response(401, text="PRIVATE"),
        httpx.Response(429, text="PRIVATE"),
        httpx.Response(200, text="not JSON PRIVATE"),
        httpx.ReadTimeout("PRIVATE"),
    ],
)
def test_failure_is_not_retried_or_leaked(provider, reply):
    provider.responses = [reply]
    with pytest.raises(ElevenLabsError) as error:
        test_agent(ElevenLabs(), ["Hello"])
    assert "PRIVATE" not in str(error.value)
    assert sum(path.endswith("/messages") for _, path, _, _ in provider.requests) == 1


def test_missing_handler_or_duplicate_call_stops_pending_turn(provider):
    provider.responses = [waiting(action())]
    with pytest.raises(ReplayError, match="Unbound"):
        test_agent(ElevenLabs(), ["Hello"])
    assert provider.requests[-1][1].endswith("/stop")
    lookup = Mock(return_value="ok")
    provider.responses = [waiting(action()), waiting(action())]
    with pytest.raises(ReplayError, match="Duplicate"):
        test_agent(ElevenLabs(), ["Hello"], {"lookup": lookup})
    lookup.assert_called_once()
    assert provider.requests[-1][3] == {"turn_id": "turn_1"}


def test_turn_and_action_budgets(provider):
    with pytest.raises(ElevenLabsError, match="turn budget"):
        test_agent(ElevenLabs(max_turns=1), ["first", "second"])
    assert not provider.requests
    lookup = Mock()
    provider.responses = [waiting(action())]
    with pytest.raises(ElevenLabsError, match="tool budget"):
        test_agent(ElevenLabs(max_tool_calls=0), ["Check"], {"lookup": lookup})
    lookup.assert_not_called()
    assert provider.requests[-1][1].endswith("/stop")


def test_cli_requires_explicit_live_and_exact_case(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("ELEVENLABS_TEST_API_KEY", raising=False)
    monkeypatch.delenv("ELEVENLABS_TEST_ENVIRONMENT", raising=False)
    monkeypatch.setenv("ELEVENLABS_TEST_AGENT_ID", AGENT_ID)
    assert main(["init", "--legacy"]) == 0
    assert main(["test", "demo", "--live"]) == 2
    assert main(["test", "demo/smoke", "--config", "test.json"]) == 2
    assert main(["test", "demo/smoke", "--live"]) == 2
    report = json.loads(Path("voicekit-report.json").read_text())["runs"][0]
    assert report["mode"] == "live" and "TEST_API_KEY" in report["error"]
    assert main(["test", "demo/smoke"]) == 0


def test_live_worker_uses_local_target_without_a_replay(tmp_path, monkeypatch, provider):
    monkeypatch.chdir(tmp_path)
    assert main(["init", "--legacy"]) == 0
    shutil.rmtree("voice_tests/replays")
    case = Path("voice_tests/cases/demo/smoke.yaml")
    case.write_text(case.read_text().replace("expect:", "expect:\n  reply_contains: [found]"))
    target = Path("voice_tests/target.py")
    target.write_text("import os\nassert 'ELEVENLABS_TEST_API_KEY' not in os.environ\n" + target.read_text())
    # The worker installs a permanent audit hook, so execute it in its own interpreter.
    subprocess.run(
        [sys.executable, str(Path(__file__).resolve())],
        env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
        check=True,
        timeout=15,
    )


def test_missing_approval_or_unsafe_config_is_not_a_live_test(provider, tmp_path):
    profile = tmp_path / "profile.json"
    profile.write_text(json.dumps({"api_key": "PRIVATE", "agent_id": AGENT_ID}))
    with pytest.raises(ElevenLabsError) as exc:
        ElevenLabs(config=profile)
    assert "PRIVATE" not in str(exc.value)
    with pytest.raises(ElevenLabsError, match="attached"):
        test_agent(ElevenLabs(tool_ids=["other"]), ["hello"])
    assert not any(req[0] == "POST" for req in provider.requests)


def test_local_callback_error_is_visible_but_not_sent(provider):
    provider.responses = [waiting(action())]
    with pytest.raises(RuntimeError, match="local failure"):
        test_agent(ElevenLabs(), ["Check"], {"lookup": Mock(side_effect=RuntimeError("local failure"))})
    assert provider.requests[-1][1].endswith("/stop")
    assert "local failure" not in str(provider.requests)


def test_only_explicit_tool_subset_is_enabled(provider):
    provider.prompt["tool_ids"].append("tool_remote")
    provider.tools["tool_remote"] = {"type": "webhook"}
    provider.responses = [waiting(action()), completed()]
    result = test_agent(ElevenLabs(tool_ids=["tool_demo"]), ["Check"], {"lookup": Mock(return_value="ok")})
    assert result.tool_called("lookup")
    assert provider.requests[2][3]["agent"]["overrides"] == {"tool_ids": ["tool_demo"]}


def test_unknown_client_action_cannot_dispatch_even_if_bound(provider):
    unexpected = Mock()
    provider.responses = [waiting(action(name="unregistered"))]
    with pytest.raises(ElevenLabsError, match="unverified"):
        test_agent(ElevenLabs(), ["Check"], {"unregistered": unexpected})
    unexpected.assert_not_called()


if __name__ == "__main__":
    from voicekit._worker import execute

    fake = Provider()
    fake.responses = [waiting(action()), completed()]
    httpx.HTTPTransport.handle_request = lambda _, request: fake.handle(request)
    result = execute(Path("voice_tests").resolve(), "demo/smoke", "initial", live=True)
    assert result.status == "passed", result
    assert result.mode == "live" and result.conversation_id == "conv_synthetic"
    assert json.loads(fake.requests[-1][3]["input"][0]["result"])["status"] == "found"
    assert "sample-1" not in result.model_dump_json()
