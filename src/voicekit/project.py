"""Discover local cases without importing the application in the CLI or API process."""

import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from pydantic import TypeAdapter, ValidationError

from .models import Report, ScenarioId


class Project:
    def __init__(self, directory: str | Path = "voice_tests", *, timeout: float = 15):
        self.directory = Path(directory).resolve()
        self.timeout = timeout
        cases = self.directory / "cases"
        names = TypeAdapter(ScenarioId)
        self.scenarios = tuple(
            sorted(
                names.validate_python(path.relative_to(cases).with_suffix("").as_posix())
                for path in cases.rglob("*.yaml")
                if path.is_file()
            )
        )

    def for_agent(self, agent: str) -> tuple[str, ...]:
        return tuple(name for name in self.scenarios if name.startswith(f"{agent}/"))

    def select(self, selector: str | None = None) -> tuple[str, ...]:
        """An exact case takes precedence over a group with the same name."""
        if selector is None:
            return self.scenarios
        if selector in self.scenarios:
            return (selector,)
        return self.for_agent(selector)

    def run(self, scenario_id: str, *, live: bool = False, config: str | Path | None = None) -> Report:
        if scenario_id not in self.scenarios:
            raise KeyError(scenario_id)
        if config is not None and not live:
            raise ValueError("A hosted profile requires an explicit live run")
        conversation_id = uuid4().hex
        with TemporaryDirectory() as tmp:
            # No ambient application credentials. Only an explicit live run gets a test key.
            env = {k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR") if k in os.environ}
            env.update(HOME=tmp, USERPROFILE=tmp, TMPDIR=tmp, TEMP=tmp, TMP=tmp)
            options = []
            if live:
                options.append("--live")
                for name in ("ELEVENLABS_TEST_AGENT_ID", "ELEVENLABS_TEST_API_KEY", "ELEVENLABS_TEST_ENVIRONMENT"):
                    env[name] = os.getenv(name, "")
                if config is not None:
                    options.append(str(Path(config).resolve()))
            try:
                process = subprocess.run(
                    [
                        sys.executable,
                        "-I",
                        "-B",
                        "-X",
                        f"pycache_prefix={tmp}",
                        "-m",
                        "voicekit._worker",
                        str(self.directory),
                        scenario_id,
                        conversation_id,
                        *options,
                    ],
                    cwd=self.directory.parent,
                    env=env,
                    timeout=self.timeout,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    check=True,
                )
                return Report.model_validate_json(process.stdout)
            except subprocess.TimeoutExpired:
                error = "Scenario timed out"
            except (OSError, subprocess.CalledProcessError, ValidationError):
                error = "Worker failed to return a valid report"
        return Report(
            scenario_id=scenario_id,
            conversation_id=conversation_id,
            mode="live" if live else "offline",
            status="error",
            error=error,
        )
