import json

import httpx
import pytest
import yaml
from fastapi.testclient import TestClient

from voicekit.api import workspace
from voicekit.cli import main
from voicekit.projects import Projects
from voicekit.suite import Suite

REPLAY = {"provider": "replay", "file": "transcripts/local.yaml"}
HOSTED = {"provider": "elevenlabs", "environment": "stage", "agent_id_env": "INBOUND_ID", "api_key_env": "INBOUND_KEY"}
SELECTION = {"scenarios": ["booking"], "environments": ["local"], "repetitions": 1}
SCENARIO = {"name": "Initial greeting", "behavior": "Say hello", "expectations": ["Offers help"]}
BASE = "http://127.0.0.1"


@pytest.fixture
def web(tmp_path, monkeypatch):
    monkeypatch.setenv("INBOUND_KEY", "private-test-value")
    with TestClient(workspace(Projects(tmp_path)), base_url=BASE, headers={"X-VoiceKit": "workspace"}) as client:
        yield client


def create(web, project="Services", agent="Support", target=REPLAY):
    result = web.post("/api/projects", json={"name": project})
    assert result.status_code in (200, 409)
    response = web.post(
        "/api/agents", params={"project": project.lower()}, json={"name": agent, "profile": "stage", "target": target}
    )
    assert response.status_code == 200
    return response.json()


def params(web, ids):
    return {**ids, "revision": web.get("/api/suite", params=ids).json()["revision"]}


def test_agent_and_project_history_isolation(web, tmp_path):
    assert web.get("/api/projects").json() == []
    first = create(web)
    second = create(web, agent="Orders")
    third = create(web, project="Other")
    assert len(web.get("/api/projects").json()) == 2
    assert web.post("/api/runs", json=SELECTION).status_code == 400
    result = web.post("/api/runs", params=params(web, first), json=SELECTION)
    assert result.json()[0]["status"] == "passed"
    for ids in [second, third]:
        assert not web.get("/api/suite", params=ids).json()["history"]
    assert len(web.get("/api/suite", params=first).json()["history"]) == 1
    path = tmp_path / "services/agents/support/voicekit.yaml"
    assert main(["validate", "--config", str(path)]) == 0
    assert main(["run", "--config", str(path), "--env", "local", "--no-history"]) == 0
    with TestClient(workspace(Projects(tmp_path), persist=False), base_url=BASE) as no_history:
        assert no_history.get("/api/suite", params=first).json()["history"] == []


def test_edited_agent_survives_restart_and_blocks_stale_runs(web, tmp_path, monkeypatch):
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", lambda *_: pytest.fail("unexpected traffic"))
    first = create(web, target=HOSTED)
    second = create(web, agent="Billing", target={"provider": "openai", "model": "demo"})
    original = params(web, first)
    assert web.post("/api/scenario", params=original, json=SCENARIO).json() == {"scenario": "initial-greeting"}
    assert web.post("/api/scenario", params=original, json=SCENARIO).status_code == 409
    assert web.post("/api/runs", params=original, json=SELECTION).status_code == 409
    current = params(web, first)
    assert web.post("/api/scenario", params=current, json=SCENARIO).status_code == 409
    assert (
        web.post(
            "/api/scenario", params={**current, "scenario": "initial-greeting"}, json={**SCENARIO, "name": "Welcome"}
        ).status_code
        == 200
    )
    saved = web.get("/api/suite", params=first).json()
    assert saved["scenarios"]["initial-greeting"]["name"] == "Welcome"
    assert "private-test-value" not in json.dumps(saved)
    config = saved["config"]
    config["environments"]["stage"]["branch_id"] = "branch_preview"
    assert web.post("/api/settings", params=params(web, first), json=config).status_code == 200
    assert web.post("/api/settings", params=current, json=config).status_code == 409
    selection = {**SELECTION, "scenarios": ["initial-greeting"], "environments": ["stage"], "live": True}
    assert web.post("/api/runs", params=params(web, first), json=selection).status_code == 400
    assert web.get("/api/suite", params=second).json()["scenarios"] == {}
    library = Projects(tmp_path)
    assert library.load(**first).config.model_dump(exclude_none=True) == config
    assert library.load(**second).config.environments["stage"].provider == "openai"
    assert main(["validate", "--config", str(library.load(**first).path)]) == 0


