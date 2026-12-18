import argparse
import json
import shutil
import sys
from pathlib import Path

from pydantic import ValidationError

from .execution import execute
from .models import Report
from .project import Project
from .suite import Selection, Suite


def _display(report: Report) -> None:
    label = {"passed": "PASS", "failed": "FAIL", "error": "ERROR"}[report.status]
    print(f"{label}  {report.scenario_id}")
    if report.error:
        print(f"  {report.error}")
    for check in report.checks:
        if not check.passed:
            where = f"turn {check.turn}: " if check.turn is not None else ""
            print(f"  {where}{check.name}: expected {check.expected}, observed {check.actual}")
    if report.status != "passed" and report.mode == "offline":
        print(f"  Rerun: voicekit test {report.scenario_id}")


def _init(legacy: bool) -> int:
    if not legacy:
        source = Path(__file__).with_name("demo")
        if any(
            (Path.cwd() / item.name).exists() or (Path.cwd() / item.name).is_symlink() for item in source.iterdir()
        ):
            print("Starter files already exist; nothing overwritten.", file=sys.stderr)
            return 2
        try:
            for item in source.iterdir():
                if item.is_dir():
                    shutil.copytree(item, item.name)
                else:
                    with Path(item.name).open("xb") as out:
                        out.write(item.read_bytes())
        except OSError:
            print("Could not write starter files", file=sys.stderr)
            return 2
        print("Created voicekit.yaml, scenarios/ and sample transcripts. Try voicekit run or voicekit serve.")
        return 0
    try:
        shutil.copytree(
            Path(__file__).with_name("starter"), "voice_tests", ignore=shutil.ignore_patterns("__pycache__")
        )
    except FileExistsError:
        print("voice_tests already exists; nothing overwritten.", file=sys.stderr)
        return 2
    except OSError:
        print("Could not create voice_tests in this directory.", file=sys.stderr)
        return 2
    print("Created voice_tests/. Try: voicekit test demo/smoke")
    return 0


def _workspace(args) -> int:
    try:
        suite = Suite(args.config)
        if args.command == "serve":
            import uvicorn

            from .api import workspace

            print(f"VoiceKit: http://127.0.0.1:{args.port}  (live runs {'enabled' if args.live else 'disabled'})")
            uvicorn.run(workspace(suite, allow_live=args.live), host="127.0.0.1", port=args.port, proxy_headers=False)
            return 0
        environments = args.env.split(",") if args.env else [next(iter(suite.config.environments))]
        names = suite.select(args.selector)
        if not names:
            raise ValueError("No matching scenarios")
        selection = Selection(
            scenarios=names,
            environments=environments,
            live=args.live,
            repetitions=suite.config.defaults.repetitions if args.repeat is None else args.repeat,
        )
        results = []
        for result in execute(suite, selection, allow_live=args.live):
            results.append(result)
            print(
                f"{result.status.upper():6} {result.environment} ({result.mode})  {result.scenario} #{result.attempt}"
            )
            if result.error:
                print(f"  {result.error}")
            for check in result.checks:
                if not check.passed:
                    print(f"  Failed: {check.label}")
        for env in environments:
            group = [result for result in results if result.environment == env]
            print(f"{env}: {sum(result.status == 'passed' for result in group)}/{len(group)} passed")
        if args.report:
            data = {"version": 2, "runs": [result.summary() for result in results]}
            args.report.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        return max({"passed": 0, "failed": 1, "error": 2}[result.status] for result in results)
    except ValidationError:
        print("Invalid environment or repetition count (1–10)", file=sys.stderr)
    except (OSError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
    return 2


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="voicekit")
    commands = parser.add_subparsers(dest="command", required=True)
    init = commands.add_parser("init", help="Create a YAML suite with offline examples")
    init.add_argument("--legacy", action="store_true", help="Create the old Python target starter instead")
    run = commands.add_parser("run", help="Run a YAML suite or one scenario")
    run.add_argument("selector", nargs="?", help="Scenario ID, file or directory")
    run.add_argument("--env", help="Environment names, comma-separated (default: first configured)")
    run.add_argument("--repeat", type=int, help="Attempts per scenario and environment (1–10)")
    run.add_argument("--report", type=Path, help="Write a JSON summary")
    serve = commands.add_parser("serve", help="Open a local scenario workspace")
    serve.add_argument("--port", type=int, default=8765)
    for command in (run, serve):
        command.add_argument("--config", type=Path, default=Path("voicekit.yaml"))
        command.add_argument(
            "--live", action="store_true", help="Allow billable ElevenLabs runs and configured routes"
        )
    test = commands.add_parser("test", help="Legacy Python target tests (voice_tests/)")
    test.add_argument("selector", nargs="?", help="Agent group or exact scenario ID, e.g. demo/smoke")
    test.add_argument("--report", type=Path, default=Path("voicekit-report.json"))
    test.add_argument("--live", action="store_true", help="Send one case to a real ElevenLabs test agent (billable)")
    test.add_argument("--config", type=Path, help="Non-secret ElevenLabs JSON profile for --live")
    args = parser.parse_args(argv)
    if args.command == "init":
        return _init(args.legacy)
    if args.command in {"run", "serve"}:
        return _workspace(args)
    try:
        project = Project(timeout=65 if args.live else 15)
    except (OSError, ValueError):
        print("Invalid voice_tests directory or scenario filename", file=sys.stderr)
        return 2
    selected = project.select(args.selector)
    if not selected:
        print("No matching scenarios in voice_tests/cases/. New project? Run voicekit init.", file=sys.stderr)
        return 2
    if args.config is not None and not args.live:
        print("--config requires --live", file=sys.stderr)
        return 2
    if args.live:
        if args.selector not in project.scenarios:
            print("For billable live tests, select one exact scenario ID", file=sys.stderr)
            return 2
        print("Live ElevenLabs text test: sending synthetic caller turns and local tool results.", flush=True)

    reports = []
    exit_code = 0
    for name in selected:
        report = project.run(name, live=args.live, config=args.config)
        _display(report)
        reports.append(report.model_dump())
        exit_code = max(exit_code, {"passed": 0, "failed": 1, "error": 2}[report.status])
    try:
        args.report.write_text(json.dumps({"version": 1, "runs": reports}, indent=2) + "\n", encoding="utf-8")
    except OSError:
        print("Could not write the report", file=sys.stderr)
        return 2
    print(f"{'Live' if args.live else 'Offline'}: {len(reports)} scenario(s). Report: {args.report}")
    return exit_code
