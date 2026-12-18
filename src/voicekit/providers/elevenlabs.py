"""ElevenLabs Agent Messages: synchronous, text-only conversations with persisted test agents."""

import hashlib
import json
import os
import time
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from contextvars import ContextVar
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr, StringConstraints, ValidationError

from ..models import Agent, Caller, End, Event, Name, ToolCall
from ..runner import HostedAgent, ReplayError, Session

Identifier = Annotated[str, StringConstraints(pattern=r"^[a-zA-Z0-9_-]{1,256}$")]
BASE = "https://api.elevenlabs.io/v1/convai/"
_provider_io = ContextVar("elevenlabs_io", default=False)


class ElevenLabsError(ReplayError):
    """A configuration, transport or protocol error without private provider payloads."""


class _Settings(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True, allow_inf_nan=False, hide_input_in_errors=True)
    agent_id: Identifier
    branch_id: Identifier | None = None
    environment: str = Field(default="development", pattern=r"^[a-z][a-z0-9_-]{0,63}$")
    dynamic_variables: dict[str, str | int | float | bool] = Field(default_factory=dict, repr=False)
    prompt: str | None = Field(default=None, min_length=1, repr=False)
    llm: str | None = None
    language: str | None = None
    tool_ids: list[Identifier] | None = None
    timeout: float = Field(default=60, gt=0, le=600)
    max_turns: int = Field(default=10, ge=1, le=100)
    max_tool_calls: int = Field(default=16, ge=0, le=100)

    def payload(self) -> dict:
        agent = {"type": "persisted", "agent_id": self.agent_id}
        if self.branch_id:
            agent["branch_id"] = self.branch_id
        overrides = self.model_dump(include={"prompt", "llm", "language", "tool_ids"}, exclude_none=True)
        if overrides:
            agent["overrides"] = overrides
        return {"agent": agent, "environment": self.environment, "dynamic_variables": self.dynamic_variables}


class _Created(BaseModel):
    conversation_id: Identifier


class _Action(BaseModel):
    type: Literal["client_tool_call"] = "client_tool_call"
    tool_call_id: Identifier
    tool_name: Name
    parameters: dict[str, Any]


class _Text(BaseModel):
    type: Literal["text"] = "text"
    role: Literal["agent"]
    text: str
    id: str | None = None


class _Turn(BaseModel):
    turn_id: Identifier
    status: Literal["completed", "requires_action", "failed", "timed_out", "interrupted", "in_progress"]
    output: list[_Text] = Field(default_factory=list)
    required_actions: list[_Action] = Field(default_factory=list)
    error: dict | None = None


class ElevenLabs(HostedAgent):
    """A reusable profile. No network requests until test_agent or an explicit live run."""

    def __init__(
        self,
        agent_id: str | None = None,
        *,
        config: str | Path | None = None,
        api_key: str | None = None,
        **settings: Any,
    ):
        profile = {}
        if config is not None:
            try:
                profile = json.loads(Path(config).read_text(encoding="utf-8"))
            except (OSError, ValueError):
                raise ElevenLabsError("Cannot read ElevenLabs profile JSON") from None
            if not isinstance(profile, dict):
                raise ElevenLabsError("Expected an ElevenLabs profile object")
        profile.update(settings)
        if agent_id is not None:
            profile["agent_id"] = agent_id
        profile.setdefault("agent_id", os.getenv("ELEVENLABS_TEST_AGENT_ID"))
        if environment := os.getenv("ELEVENLABS_TEST_ENVIRONMENT"):
            profile.setdefault("environment", environment)
        if not profile["agent_id"]:
            raise ElevenLabsError("Provide agent_id or set ELEVENLABS_TEST_AGENT_ID")
        try:
            self.settings = _Settings.model_validate(profile)
        except ValidationError:
            raise ElevenLabsError("Invalid ElevenLabs profile; use a test agent ID and supported settings") from None
        if self.settings.environment in {"production", "prod"}:
            raise ElevenLabsError("Use a non-production ElevenLabs test environment")
        if any(name.startswith(("secret__", "system__")) for name in self.settings.dynamic_variables):
            raise ElevenLabsError("Use only synthetic, non-reserved dynamic variables")
        self._key = SecretStr(api_key) if api_key is not None else None

    @contextmanager
    def open(self, messages: list[str], session: Session) -> Iterator["_Conversation"]:
        if not 1 <= len(messages) <= self.settings.max_turns:
            raise ElevenLabsError("Conversation outside the configured turn budget")
        key = self._key.get_secret_value() if self._key is not None else os.getenv("ELEVENLABS_TEST_API_KEY", "")
        if not key.strip():
            raise ElevenLabsError("Set ELEVENLABS_TEST_API_KEY for a dedicated test workspace")
        if not key.isascii() or not key.isprintable() or key != key.strip():
            raise ElevenLabsError("Invalid ElevenLabs test key format")
        try:
            import httpx
        except ImportError:
            raise ElevenLabsError("Install the voicekit[elevenlabs] extra") from None

        with httpx.Client(
            base_url=BASE, headers={"xi-api-key": key}, trust_env=False, follow_redirects=False
        ) as client:
            conversation = _Conversation(client, self.settings, messages)
            conversation.start()
            session.conversation_id = conversation.id
            try:
                yield conversation
            finally:
                conversation.stop_pending_turn()


