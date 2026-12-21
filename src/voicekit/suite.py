"""Declarative workspace. Only trusted, local configuration can select a provider or HTTP destination."""

import os
from pathlib import Path
from typing import Annotated, Literal

import yaml
from pydantic import AfterValidator, Field, JsonValue, StringConstraints, TypeAdapter, ValidationError, model_validator

from .audio import Audio, prepare
from .models import Conversation, Model, Name, ScenarioId, Text
from .providers.elevenlabs import Identifier, TestEnvironment
from .yaml_loader import ScenarioLoader

Repetitions = Annotated[int, Field(ge=1, le=10)]
Variable = Annotated[str, StringConstraints(pattern=r"^[A-Z_][A-Z0-9_]*$")]
Turns = Annotated[int, Field(ge=1, le=50)]
Route = Annotated[str, StringConstraints(pattern=r"^http://(127\.0\.0\.1|localhost):[0-9]{1,5}/[a-zA-Z0-9/_-]+$")]


class Defaults(Model):
    repetitions: Repetitions = 1
    max_turns: Turns = 12
    timeout: int = Field(default=90, ge=1, le=600)


class ReplayTarget(Model):
    provider: Literal["replay"]
    file: Text


class ScriptedTarget(Model):
    prompt: Text | None = None
    client_routes: dict[Name, Route] = {}


class OpenAITarget(ScriptedTarget):
    provider: Literal["openai"]
    model: Text
    api_key_env: Variable = "OPENAI_TEST_API_KEY"

    def credentials(self) -> str:
        key = os.getenv(self.api_key_env, "")
        if not key or not key.isascii() or not key.isprintable() or key != key.strip():
            raise ValueError(f"Set {self.api_key_env} for a dedicated test account")
        return key


class HttpTarget(ScriptedTarget):
    provider: Literal["http"]
    endpoint: Route


def _variable_name(name: str) -> str:
    if name.startswith(("secret__", "system__")):
        raise ValueError("Reserved variable")
    return name


DynamicVariables = dict[Annotated[Name, AfterValidator(_variable_name)], str | int | float | bool]


class HostedTarget(ScriptedTarget):
    provider: Literal["elevenlabs"]
    agent_id_env: Variable = "ELEVENLABS_TEST_AGENT_ID"
    api_key_env: Variable = "ELEVENLABS_TEST_API_KEY"
    environment: TestEnvironment
    branch_id: Identifier | None = None
    tool_ids: dict[Name, Identifier] = {}
    dynamic_variables: DynamicVariables = {}
    first_message: str | None = None

    def credentials(self) -> tuple[str, str]:
        agent_id = os.getenv(self.agent_id_env, "")
        key = os.getenv(self.api_key_env, "")
        if not agent_id or not key:
            raise ValueError(f"Set {self.agent_id_env} and {self.api_key_env} in the VoiceKit process")
        if not key.isascii() or not key.isprintable() or key != key.strip():
            raise ValueError("Invalid API key format")
        try:
            return TypeAdapter(Identifier).validate_python(agent_id), key
        except ValidationError:
            raise ValueError(f"Invalid agent ID in {self.agent_id_env}") from None


Target = Annotated[ReplayTarget | HostedTarget | OpenAITarget | HttpTarget, Field(discriminator="provider")]


class Config(Model):
    version: Literal[1] = 1
    name: Text = "Agent tests"
    scenarios: Text = "scenarios"
    environments: dict[Name, Target] = Field(min_length=1)
    defaults: Defaults = Defaults()


class Mock(Model):
    response: JsonValue


class Checks(Model):
    called: list[Name] = []
    not_called: list[Name] = []
    reply_contains: list[Text] = []
    reply_excludes: list[Text] = []
    arguments: dict[Name, dict[str, JsonValue]] = {}


