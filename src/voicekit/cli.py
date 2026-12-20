import argparse
import shutil
import sqlite3
import sys
from importlib.metadata import version
from pathlib import Path

from pydantic import ValidationError

from .execution import execute
from .reports import history, regressions, render
from .suite import HostedTarget, OpenAITarget, Selection, Suite


def init() -> None:
    source = Path(__file__).with_name("demo")
    if any(Path(item.name).exists() or Path(item.name).is_symlink() for item in source.iterdir()):
        raise ValueError("Starter files already exist; nothing overwritten.")
    for item in source.iterdir():
        if item.is_dir():
            shutil.copytree(item, item.name)
        else:
            with Path(item.name).open("xb") as out:
                out.write(item.read_bytes())
    print("Created an offline demo. Try voicekit run or voicekit serve.")


def parser() -> argparse.ArgumentParser:
    app = argparse.ArgumentParser(prog="voicekit")
    app.add_argument("--version", action="version", version=f"VoiceKit {version('voicekit')}")
    commands = app.add_subparsers(dest="command", required=True)
    commands.add_parser("version", help="Show installed version")
    commands.add_parser("init", help="Create a YAML suite with offline examples")
    serve = commands.add_parser("serve", help="Launch the local UI")
    projects = commands.add_parser("projects", help="Manage projects and agents in the local UI")
    projects.add_argument(
        "root",
        type=Path,
        nargs="?",
        default=Path.home() / "voicekit-projects",
        help="Library folder (default ~/voicekit-projects)",
    )
    for command in (serve, projects):
        command.add_argument("--port", type=int, default=8766 if command is projects else 8765)
        command.add_argument("--redact", action="store_true", help="Hide conversation content in browser results")
    run = commands.add_parser("run", help="Run a suite, directory or scenario")
    run.add_argument("--repeat", type=int, help="Attempts per scenario and environment (1–10)")
    run.add_argument("--failed", action="store_true", help="Select failing scenarios from the last batch")
    run.add_argument("--report", type=Path, help="Write a summary file")
    run.add_argument("--format", choices=["json", "junit", "html"], help="Summary format (default: json)")
    doctor = commands.add_parser("doctor", help="Check configuration and credential presence without sending data")
    validate = commands.add_parser("validate", help="Validate inputs without a provider request")
    listing = commands.add_parser("list", help="List scenario IDs and tags")
    for command in (run, serve, validate, doctor, listing):
        command.add_argument("--config", type=Path, default=Path("voicekit.yaml"))
    for command in (run, serve, projects):
        command.add_argument(
            "--live", action="store_true", help="Allow network requests, tool effects and provider charges"
        )
        command.add_argument("--no-history", action="store_true", help="Disable local SQLite history")
    for command in (run, validate, listing):
        command.add_argument("selector", nargs="?", help="Scenario ID, file or directory")
        command.add_argument("--tag", help="Filter by tag")
    for command in (run, validate, doctor):
        command.add_argument("--env", help="Environment names, comma-separated")
    return app


def workspace(args) -> int:
    if args.command in ("serve", "projects"):
        import uvicorn

        from .api import workspace as create_app
        from .projects import Projects

        if not 1 <= args.port <= 65535:
            raise ValueError("Port must be between 1 and 65535")
        source = Projects(args.root) if args.command == "projects" else Suite(args.config)
        app = create_app(source, allow_live=args.live, redact=args.redact, persist=not args.no_history)
        uvicorn.run(app, host="127.0.0.1", port=args.port, proxy_headers=False)
        return 0
    suite = Suite(args.config)
    targets = suite.config.environments
    environments = args.env.split(",") if getattr(args, "env", None) else list(targets)
    if not set(environments) <= targets.keys():
        raise ValueError("Unknown environment; choose from " + ", ".join(targets))
    if args.command == "doctor":
        print(f"VoiceKit {version('voicekit')} · Python {sys.version.split()[0]} · {len(suite.cases)} scenarios")
        code = 0
        for env in environments:
            target = targets[env]
            try:
                if isinstance(target, (HostedTarget, OpenAITarget)):
                    target.credentials()
                provider = target.provider
                if isinstance(target, HostedTarget):
                    provider = f"elevenlabs, environment={target.environment}"
                print(f"{env} ({provider}): configured, connectivity not checked")
            except ValueError as exc:
                print(f"{env}: {exc}", file=sys.stderr)
                code = 2
        return code
    names = [name for name in suite.select(args.selector) if not args.tag or args.tag in suite.cases[name].tags]
    if not names:
        raise ValueError("No matching scenarios")
    if args.command == "list":
        for name in names:
            case = suite.cases[name]
            print(f"{name}  {case.name}  {', '.join(case.tags)}")
        return 0
    if args.command == "validate":
        suite.validate(Selection(scenarios=names, environments=environments, repetitions=1), offline_check=True)
        print(f"Valid: {len(names)} scenario(s), {len(environments)} environment(s); no network requests.")
        return 0
    if not args.env:
        environments = environments[:1]
    if args.failed:
        if args.no_history:
            raise ValueError("--failed needs history")
        batches = history(suite)
        if not batches:
            raise ValueError("No previous run")
        failed = {
            r["scenario"]
            for r in batches[0]["results"]
            if r["status"] != "passed" and (not args.env or r["environment"] in environments)
        }
        names = [name for name in names if name in failed]
        if not names:
            raise ValueError("No matching failures in last run")
        if not args.env:
            environments = batches[0]["selection"]["environments"]
    selection = Selection(
        scenarios=names,
        environments=environments,
        live=args.live,
        repetitions=suite.config.defaults.repetitions if args.repeat is None else args.repeat,
    )
    results = []
    for result in execute(suite, selection, allow_live=args.live):
        results.append(result)
        print(f"{result.status.upper():6} {result.environment} ({result.mode})  {result.scenario} #{result.attempt}")
        if result.error:
            print(f"  {result.error}")
        for check in result.summary()["checks"]:
            if not check["passed"]:
                print("  Failed:", check["label"])
    for env in environments:
        group = [r for r in results if r.environment == env]
        print(f"{env}: {sum(r.status == 'passed' for r in group)}/{len(group)} passed")
    for change in regressions(results):
        print("Regression:", change)
    if not args.no_history:
        history(suite, selection, results)
    if args.report or args.format:
        extension = "xml" if args.format == "junit" else args.format
        output = args.report or Path(f"voicekit-report.{extension}")
        output.write_text(render(results, args.format or "json"), encoding="utf-8")
        print("Report:", output)
    return max({"passed": 0, "failed": 1, "error": 2}[r.status] for r in results)


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        if args.command == "version":
            print(version("voicekit"))
        elif args.command == "init":
            init()
        else:
            return workspace(args)
        return 0
    except ValidationError:
        print("Invalid selection. Check environment names and repetition count (1–10).", file=sys.stderr)
    except (OSError, ValueError, sqlite3.Error) as exc:
        print(str(exc), file=sys.stderr)
    return 2
