import json
import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from voicekit import Project
from voicekit.api import create_app
from voicekit.cli import main


@pytest.fixture
def starter(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert main(["init", "--legacy"]) == 0
    return tmp_path / "voice_tests"


def test_init_is_runnable_and_preserves_existing_files(starter):
    assert main(["test"]) == 0
    target = starter / "target.py"
    target.write_text("# custom bindings")
    assert main(["init", "--legacy"]) == 2
    assert target.read_text() == "# custom bindings"


def test_nested_cases_and_flat_cases_share_a_project(starter):
    for directory, suffix in [("cases", ".yaml"), ("replays", ".json")]:
        base = starter / directory
        for name in ("demo/extra/smoke", "demo2/smoke", "smoke"):
            dest = (base / name).with_suffix(suffix)
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(base / "demo" / f"smoke{suffix}", dest)
    target = starter / "target.py"
    target.write_text(
        target.read_text().replace("records = ", 'assert session.scenario_id.startswith("demo/")\n    records = ')
    )
    expected = ["demo/extra/smoke", "demo/smoke"]
    assert list(Project().scenarios) == [*expected, "demo2/smoke", "smoke"]
    assert main(["test", "dem"]) == 2
    assert main(["test", "demo"]) == 0
    results = json.loads(Path("voicekit-report.json").read_text())["runs"]
    assert [run["scenario_id"] for run in results] == expected
    assert main(["test", "demo/extra/smoke"]) == 0
    assert len(json.loads(Path("voicekit-report.json").read_text())["runs"]) == 1
    with TestClient(create_app()) as client:
        assert client.get("/scenarios?agent=demo").json() == expected
        assert client.post("/agents/absent/runs").status_code == 404
        batch = client.post("/agents/demo/runs")
        assert batch.status_code == 200
        assert [item["scenario_id"] for item in batch.json()] == expected
        assert all(item["status"] == "passed" for item in batch.json())
        single = client.post("/runs", json={"scenario_id": "demo/smoke"})
        assert single.json()["checks"] == results[1]["checks"]


def test_full_id_and_missing_matching_replay(starter):
    case = starter / "cases/demo/smoke.yaml"
    case.write_text(case.read_text().replace("id: smoke", "id: demo/smoke"))
    project = Project()
    assert project.run("demo/smoke").status == "passed"
    (starter / "replays/demo/smoke.json").rename(starter / "replays/smoke.json")
    assert project.run("demo/smoke").status == "error"
    case.write_text(case.read_text().replace("demo/smoke", "other/smoke"))
    assert "mismatched" in project.run("demo/smoke").error


def test_paths_are_not_selectors(starter):
    with TestClient(create_app()) as client:
        for name in ("/demo/smoke", "demo/../smoke", "demo//smoke", "demo\\smoke", "demo/smoke.yaml"):
            assert client.post("/runs", json={"scenario_id": name}).status_code == 422
            assert not Project().select(name)
