"""Versioned inputs and safe-to-export evidence. Raw events never enter the report."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, JsonValue, StrictInt, StringConstraints

_SEGMENT = r"[a-zA-Z][a-zA-Z0-9_-]{0,79}"
Name = Annotated[str, StringConstraints(pattern=rf"^{_SEGMENT}$")]
ScenarioId = Annotated[str, StringConstraints(pattern=rf"^{_SEGMENT}(/{_SEGMENT})*$")]
Count = Annotated[StrictInt, Field(ge=0)]
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
Conversation = Annotated[list[Text], Field(min_length=1, max_length=100)]


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class ExpectedTool(Model):
    name: Name
    status: Name


class Expectations(Model):
    tool_results: list[ExpectedTool] = Field(default_factory=list)
    reply_contains: list[Text] = Field(default_factory=list)
    effects: dict[Name, Count]
    outcome: Name


class Scenario(Model):
    version: int = Field(ge=1, le=1)
    id: ScenarioId
    fixture: Name
    caller: Conversation
    expect: Expectations


class Caller(Model):
    type: Literal["caller"]
    index: Count


class Agent(Model):
    type: Literal["agent"]
    text: Text


class ToolCall(Model):
    type: Literal["tool_call"]
    call_id: Annotated[str, StringConstraints(pattern=r"^[a-zA-Z0-9_-]{1,256}$")]
    name: Name
    arguments: dict[str, JsonValue]


class End(Model):
    type: Literal["end"]
    deliveries: int = Field(default=1, ge=1, le=3)


Event = Annotated[Caller | Agent | ToolCall | End, Field(discriminator="type")]


class ToolResult(Model):
    status: Name
    data: dict[str, JsonValue] = Field(default_factory=dict)


class Observation(Model):
    outcome: Name
    effects: dict[Name, Count]


class Check(Model):
    name: str
    expected: str | int
    actual: str | int
    passed: bool
    turn: int | None = None


class Report(Model):
    version: Literal[1] = 1
    scenario_id: ScenarioId
    conversation_id: str
    mode: Literal["offline", "live"] = "offline"
    configuration_fingerprint: str | None = None
    status: Literal["passed", "failed", "error"]
    checks: list[Check] = Field(default_factory=list)
    error: str | None = None