def test_paths_are_scoped_and_single_suite_stays_read_only(web, tmp_path):
    first = create(web)
    path = tmp_path / "services/agents/support"
    assert web.get("/api/suite", params={**first, "agent": "../support"}).status_code == 400
    current = params(web, first)
    assert web.post("/api/scenario", params={**current, "scenario": "../bad"}, json=SCENARIO).status_code == 400
    outside = tmp_path / "outside.txt"
    outside.write_text("private")
    case = {**SCENARIO, "prompt": "../../../outside.txt"}
    assert web.post("/api/scenario", params=current, json=case).status_code == 400
    config = {"environments": {"one": {**HOSTED, "prompt": "../../../outside.txt"}}}
    assert web.post("/api/settings", params=current, json=config).status_code == 400
    with TestClient(workspace(Suite(path / "voicekit.yaml")), base_url=BASE) as single:
        assert single.get("/api/projects").json() is None
        assert single.post("/api/projects", headers={"X-VoiceKit": "workspace"}, json={"name": "X"}).status_code == 405
    assert web.post("/api/projects", headers={"origin": "https://example.org"}, json={"name": "X"}).status_code == 403
    assert (
        web.post(
            "/api/agents",
            params={"project": "services"},
            json={"name": "Support", "profile": "test", "target": HOSTED},
        ).status_code
        == 409
    )
    assert yaml.safe_load((path / "voicekit.yaml").read_text())["environments"]["local"]["provider"] == "replay"


def test_broken_agent_does_not_hide_others(web, tmp_path):
    bad = create(web)
    good = create(web, agent="Other")
    (tmp_path / "services/agents/support/voicekit.yaml").write_text("bad: [")
    assert web.get("/api/suite", params=bad).status_code == 400
    assert web.get("/api/suite", params=good).status_code == 200
    assert any(a.get("error") for a in web.get("/api/projects").json()[0]["agents"])


def test_import_review_add_update_and_repeat(web, tmp_path):
    ids = create(web, target=HOSTED)
    other = create(web, agent="Other", target=HOSTED)
    root = tmp_path / "services/agents/support"
    config = (root / "voicekit.yaml").read_bytes()
    original = params(web, ids)
    path = "/api/scenarios/import"
    first = {"filename": "hello.yaml", "content": yaml.safe_dump(SCENARIO)}
    second = {"filename": "also-hello.yml", "content": yaml.safe_dump(SCENARIO)}
    files = [first, second]
    plan = web.post(path, params=original, json={"files": files})
    assert plan.json() == {"hello": "new", "also-hello": "new"}
    assert not list((root / "scenarios").iterdir())
    assert web.post(path, params=original, json={"files": files, "apply": True}).status_code == 200
    assert web.post(path, params=original, json={"files": files, "apply": True}).status_code == 409
    current = params(web, ids)
    unchanged = root / "scenarios/also-hello.yaml"
    unchanged.write_text("# Local note\n" + unchanged.read_text())
    first["content"] = yaml.safe_dump({**SCENARIO, "name": "New greeting"})
    result = web.post(path, params=current, json={"files": files, "apply": True})
    assert result.json() == {"hello": "changed", "also-hello": "unchanged"}
    assert params(web, ids) == current
    assert web.post(path, params=current, json={"files": files, "apply": True, "replace": ["hello"]}).is_success
    assert unchanged.read_text().startswith("# Local note")
    saved = web.get("/api/suite", params=ids).json()
    assert saved["scenarios"]["hello"]["name"] == "New greeting"
    assert saved["history"] == []
    assert (root / "voicekit.yaml").read_bytes() == config
    assert not web.get("/api/suite", params=other).json()["scenarios"]


@pytest.mark.parametrize(
    "filename, content",
    [
        ("../escape.yaml", yaml.safe_dump(SCENARIO)),
        ("profile.json", yaml.safe_dump(SCENARIO)),
        ("HELLO.yml", yaml.safe_dump(SCENARIO)),
        ("voicekit.yaml", yaml.safe_dump({"environments": {"stage": HOSTED}})),
        ("missing.yaml", yaml.safe_dump({**SCENARIO, "prompt": "../outside.txt"})),
        ("invalid.yaml", "name: Test\nbehavior: Hello"),
        ("duplicate.yaml", yaml.safe_dump(SCENARIO) + "name: Duplicate\n"),
        ("alias.yaml", "name: &x Hello\nbehavior: *x\nexpectations: [*x]"),
    ],
)
def test_invalid_import_writes_nothing(web, tmp_path, filename, content):
    ids = create(web, target=HOSTED)
    files = [
        {"filename": "hello.yaml", "content": yaml.safe_dump(SCENARIO)},
        {"filename": filename, "content": content},
    ]
    response = web.post("/api/scenarios/import", params=params(web, ids), json={"files": files, "apply": True})
    assert response.status_code in (400, 422)
    assert not list((tmp_path / "services/agents/support/scenarios").iterdir())
