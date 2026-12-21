"""Local project library. Each agent owns an ordinary, independently runnable suite."""

import hashlib
import json
import re
import shutil
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory

import yaml
from pydantic import Field

from .models import Model, Name, Text
from .suite import Case, Config, ReplayTarget, Suite, Target, parse_yaml, read_yaml
from .yaml_loader import ScenarioLoader


class Project(Model):
    name: Text


class NewAgent(Project):
    profile: Name
    target: Target


class ScenarioFile(Model):
    filename: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_-]{0,79}\.ya?ml$")
    content: str = Field(max_length=262144)


class ScenarioImport(Model):
    files: list[ScenarioFile] = Field(min_length=1, max_length=100)
    apply: bool = False
    replace: list[Name] = []


class ImportLoader(ScenarioLoader):
    def compose_node(self, parent, index):
        # Do not expand aliases from uploaded files into a potentially unbounded saved document.
        if self.check_event(yaml.AliasEvent):
            raise ValueError("YAML aliases are not supported in imports")
        return super().compose_node(parent, index)


def case_data(case: Case) -> dict:
    return {"version": case.version, **case.model_dump(exclude_defaults=True)}


def slug(name: str) -> str:
    key = re.sub("[^a-z0-9]+", "-", name.lower()).strip("-")
    if key and key[0].isdigit():
        key = "item-" + key
    if not key or len(key) > 80:
        raise ValueError("Choose a shorter name with letters or numbers")
    return key


def child(root: Path, key: str) -> Path:
    if not re.fullmatch("[a-z0-9][a-z0-9-]{0,79}", key):
        raise ValueError("Invalid project or agent ID")
    path = root / key
    if path.is_symlink():
        raise ValueError("Project and agent folders cannot be links")
    return path


def write_yaml(path: Path, data: dict, *, create: bool = False):
    if path.is_symlink():
        raise ValueError("Cannot write to a symbolic link")
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as output:
        temp = Path(output.name)
        yaml.safe_dump(data, output, allow_unicode=True, sort_keys=False)
    try:
        if create:
            path.hardlink_to(temp)
        else:
            temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def revision(suite: Suite) -> str:
    """Refuse stale edits and runs after another tab or editor changes the agent."""
    digest = hashlib.sha256(str(suite.path).encode())
    for item in [suite.config, *suite.cases.values()]:
        digest.update(item.model_dump_json().encode())
    digest.update(repr((list(suite.cases), suite.prompts, suite.replays)).encode())
    return digest.hexdigest()


class Projects:
    def __init__(self, root: Path):
        self.root = root.expanduser().resolve()
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)

    def create_project(self, project: Project) -> str:
        key = slug(project.name)
        directory = child(self.root, key)
        directory.mkdir(mode=0o700)
        write_yaml(directory / "project.yaml", project.model_dump(), create=True)
        return key

    def _project(self, project: str) -> Project:
        file = child(self.root, project) / "project.yaml"
        if file.is_symlink() or not file.is_file():
            raise ValueError("Unknown project")
        return read_yaml(file, Project)

    def _agents(self, project: str) -> Path:
        self._project(project)
        return child(self.root / project, "agents")

    def create_agent(self, project: str, spec: NewAgent) -> str:
        directory = self._agents(project)
        directory.mkdir(mode=0o700, exist_ok=True)
        key = slug(spec.name)
        path = child(directory, key)
        if path.exists():
            raise FileExistsError
        with TemporaryDirectory(dir=directory) as temp:
            root = Path(temp) / "agent"
            if isinstance(spec.target, ReplayTarget):
                shutil.copytree(Path(__file__).with_name("demo"), root)
                config = read_yaml(root / "voicekit.yaml", Config)
                config.name = spec.name
            else:
                (root / "scenarios").mkdir(parents=True)
                config = Config(name=spec.name, environments={spec.profile: spec.target})
            write_yaml(root / "voicekit.yaml", config.model_dump(exclude_defaults=True))
            Suite(root / "voicekit.yaml", managed=True)
            root.rename(path)
        return key

    def load(self, project: str, agent: str) -> Suite:
        path = child(self._agents(project), agent) / "voicekit.yaml"
        if not path.is_file() or path.is_symlink():
            raise ValueError("Unknown agent")
        return Suite(path, managed=True)

    def catalog(self) -> list[dict]:
        projects = []
        for folder in sorted(self.root.iterdir()):
            if not (folder / "project.yaml").is_file() or folder.is_symlink():
                continue
            key = folder.name
            try:
                project = self._project(key)
                directory = self._agents(key)
            except (ValueError, OSError):
                continue
            agents = []
            for path in sorted(directory.glob("*/voicekit.yaml")):
                agent = path.parent.name
                if path.parent.is_symlink() or path.is_symlink():
                    continue
                try:
                    suite = self.load(key, agent)
                    providers = sorted({env.provider for env in suite.config.environments.values()})
                    agents.append(dict(id=agent, name=suite.config.name, providers=providers, count=len(suite.cases)))
                except (ValueError, OSError):
                    agents.append(dict(id=agent, name=agent, error=True))
            projects.append(dict(id=key, name=project.name, agents=agents))
        return projects

    @staticmethod
    def save_case(suite: Suite, case: Case, scenario: str | None):
        if scenario is None:
            key = slug(case.name)
        else:
            if scenario not in suite.cases:
                raise ValueError("Unknown scenario")
            key = scenario
        suite.check_case_files(case)
        write_yaml(suite.directory / f"{key}.yaml", case_data(case), create=scenario is None)
        return key

    @staticmethod
    def import_scenarios(suite: Suite, batch: ScenarioImport) -> dict[str, str]:
        """Validate all files before writing. Never use an uploaded directory or change the agent config."""
        cases: dict[str, Case] = {}
        actions = {}
        existing = {name.lower(): name for name in suite.cases}
        seen: set[str] = set()
        for file in batch.files:
            key = file.filename.split(".")[0]
            if key.lower() in seen or existing.get(key.lower(), key) != key:
                raise ValueError(f"Conflicting filename: {file.filename}")
            seen.add(key.lower())
            case = parse_yaml(file.content, file.filename, Case, loader=ImportLoader)
            try:
                suite.check_case_files(case)
            except ValueError:
                raise ValueError(f"{file.filename}: check the agent's local prompt or audio file") from None
            cases[key] = case
            previous = suite.cases.get(key)
            if previous is None:
                actions[key] = "new"
            elif json.dumps(case_data(previous), sort_keys=True) == json.dumps(case_data(case), sort_keys=True):
                actions[key] = "unchanged"
            else:
                actions[key] = "changed"
        if not set(batch.replace) <= {k for k, action in actions.items() if action == "changed"}:
            raise ValueError("Review the changed scenarios again before replacing files")
        if batch.apply:
            for key, case in cases.items():
                create = actions[key] == "new"
                if create or key in batch.replace:
                    write_yaml(suite.directory / f"{key}.yaml", case_data(case), create=create)
        return actions

    @staticmethod
    def save_config(suite: Suite, config: Config):
        if config.scenarios != suite.config.scenarios:
            raise ValueError("Keep the agent's scenario folder")
        suite.check_profiles(config)
        write_yaml(suite.path, config.model_dump(exclude_none=True))
