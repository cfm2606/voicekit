"""Summary-only history and portable reports. Never store raw provider content."""

import json
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from html import escape
from typing import Literal
from xml.etree import ElementTree as ET

from .execution import Result
from .suite import Selection, Suite

Format = Literal["json", "html", "junit"]


def history(suite: Suite, selection: Selection | None = None, results: list[Result] | None = None) -> list[dict]:
    folder = suite.root / ".voicekit"
    file = folder / "history.sqlite3"
    if not selection and not file.exists():
        return []
    if folder.is_symlink() or file.is_symlink():
        raise ValueError("History directory and database must not be symbolic links")
    folder.mkdir(mode=0o700, exist_ok=True)
    key = suite.path.name
    with closing(sqlite3.connect(file)) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS batches (id INTEGER PRIMARY KEY, project TEXT, data TEXT)")
        if selection and results:
            batch = {
                "selection": selection.model_dump(exclude={"live"}),
                "time": datetime.now(UTC).isoformat(),
                "results": [r.summary() for r in results],
            }
            db.execute("INSERT INTO batches(project,data) VALUES (?,?)", (key, json.dumps(batch)))
            db.execute(
                """DELETE FROM batches WHERE project=? AND id NOT IN
                          (SELECT id FROM batches WHERE project=? ORDER BY id DESC LIMIT 50)""",
                (key, key),
            )
            return []
        rows = db.execute("SELECT data FROM batches WHERE project=? ORDER BY id DESC LIMIT 50", (key,))
        return [json.loads(row[0]) for row in rows]


def regressions(results: list[Result]) -> list[str]:
    """Compare pass rates against the first selected environment."""
    groups: dict[str, dict[str, list[bool]]] = {}
    for run in results:
        groups.setdefault(run.scenario, {}).setdefault(run.environment, []).append(run.status == "passed")
    changes = []
    for name, group in groups.items():
        baseline = next(iter(group))
        for env, attempts in group.items():
            if sum(attempts) / len(attempts) < sum(group[baseline]) / len(group[baseline]):
                changes.append(f"{name}: {env} below {baseline}")
    return changes


def render(results: list[Result], fmt: Format) -> str:
    items = [run.summary() for run in results]
    changes = regressions(results)
    if fmt == "json":
        return json.dumps({"version": 2, "runs": items, "regressions": changes}, indent=2) + "\n"
    root = ET.Element(
        "testsuite",
        name="VoiceKit",
        tests=str(len(results)),
        failures=str(sum(r.status == "failed" for r in results)),
        errors=str(sum(r.status == "error" for r in results)),
    )
    rows = []
    for item in items:
        title = f"{item['scenario']} #{item['attempt']}"
        detail = item["error"] or "; ".join(c["label"] for c in item["checks"] if not c["passed"])
        case = ET.SubElement(
            root, "testcase", classname=item["environment"], name=title, time=str(item["elapsed_ms"] / 1000)
        )
        if item["status"] != "passed":
            ET.SubElement(case, "failure" if item["status"] == "failed" else "error", message=detail)
        cells = [title, item["environment"], item["mode"], item["status"], str(item["elapsed_ms"]), detail]
        rows.append("<tr>" + "".join(f"<td>{escape(x)}</td>" for x in cells) + "</tr>")
    if fmt == "junit":
        return ET.tostring(root, encoding="unicode", xml_declaration=True)
    return (
        '<!doctype html><meta charset="utf-8"><title>VoiceKit report</title>'
        "<style>body{font:16px system-ui;color:#142d39;margin:4%}td,th{padding:10px;text-align:left;"
        "border-bottom:1px solid #ddd}table{border-collapse:collapse}</style>"
        f"<h1>VoiceKit · {sum(r.status == 'passed' for r in results)}/{len(results)} passed</h1>"
        + "".join(f"<p>Regression: {escape(change)}</p>" for change in changes)
        + "<table><tr><th>Scenario<th>Environment<th>Mode<th>Status<th>ms<th>Failures</tr>"
        + "".join(rows)
        + "</table>"
    )
