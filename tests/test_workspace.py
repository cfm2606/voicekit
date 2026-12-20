import json
from pathlib import Path

import httpx
import pytest
import yaml
from fastapi.testclient import TestClient

from voicekit.api import workspace
from voicekit.cli import main
from voicekit.suite import Case, Suite

CONFIG = Path("voicekit.yaml")
HEADERS = {"X-VoiceKit": "workspace"}
SELECT = {"scenarios": ["existing"], "environments": ["local"], "repetitions": 1}


@pytest.fixture
def demo(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert main(["init"]) == 0
    return Suite(CONFIG)


def client(suite, live=False):
    return TestClient(workspace(suite, allow_live=live), base_url="http://127.0.0.1")


def test_demo_compare_select_and_export(demo):
    assert main(["init"]) == 2
    assert not list(Path.cwd().rglob("*.py"))
    assert main(["run", "./scenarios"]) == 0
    assert main(["run", "missing"]) == 2
    assert main(["run", "--repeat", "0"]) == 2
    assert (
        main(
            [
                "run",
                "scenarios/change-of-mind.yaml",
                "--env",
                "local,staging",
                "--repeat",
                "2",
                "--report",
                "report.json",
            ]
        )
        == 1
    )
    report = Path("report.json").read_text()
    assert "Monday" not in report and "transcript" not in report
    assert [run["status"] for run in json.loads(report)["runs"]] == ["passed", "passed", "failed", "failed"]
    assert main(["run", "--env", "staging,unknown"]) == 2


def test_ui_matches_cli_and_exports_valid_yaml(demo):
    with client(demo) as web:
        assert "Scenario runner" in web.get("/").text
        assert web.get("/assets/app.js").status_code == 200
        assert web.get("/assets/style.css").status_code == 200
        assert len(web.get("/api/suite").json()["scenarios"]) == 6
        assert web.post("/api/runs", json=SELECT).status_code == 403
        assert (
            web.post("/api/runs", headers={**HEADERS, "origin": "https://example.org"}, json=SELECT).status_code == 403
        )
        assert web.post("/api/runs", headers=HEADERS, json={**SELECT, "url": "x"}).status_code == 422
        assert web.post("/api/runs", headers=HEADERS, json={**SELECT, "scenarios": ["unknown"]}).status_code == 400
        response = web.post("/api/runs", headers=HEADERS, json=SELECT)
        assert response.status_code == 200
        result = response.json()[0]
        assert result["transcript"][1]["arguments"] == {"reference": "TEST-42"}
        assert main(["run", "existing", "--report", "summary.json"]) == 0
        summary = json.loads(Path("summary.json").read_text())["runs"][0]
        assert [c["passed"] for c in summary["checks"]] == [c["passed"] for c in result["checks"]]
        assert "Wednesday" not in json.dumps(summary)
        assert (
            web.post("/api/report/json", headers=HEADERS, json=[result]).json()["runs"][0]["checks"]
            == summary["checks"]
        )
        draft = {"name": "Greeting", "behavior": "Greet the agent", "expectations": ["Replies"]}
        exported = web.post("/api/export", headers=HEADERS, json=draft)
        assert Case.model_validate(yaml.safe_load(exported.text)) == Case.model_validate(draft)


@pytest.mark.parametrize(
    "invalid",
    [
        "name: one\nname: two",
        "name: missing-check\ncaller: [Hello]",
        "name: wrong-mode\ncaller: [Hello]\nexpectations: [Greets]",
        "name: wrong-mode\nbehavior: Hello\ncaller: [Hi]\nexpectations: [Greets]",
    ],
)
def test_invalid_scenarios_do_not_run(demo, invalid):
    Path("scenarios/bad.yaml").write_text(invalid)
    assert main(["run"]) == 2


def test_replay_cannot_pass_against_stale_caller(demo):
    path = Path("scenarios/existing.yaml")
    path.write_text(path.read_text().replace("When is it?", "Is it tomorrow?"))
    assert main(["run", "existing"]) == 2


@pytest.fixture
def hosted(demo, monkeypatch):
    monkeypatch.setenv("TEST_ID", "agent_example")
    monkeypatch.setenv("TEST_KEY", "synthetic")
    Path("prompt.txt").write_text("Uncommitted prompt")
    CONFIG.write_text("""environments:
  local:
    provider: elevenlabs
    environment: development
    agent_id_env: TEST_ID
    api_key_env: TEST_KEY
    prompt: prompt.txt
    tool_ids: {lookup: tool_one}
""")
    Path("scenarios/existing.yaml").write_text("""name: Existing
behavior: Ask about an appointment
expectations: [Verifies the booking]
tools:
  lookup:
    response: {status: found}
expect:
  called: [lookup]
  not_called: [book]
""")
    return Suite(CONFIG)


def test_live_requires_server_and_browser_approval(hosted, monkeypatch):
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", lambda *_: pytest.fail("unexpected traffic"))
    assert main(["run", "existing"]) == 2
    with client(hosted) as web:
        assert web.post("/api/runs", headers=HEADERS, json={**SELECT, "live": True}).status_code == 400
    with client(hosted, live=True) as web:
        assert web.post("/api/runs", headers=HEADERS, json=SELECT).status_code == 400
        assert "synthetic" not in web.get("/api/suite").text
    monkeypatch.delenv("TEST_KEY")
    assert main(["run", "existing", "--live"]) == 2


@pytest.mark.parametrize("env", ["prod", "production", "PROD", "bad name", "qa/other", "a" * 65])
def test_reject_invalid_hosted_environment(hosted, env):
    CONFIG.write_text(CONFIG.read_text().replace("development", env))
    assert main(["validate"]) == 2


def test_doctor_shows_exact_environment_without_credentials(hosted, capsys):
    CONFIG.write_text(CONFIG.read_text().replace("development", "stage"))
    assert main(["doctor"]) == 0
    output = capsys.readouterr().out
    assert "local (elevenlabs, environment=stage)" in output
    assert "synthetic" not in output and "agent_example" not in output


@pytest.mark.parametrize("variable", ["secret__token", "system__id"])
def test_reserved_variables_rejected_in_both_scopes(hosted, variable):
    with client(hosted) as web:
        data = web.get("/api/suite").json()
        case = data["scenarios"]["existing"]
        case["dynamic_variables"] = {variable: "test"}
        assert web.post("/api/export", headers=HEADERS, json=case).status_code == 422
        config = data["config"]
        config["environments"]["local"]["dynamic_variables"] = {variable: "test"}
        assert web.post("/api/config", headers=HEADERS, json=config).status_code == 422


def test_scripted_first_message_rejected(hosted):
    case = Path("scenarios/booking.yaml")
    original = case.read_text()
    case.write_text(original + "first_message: Hello\n")
    assert main(["validate", "booking"]) == 2
    case.write_text(original)
    CONFIG.write_text(CONFIG.read_text() + "    first_message: Hello\n")
    assert main(["validate", "booking"]) == 2
    assert main(["validate", "existing"]) == 0


def test_simulation_context_isolated_per_scenario(hosted, monkeypatch):
    CONFIG.write_text(
        CONFIG.read_text().replace("development", "stage")
        + """    branch_id: branch_preview
    first_message: Welcome
    dynamic_variables: {region: west, priority: true}
"""
    )
    Path("custom.txt").write_text("Only this scenario")
    Path("scenarios/custom.yaml").write_text("""name: Custom
behavior: Ask about support
expectations: [Explains available options]
first_message: ""
prompt: custom.txt
dynamic_variables: {priority: false, count: 0}
""")
    definitions, overrides = [], []

    def handle(_, request):
        if request.method == "DELETE":
            return httpx.Response(204)
        body = json.loads(request.content)
        if request.url.path.endswith("/agent-testing/create"):
            definitions.append(body)
            return httpx.Response(200, json={"id": "test_one"})
        assert request.url.path.endswith("/run-tests")
        assert body["branch_id"] == "branch_preview"
        overrides.append(body["agent_config_override"]["conversation_config"]["agent"])
        tool = {"tool_name": "lookup", "params_as_json": "{}", "tool_has_been_called": True}
        run = {
            "test_id": "test_one",
            "agent_id": "agent_example",
            "status": "passed",
            "agent_responses": [{"role": "agent", "message": "Hello", "tool_calls": [tool]}],
        }
        return httpx.Response(200, json={"id": "batch", "test_runs": [run]})

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", handle)
    with client(Suite(CONFIG), live=True) as web:
        assert "Only this scenario" not in web.get("/api/suite").text
        selection = {**SELECT, "live": True, "scenarios": ["custom", "existing"]}
        results = web.post("/api/runs", headers=HEADERS, json=selection).json()
        assert [item["status"] for item in results] == ["passed", "passed"]
    assert all(d["environment"] == d["simulation_environment"] == "stage" for d in definitions)
    assert definitions[0]["dynamic_variables"] == {"region": "west", "priority": False, "count": 0}
    assert definitions[1]["dynamic_variables"] == {"region": "west", "priority": True}
    assert overrides == [
        {"prompt": {"prompt": "Only this scenario"}, "first_message": ""},
        {"prompt": {"prompt": "Uncommitted prompt"}, "first_message": "Welcome"},
    ]


@pytest.mark.parametrize("filename", ["../outside.txt", "missing.txt", "blank.txt"])
def test_scenario_prompt_must_be_readable_and_local(hosted, filename):
    Path("blank.txt").write_text("  ")
    with Path("scenarios/existing.yaml").open("a") as f:
        f.write(f"prompt: {filename}\n")
    assert main(["validate"]) == 2


@pytest.mark.parametrize("outcome", ["passed", "failed", "invalid", "missing-tool", "cleanup-error"])
def test_native_simulation_lifecycle(hosted, monkeypatch, outcome):
    requests = []

    def handle(_, request):
        assert request.headers["xi-api-key"] == "synthetic"
        assert request.url.host == "api.elevenlabs.io"
        path = request.url.path.removeprefix("/v1/convai/")
        requests.append((request.method, path))
        if path == "agent-testing/create":
            payload = json.loads(request.content)
            assert payload["simulation_environment"] == "development"
            assert payload["tool_mock_config"] == {"mocking_strategy": "all", "fallback_strategy": "raise_error"}
            assert json.loads(payload["tool_mock_overrides"]["tool_one"][0]["mock_result"]) == {"status": "found"}
            assert payload["success_conditions"] == ["Verifies the booking"]
            return httpx.Response(200, json={"id": "test_created"})
        if path == "agents/agent_example/run-tests":
            body = json.loads(request.content)
            assert body["tests"] == [{"test_id": "test_created"}]
            override = body["agent_config_override"]["conversation_config"]
            assert override["agent"]["prompt"]["prompt"] == "Uncommitted prompt"
            return httpx.Response(200, json={"id": "invocation", "test_runs": []})
        if path == "test-invocations/invocation":
            if outcome == "invalid":
                return httpx.Response(503, text="PRIVATE")
            call = {"tool_name": "lookup", "params_as_json": "{}", "tool_has_been_called": outcome != "missing-tool"}
            run = {
                "test_id": "test_created",
                "agent_id": "agent_example",
                "status": "failed" if outcome == "failed" else "passed",
                "agent_responses": [{"role": "agent", "message": "Found", "tool_calls": [call]}],
            }
            return httpx.Response(200, json={"id": "invocation", "test_runs": [run]})
        assert path == "agent-testing/test_created" and request.method == "DELETE"
        return httpx.Response(500 if outcome == "cleanup-error" else 200)

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", handle)
    monkeypatch.setattr("voicekit.providers.simulation.time.sleep", lambda _: None)
    with client(hosted, live=True) as web:
        result = web.post("/api/runs", headers=HEADERS, json={**SELECT, "live": True})
        assert "PRIVATE" not in result.text and "synthetic" not in result.text
        expected = {"invalid": "error", "cleanup-error": "error", "missing-tool": "failed"}.get(outcome, outcome)
        assert result.json()[0]["status"] == expected
        assert requests[-1] == ("DELETE", "agent-testing/test_created")
        assert len(requests) == 4


@pytest.mark.parametrize("use_route", [True, False])
def test_scripted_client_tools(hosted, monkeypatch, use_route):
    CONFIG.write_text(
        CONFIG.read_text().replace("development", "preview-42") + "    dynamic_variables: {region: west, locale: en}\n"
    )
    if use_route:
        with CONFIG.open("a") as f:
            f.write("    client_routes: {lookup: 'http://127.0.0.1:5000/test/lookup'}\n")
    path = Path("scenarios/existing.yaml")
    path.write_text(
        "name: Scripted\ncaller: [Hello]\ndynamic_variables: {locale: es}\n"
        "expect: {called: [lookup], reply_contains: [found]}\n"
        + ("" if use_route else "tools: {lookup: {response: {status: found}}}\n")
    )
    local = []

    def handle(_, request):
        if request.url.host == "127.0.0.1":
            assert request.url.path == "/test/lookup"
            assert "xi-api-key" not in request.headers
            local.append(json.loads(request.content))
            return httpx.Response(200, json={"status": "found"})
        assert request.url.host == "api.elevenlabs.io"
        path = request.url.path.removeprefix("/v1/convai/")
        if path == "agents/agent_example":
            tool = {"type": "client", "name": "lookup", "expects_response": True}
            return httpx.Response(
                200,
                json={"agent_id": "agent_example", "conversation_config": {"agent": {"prompt": {"tools": [tool]}}}},
            )
        if path == "conversations":
            payload = json.loads(request.content)
            assert payload["environment"] == "preview-42"
            assert payload["dynamic_variables"] == {"region": "west", "locale": "es"}
            return httpx.Response(200, json={"conversation_id": "conv"})
        assert path == "conversations/conv/messages"
        message = json.loads(request.content)["input"][0]
        if message["type"] == "user_message":
            action = {"tool_name": "lookup", "tool_call_id": "one", "parameters": {"reference": "example"}}
            return httpx.Response(
                200, json={"status": "requires_action", "turn_id": "t", "required_actions": [action]}
            )
        assert json.loads(message["result"]) == {"status": "found"}
        return httpx.Response(
            200, json={"status": "completed", "turn_id": "t", "output": [{"role": "agent", "text": "Found it!"}]}
        )

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", handle)
    assert main(["run", "existing", "--live"]) == 0
    assert local == ([{"reference": "example"}] if use_route else [])
