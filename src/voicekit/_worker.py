"""One trusted target per process. Network guards prevent accidental egress, not hostile code."""

import hashlib
import os
import runpy
import sys
from contextlib import ExitStack, redirect_stdout
from pathlib import Path

import yaml

from .models import Report, Scenario
from .providers.elevenlabs import ElevenLabs, ElevenLabsError, _provider_io
from .runner import Replay, Session, run
from .yaml_loader import ScenarioLoader


def execute(
    root: Path, scenario_id: str, conversation_id: str, *, live: bool = False, config: str | None = None
) -> Report:
    blocked = False

    def guard(event: str, args: tuple) -> None:
        nonlocal blocked
        if live and _provider_io.get() and event in {"socket.getaddrinfo", "socket.connect"}:
            return
        if event in {
            "socket.connect",
            "socket.sendto",
            "socket.sendmsg",
            "socket.getaddrinfo",
            "socket.gethostbyname",
            "socket.gethostbyaddr",
            "socket.getnameinfo",
            "socket.bind",
            "subprocess.Popen",
            "os.system",
            "os.exec",
            "os.posix_spawn",
            "os.fork",
        }:
            blocked = True
            raise PermissionError("External I/O disabled")

    sys.addaudithook(guard)
    mode = "live" if live else "offline"
    report = Report(scenario_id=scenario_id, conversation_id=conversation_id, mode=mode, status="error")
    stage = "Invalid scenario YAML or mismatched scenario ID"
    try:
        case = yaml.load((root / "cases" / f"{scenario_id}.yaml").read_text(encoding="utf-8"), Loader=ScenarioLoader)
        scenario = Scenario.model_validate(case)
        if scenario.id not in (scenario_id, scenario_id.rsplit("/", 1)[-1]):
            raise ValueError
        scenario.id = scenario_id
        session = Session(conversation_id=conversation_id, scenario_id=scenario_id)
        with ExitStack() as stack:
            if live:
                stage = "Could not initialize the hosted test agent"
                agent = ElevenLabs(config=config, api_key=os.environ.pop("ELEVENLABS_TEST_API_KEY", ""))
                driver = stack.enter_context(agent.open(scenario.caller, session))
                report.conversation_id = session.conversation_id
            else:
                stage = "Missing or invalid replay JSON"
                driver = Replay.from_json((root / "replays" / f"{scenario_id}.json").read_bytes())
            stage = "Could not load target.py or initialize the fixture"
            sys.path.insert(0, str(root.parent))
            factory = runpy.run_path(str(root / "target.py"))["create_target"]
            target = factory(scenario.fixture, session)
            report = run(scenario, target, driver, session=session)
            report.mode = mode
            if live and report.configuration_fingerprint:
                combined = driver.fingerprint + report.configuration_fingerprint
                report.configuration_fingerprint = hashlib.sha256(combined.encode()).hexdigest()
    except ElevenLabsError as exc:
        report.error = str(exc)
    except Exception:
        # Exceptions and validation errors may contain raw inputs.
        report.error = stage
    if blocked:
        report.status = "error"
        report.error = "External I/O attempted by target" if live else "External I/O attempted in offline mode"
    return report


if __name__ == "__main__":
    with open(os.devnull, "w") as sink, redirect_stdout(sink):
        result = execute(
            Path(sys.argv[1]),
            sys.argv[2],
            sys.argv[3],
            live=sys.argv[4:5] == ["--live"],
            config=sys.argv[5] if len(sys.argv) > 5 else None,
        )
    print(result.model_dump_json())
