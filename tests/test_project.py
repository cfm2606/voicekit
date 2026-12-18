import json
import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from voicekit import Project
from voicekit.api import create_app
from voicekit.cli import main

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


@pytest.fixture
def suite(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    shutil.copy(EXAMPLES / "sample_app.py", tmp_path)
    root = tmp_path / "voice_tests"
    shutil.copytree(EXAMPLES / "voice_tests", root)
    return root


def cli_run(name, expected_exit):
    report = Path("report.json")
    assert main(["test", name, "--report", str(report)]) == expected_exit
    data = json.loads(report.read_text())
    assert data["version"] == 1
    (run,) = data["runs"]
    return run


def test_example_suite(suite):
    assert main(["test"]) == 0
    reports = json.loads(Path("voicekit-report.json").read_text())["runs"]
    assert len(reports) == 7
    assert all(r["status"] == "passed" and r["mode"] == "offline" for r in reports)
    assert len({r["conversation_id"] for r in reports}) == len(reports)
    positive = next(r for r in reports if r["scenario_id"] == "confirmed-request")
    assert {c["name"]: c["actual"] for c in positive["checks"]} == {
        "jobs_queued": 1,
        "pickup_jobs": 1,
        "outcome": "queued",
    }


def test_cli_and_api_observe_local_changes_with_fresh_state(suite, capsys):
    name = "existing-request"
    source = Path("sample_app.py")
    initial = source.read_text()
    with TestClient(create_app()) as client:
        assert name in client.get("/scenarios").json()
        for broken in (False, True, False):
            if broken:
                source.write_text(
                    initial.replace(
                        'self.outcome = "already_exists"',
                        'self.jobs.append(("id", "x"))\n                self.outcome = "already_exists"',
                    )
                )
            else:
                source.write_text(initial)
            cli = cli_run(name, int(broken))
            response = client.post("/runs", json={"scenario_id": name})
            assert response.status_code == 200
            api = response.json()
            assert api["status"] == cli["status"] == ("failed" if broken else "passed")
            assert api["checks"] == cli["checks"]
            assert api["conversation_id"] != cli["conversation_id"]
            assert api["configuration_fingerprint"] == cli["configuration_fingerprint"]
            if broken:
                (failure,) = [c for c in api["checks"] if not c["passed"]]
                assert (failure["name"], failure["expected"], failure["actual"]) == ("jobs_queued", 0, 1)
                assert "jobs_queued: expected 0, observed 1" in capsys.readouterr().out


def test_unknown_and_invalid_requests_cannot_select_code(suite):
    with TestClient(create_app()) as client:
        assert client.post("/runs", json={"scenario_id": "absent"}).status_code == 404
        for body in [{}, {"scenario_id": "../target.py"}, {"scenario_id": "existing-request", "url": "PRIVATE"}]:
            response = client.post("/runs", json=body)
            assert response.status_code == 422
            assert "PRIVATE" not in response.text
    assert main(["test", "absent"]) == 2
    shutil.rmtree(suite / "cases")
    assert main(["test"]) == 2


def test_schema_errors_are_not_passes_or_raw_dumps(suite):
    replay = suite / "replays/existing-request.json"
    events = json.loads(replay.read_text())
    events[1]["arguments"]["conversation_id"] = "PRIVATE"
    replay.write_text(json.dumps(events))
    report = cli_run("existing-request", 2)
    assert "Invalid arguments" in report["error"]
    assert "PRIVATE" not in json.dumps(report)
    with TestClient(create_app()) as client:
        response = client.post("/runs", json={"scenario_id": "existing-request"})
        assert response.status_code == 500
        assert response.json()["status"] == "error"
        assert "PRIVATE" not in response.text


@pytest.mark.parametrize(
    "extra", ["unknown: PRIVATE", "unknown: !!python/object/apply:os.getenv [HOME]", "version: 1"]
)
def test_invalid_yaml_rejected_before_loading_target(suite, extra):
    case = suite / "cases/existing-request.yaml"
    case.write_text(case.read_text() + "\n" + extra)
    (suite / "target.py").write_text("raise Exception('do not load')\n")
    report = cli_run("existing-request", 2)
    assert "scenario YAML" in report["error"]
    assert "PRIVATE" not in json.dumps(report)


def test_worker_blocks_external_access_even_when_target_swallows_it(suite, monkeypatch):
    monkeypatch.setenv("SAMPLE_CREDENTIAL", "PRIVATE")
    target = suite / "target.py"
    target.write_text(
        "import os, socket\n"
        "assert 'SAMPLE_CREDENTIAL' not in os.environ\n"
        "print('PRIVATE')\n"
        "try:\n"
        "    socket.getaddrinfo('offline.invalid', 443)\n"
        "except OSError:\n"
        "    pass\n" + target.read_text()
    )
    report = cli_run("confirmed-request", 2)
    assert "External I/O" in report["error"]
    assert "PRIVATE" not in json.dumps(report)


def test_timeout_and_target_failure(suite):
    target = suite / "target.py"
    target.write_text("import time\ntime.sleep(30)\n")
    report = Project(timeout=0.5).run("existing-request")
    assert report.status == "error" and "timed out" in report.error
    target.write_text("raise RuntimeError('PRIVATE')\n")
    report = Project().run("existing-request")
    assert report.status == "error"
    assert "PRIVATE" not in report.model_dump_json()


def test_prompt_rendering_and_configuration_fingerprint(suite):
    project = Project()
    prompt = suite / "prompt.txt"
    original = project.run("confirmed-request")
    prompt.write_text("An uncommitted change: PRIVATE ${options}")
    changed = project.run("confirmed-request")
    assert changed.status == original.status == "passed"
    assert changed.configuration_fingerprint != original.configuration_fingerprint
    assert "PRIVATE" not in changed.model_dump_json()
    prompt.write_text("Hello {{unresolved}}")
    assert project.run("confirmed-request").status == "error"