class Case(Model):
    version: Literal[1] = 1
    name: Text
    tags: list[Name] = []
    description: str = ""
    caller: Conversation | None = None
    behavior: Text | None = None
    expectations: list[Text] = Field(default_factory=list, max_length=30)
    expect: Checks = Checks()
    max_turns: Turns | None = None
    tools: dict[Name, Mock] = {}
    parameters: dict[Name, dict[str, JsonValue]] = {}
    audio: Audio | None = None
    prompt: Text | None = None
    dynamic_variables: DynamicVariables = {}
    first_message: str | None = None

    @model_validator(mode="after")
    def validate_mode(self):
        if bool(self.caller) == bool(self.behavior):
            raise ValueError("Choose caller messages or simulated behavior")
        if bool(self.behavior) != bool(self.expectations):
            raise ValueError("Use expectations only with simulated behavior")
        if self.audio and (not self.caller or len(self.caller) != 1):
            raise ValueError("Audio requires one reference caller message")
        if not self.audio and not self.expectations and not any(self.expect.model_dump().values()):
            raise ValueError("Add at least one expectation")
        if (set(self.expect.called) | self.expect.arguments.keys()) & set(self.expect.not_called):
            raise ValueError("A tool cannot be required and prohibited")
        if self.first_message is not None and not self.behavior:
            raise ValueError("first_message requires a simulated caller")
        return self


class Line(Model):
    role: Literal["caller", "agent", "tool"]
    text: Text
    arguments: dict[str, JsonValue] = {}


class Selection(Model):
    scenarios: list[ScenarioId] = Field(min_length=1)
    environments: list[Name] = Field(min_length=1)
    repetitions: Repetitions
    live: bool = False


def read_yaml(path: Path, schema):
    try:
        content = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        raise ValueError(f"Cannot read {path.name}: check path and UTF-8 encoding") from None
    return parse_yaml(content, path.name, schema)


def parse_yaml(content: str, filename: str, schema, *, loader=ScenarioLoader):
    try:
        raw = yaml.load(content, Loader=loader)
        return TypeAdapter(schema).validate_python(raw, strict=True)
    except ValidationError as exc:
        issue = exc.errors(include_input=False)[0]
        field = ".".join(map(str, issue["loc"])) or "scenario"
        raise ValueError(f"{filename}: {field}: {issue['msg']}") from None
    except (ValueError, yaml.YAMLError, RecursionError, OverflowError):
        raise ValueError(f"Cannot read {filename}: check YAML syntax and duplicate keys") from None


