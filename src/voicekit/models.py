from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, JsonValue, StringConstraints

_SEGMENT = r"[a-zA-Z][a-zA-Z0-9_-]{0,79}"
Name = Annotated[str, StringConstraints(pattern=rf"^{_SEGMENT}$")]
ScenarioId = Annotated[str, StringConstraints(pattern=rf"^{_SEGMENT}(/{_SEGMENT})*$")]
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
Conversation = Annotated[list[Text], Field(min_length=1, max_length=50)]


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False, hide_input_in_errors=True)


class Caller(Model):
    type: Literal["caller"]
    index: int = Field(ge=0)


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


Event = Caller | Agent | ToolCall | End
