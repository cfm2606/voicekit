"""Scripted OpenAI Chat Completions and loopback-compatible agent adapters."""

import json
import time
from collections.abc import Iterator
from dataclasses import dataclass

import httpx

from ..audio import Observation, measure
from ..models import Agent, Caller, End, Event, ToolCall
from ..runner import ReplayError, Session
from ..suite import Case, HttpTarget, OpenAITarget


@dataclass
class Chat:
    target: OpenAITarget | HttpTarget
    case: Case
    prompt: str | None
    audio: dict | None
    deadline: float

    def events(self, session: Session) -> Iterator[Event]:
        headers = {}
        body: dict = {"messages": []}
        if isinstance(self.target, OpenAITarget):
            url = "https://api.openai.com/v1/chat/completions"
            headers["Authorization"] = "Bearer " + self.target.credentials()
            body["model"] = self.target.model
        else:
            url = self.target.endpoint
            if self.audio:
                body["audio"] = self.audio
        tools = self.case.tools.keys() | self.target.client_routes.keys()
        if tools:
            body["tools"] = [
                {
                    "type": "function",
                    "function": {
                        "name": name,
                        "parameters": self.case.parameters.get(name, {"type": "object", "properties": {}}),
                    },
                }
                for name in sorted(tools)
            ]
        messages = body["messages"]
        if self.prompt:
            messages.append({"role": "system", "content": self.prompt})
        with httpx.Client(trust_env=False, headers=headers) as client:
            for index, text in enumerate(self.case.caller or []):
                yield Caller(type="caller", index=index)
                # Never leak the expected transcription to an audio recognizer.
                messages.append({"role": "user", "content": "" if self.audio else text})
                start = time.monotonic()
                while True:
                    remaining = self.deadline - time.monotonic()
                    if remaining <= 0:
                        raise ReplayError("Agent request timed out")
                    response = client.post(url, json=body, timeout=remaining).raise_for_status().json()
                    if time.monotonic() > self.deadline:
                        raise ReplayError("Agent request timed out")
                    if body.pop("audio", None) and self.case.audio:
                        evidence = Observation.model_validate(response["observation"])
                        session.metrics.update(measure(self.case.audio, text, evidence))
                        messages[-1]["content"] = evidence.transcript
                    choice = response["choices"][0]
                    message = choice["message"]
                    calls = message.get("tool_calls") or []
                    expected_finish = "tool_calls" if calls else "stop"
                    if (
                        message["role"] != "assistant"
                        or choice.get("finish_reason", expected_finish) != expected_finish
                    ):
                        raise ReplayError("Incomplete agent response")
                    if message.get("content"):
                        yield Agent(type="agent", text=message["content"])
                    if not calls:
                        if not message.get("content"):
                            raise ReplayError("Missing agent reply")
                        session.metrics["max_turn_ms"] = max(
                            session.metrics.get("max_turn_ms", 0), round((time.monotonic() - start) * 1000)
                        )
                        messages.append({"role": "assistant", "content": message["content"]})
                        break
                    messages.append({"role": "assistant", "content": message.get("content"), "tool_calls": calls})
                    for call in calls:
                        function = call["function"]
                        if call["type"] != "function" or function["name"] not in tools:
                            raise ReplayError("Unexpected client tool")
                        yield ToolCall(
                            type="tool_call",
                            call_id=call["id"],
                            name=function["name"],
                            arguments=json.loads(function["arguments"]),
                        )
                        messages.append(
                            {
                                "role": "tool",
                                "tool_call_id": call["id"],
                                "content": json.dumps(session.tool_reply, allow_nan=False),
                            }
                        )
        yield End(type="end")