class Suite:
    def __init__(self, path: Path, *, managed: bool = False):
        self.path = path.resolve()
        self.root = self.path.parent
        self.managed = managed
        self.config = read_yaml(path, Config)
        self.directory = self.root / self.config.scenarios
        if managed and (self.config.scenarios != "scenarios" or self.directory.is_symlink()):
            raise ValueError("Project agents require a local scenarios folder")
        self.cases: dict[str, Case] = {}
        for file in sorted(self.directory.rglob("*.yaml")):
            if managed and (file.is_symlink() or not file.resolve().is_relative_to(self.directory)):
                raise ValueError("Scenario must be a local file")
            name = file.relative_to(self.directory).with_suffix("").as_posix()
            try:
                TypeAdapter(ScenarioId).validate_python(name)
            except ValidationError:
                raise ValueError(f"Use letters, numbers, dashes or underscores in scenario paths: {name}") from None
            self.cases[name] = read_yaml(file, Case)
        if not self.cases and not managed:
            raise ValueError(f"No .yaml scenarios found in {self.config.scenarios}")
        self.replays: dict[str, dict[str, list[Line]]] = {}
        self.prompts: dict[str, str] = {}
        for case in self.cases.values():
            self.check_case_files(case)
        self.check_profiles(self.config)

    def _local(self, filename: str) -> Path:
        path = (self.root / filename).resolve()
        if Path(filename).is_absolute() or not path.is_relative_to(self.root) or not path.is_file():
            raise ValueError("Use an existing file inside the agent directory")
        return path

    def check_case_files(self, case: Case):
        if case.prompt:
            self._local(case.prompt)
            self._load_prompt(case.prompt, case.name)
        if self.managed and case.audio:
            self._local(case.audio.file)

    def check_profiles(self, config: Config):
        for name, target in config.environments.items():
            if isinstance(target, ReplayTarget):
                file = self._local(target.file) if self.managed else self.root / target.file
                self.replays[name] = read_yaml(file, dict[ScenarioId, list[Line]])
            elif target.prompt:
                if self.managed:
                    self._local(target.prompt)
                self._load_prompt(target.prompt, name)

    def _load_prompt(self, filename: str, name: str) -> None:
        if filename in self.prompts:
            return
        try:
            prompt = (self.root / filename).read_text(encoding="utf-8").strip()
            if not prompt:
                raise ValueError
            self.prompts[filename] = prompt
        except (OSError, ValueError):
            raise ValueError(f"Missing or empty prompt for {name}") from None

    def prompt_for(self, case: Case, target: ScriptedTarget) -> str | None:
        filename = case.prompt or target.prompt
        return self.prompts[filename] if filename else None

    def select(self, selector: str | None) -> list[str]:
        if selector is None:
            return list(self.cases)
        path = Path(selector).resolve()
        if path.is_relative_to(self.directory.resolve()):
            relative = path.relative_to(self.directory.resolve())
            selector = (relative.with_suffix("") if relative.suffix == ".yaml" else relative).as_posix()
        if selector == ".":
            return list(self.cases)
        if selector in self.cases:
            return [selector]
        return [key for key in self.cases if key.startswith(selector + "/")]

    def validate(self, selection: Selection, *, allow_live: bool = False, offline_check: bool = False):
        for names, known in [(selection.environments, self.config.environments), (selection.scenarios, self.cases)]:
            if len(names) != len(set(names)) or not set(names) <= known.keys():
                raise ValueError("Unknown or duplicate environment or scenario")
        for environment in selection.environments:
            target = self.config.environments[environment]
            if not isinstance(target, ReplayTarget) and not offline_check:
                if not (allow_live and selection.live):
                    raise ValueError(f"{environment} requires --live and explicit approval; charges may apply")
                if isinstance(target, (HostedTarget, OpenAITarget)):
                    target.credentials()
            for name in selection.scenarios:
                case = self.cases[name]
                if isinstance(target, HostedTarget) and target.first_message is not None and case.caller:
                    raise ValueError(f"{environment}/{name}: first_message requires a simulated caller")
                if case.audio:
                    if not isinstance(target, HttpTarget):
                        raise ValueError(f"{environment}/{name}: recorded audio requires an HTTP audio agent")
                    prepare(self.root, case.audio)
                if isinstance(target, ReplayTarget):
                    if case.behavior or not self.replays[environment].get(name):
                        raise ValueError(f"{environment}/{name}: replay requires a scripted case and a transcript")
                    lines = self.replays[environment][name]
                    if [x.text for x in lines if x.role == "caller"] != case.caller or not any(
                        x.role == "agent" for x in lines
                    ):
                        raise ValueError(
                            f"{environment}/{name}: transcript needs matching caller messages and a reply"
                        )
                elif case.behavior:
                    if not isinstance(target, HostedTarget):
                        raise ValueError(f"{environment}/{name}: simulated callers require ElevenLabs")
                    if target.client_routes or case.tools.keys() - target.tool_ids.keys():
                        raise ValueError(
                            f"{environment}/{name}: simulations require mock tool IDs and no client routes"
                        )
                elif case.tools.keys() & target.client_routes.keys():
                    raise ValueError(f"{environment}/{name}: select either mock or HTTP for each client tool")
                elif not isinstance(target, HostedTarget) and case.dynamic_variables:
                    raise ValueError(f"{environment}/{name}: dynamic variables require ElevenLabs")
                if len(case.caller or []) > (case.max_turns or self.config.defaults.max_turns):
                    raise ValueError(f"{name}: too many caller messages")