class _Conversation:
    def __init__(self, client, settings: _Settings, messages: list[str]):
        self.client = client
        self.settings = settings
        self.messages = messages
        self.deadline = time.monotonic() + settings.timeout
        self.pending: str | None = None
        self.tools: set[str] = set()
        self.id = ""

    def _request(self, method: str, path: str, model: type[BaseModel] | None = None, **kwargs):
        import httpx

        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise ElevenLabsError("ElevenLabs conversation timed out")
        try:
            token = _provider_io.set(True)
            try:
                response = self.client.request(method, path, timeout=remaining, **kwargs)
            finally:
                _provider_io.reset(token)
            if not response.is_success:
                raise ElevenLabsError(f"ElevenLabs returned HTTP {response.status_code} for {path.split('/')[0]}")
            if time.monotonic() > self.deadline:
                raise ElevenLabsError("ElevenLabs conversation timed out")
            body = response.json()
            if not isinstance(body, dict):
                raise ValueError
            return model.model_validate(body, strict=True) if model else body
        except httpx.TimeoutException:
            raise ElevenLabsError("ElevenLabs conversation timed out") from None
        except httpx.HTTPError:
            raise ElevenLabsError("ElevenLabs transport error") from None
        except (ValueError, TypeError):
            raise ElevenLabsError("Invalid ElevenLabs response") from None

    def _check_tool(self, tool: dict) -> None:
        if tool.get("type") == "system" and tool.get("name") in {"end_call", "skip_turn", "language_detection"}:
            return
        if tool.get("type") != "client" or tool.get("expects_response") is not True:
            raise ElevenLabsError("Use a test copy with only response-enabled client tools; webhooks are not local")
        name = tool.get("name")
        if not isinstance(name, str) or not name:
            raise ElevenLabsError("Invalid ElevenLabs tool definition")
        self.tools.add(name)

    def start(self) -> None:
        # A Python mock cannot intercept server-side actions. Inspect the same branch we will run.
        settings = self.settings
        params = {"branch_id": settings.branch_id} if settings.branch_id else {}
        agent = self._request("GET", f"agents/{settings.agent_id}", params=params)
        snapshot = hashlib.sha256(json.dumps(settings.payload(), sort_keys=True).encode())
        try:
            if agent["agent_id"] != settings.agent_id or (
                settings.branch_id and agent.get("branch_id") != settings.branch_id
            ):
                raise ValueError
            config = agent["conversation_config"]["agent"]
            snapshot.update(json.dumps(config, sort_keys=True).encode())
            prompt = config["prompt"]
            builtins = prompt.get("built_in_tools") or {}
            if (
                (agent.get("workflow") or {}).get("nodes")
                or agent.get("procedures")
                or (config.get("subagent_config") or {}).get("agents")
                or prompt.get("mcp_server_ids")
                or prompt.get("native_mcp_server_ids")
                or any(v for k, v in builtins.items() if k not in {"end_call", "skip_turn", "language_detection"})
            ):
                raise ElevenLabsError("Use an isolated test agent without workflows, transfers, MCP or other actions")
            attached = prompt.get("tool_ids") or []
            if not isinstance(attached, list):
                raise ValueError
            if settings.tool_ids is None or not attached:
                for tool in prompt.get("tools") or []:
                    self._check_tool(tool)
            if settings.tool_ids is not None:
                if not set(settings.tool_ids).issubset(attached):
                    raise ElevenLabsError("Selected tool IDs must be attached to the test agent")
                attached = settings.tool_ids
            for tool_id in attached:
                if not isinstance(tool_id, str) or not tool_id.replace("_", "").replace("-", "").isalnum():
                    raise ValueError
                record = self._request("GET", f"tools/{tool_id}", params={"environment": settings.environment})
                if record["id"] != tool_id:
                    raise ValueError
                self._check_tool(record["tool_config"])
                snapshot.update(json.dumps(record["tool_config"], sort_keys=True).encode())
        except (KeyError, TypeError, AttributeError, ValueError):
            raise ElevenLabsError("Cannot verify the ElevenLabs test agent configuration") from None
        self.fingerprint = snapshot.hexdigest()
        created = self._request("POST", "conversations", _Created, json=settings.payload())
        self.id = created.conversation_id

    def stop_pending_turn(self) -> None:
        if self.pending:
            # The provider waits indefinitely for missing client results. Never mask a local exception.
            with suppress(Exception):
                self.deadline = time.monotonic() + 2
                self._request("POST", f"conversations/{self.id}/stop", json={"turn_id": self.pending})

    def events(self, session: Session) -> Iterator[Event]:
        calls = 0
        for index, text in enumerate(self.messages):
            yield Caller(type="caller", index=index)
            inputs = [{"type": "user_message", "content": [{"type": "text", "text": text}]}]
            seen_outputs = set()
            while True:
                turn = self._request("POST", f"conversations/{self.id}/messages", _Turn, json={"input": inputs})
                if self.pending and self.pending != turn.turn_id:
                    raise ElevenLabsError("ElevenLabs returned a different turn while waiting for tool results")
                self.pending = turn.turn_id if turn.status in {"requires_action", "in_progress"} else None
                if turn.error is not None or turn.status not in {"completed", "requires_action"}:
                    raise ElevenLabsError(f"ElevenLabs turn did not complete ({turn.status})")
                if bool(turn.required_actions) != (turn.status == "requires_action"):
                    raise ElevenLabsError("Inconsistent ElevenLabs turn status and tool requests")
                for output in turn.output:
                    if not output.text.strip() or (output.id and output.id in seen_outputs):
                        continue
                    seen_outputs.add(output.id)
                    yield Agent(type="agent", text=output.text)
                if not self.pending:
                    if not seen_outputs:
                        raise ElevenLabsError("ElevenLabs returned no agent text")
                    break
                calls += len(turn.required_actions)
                if calls > self.settings.max_tool_calls:
                    raise ElevenLabsError("ElevenLabs client tool budget exceeded")
                inputs = []
                for action in turn.required_actions:
                    if action.tool_name not in self.tools:
                        raise ElevenLabsError("ElevenLabs requested an unverified client tool")
                    yield ToolCall(
                        type="tool_call",
                        call_id=action.tool_call_id,
                        name=action.tool_name,
                        arguments=action.parameters,
                    )
                    value = session.tool_reply
                    try:
                        result = value if isinstance(value, str) else json.dumps(value, allow_nan=False)
                    except (TypeError, ValueError):
                        raise ElevenLabsError("Client tool must return a string or JSON-compatible value") from None
                    inputs.append(
                        {
                            "type": "client_tool_result",
                            "tool_call_id": action.tool_call_id,
                            "result": result,
                            "is_error": isinstance(value, dict) and value.get("status") == "error",
                        }
                    )
        yield End(type="end")
