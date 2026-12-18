from unittest.mock import Mock

import pytest
from pydantic import ValidationError

from voicekit import Observation, test_agent


def test_python_only_in_an_empty_directory(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    lookup = Mock(return_value={"open": True})
    tools = {"lookup": lookup, "create": Mock()}
    received = []

    def agent(message, bindings):
        received.append(message)
        if len(received) == 2:
            record = bindings["lookup"](received[0], include_pending=True)
            return "existing" if record["open"] else "missing"

    result = test_agent(agent=agent, conversation=["one", "two"], tools=tools)
    assert received == ["one", "two"]
    lookup.assert_called_once_with("one", include_pending=True)
    assert tools["lookup"] is lookup
    assert result.tool_called("lookup")
    assert result.tool_not_called("create")
    assert result.outcome == "existing"
    assert result.effects == {}
    assert not list(tmp_path.iterdir())


def test_repeated_calls_and_effects_are_local_to_the_run():
    def agent(message, tools):
        tools["read"]()
        if message == "confirm":
            tools["save"]()
        return Observation(outcome="done", effects={"writes": save.call_count})

    save = Mock()
    result = test_agent(agent, ["start", "confirm"], {"read": Mock(), "save": save})
    assert result.tool_calls == ("read", "read", "save")
    assert result.outcome == "done"
    assert result.effects == {"writes": 1}
    other = test_agent(lambda message, tools: None, ["hello"])
    assert other.tool_calls == ()
    assert other.outcome is None


def test_tool_failure_reaches_pytest():
    with pytest.raises(TimeoutError):
        test_agent(lambda message, tools: tools["read"](), ["hello"], {"read": Mock(side_effect=TimeoutError)})


@pytest.mark.parametrize("messages", [[], ["  "], [123], "hello", ["x"] * 101])
def test_invalid_conversation_fails_before_callbacks(messages):
    agent = Mock()
    with pytest.raises(ValidationError):
        test_agent(agent, messages)
    agent.assert_not_called()


def test_rejects_unawaited_callbacks():
    async def callback(*args):
        return "ok"

    with pytest.raises(TypeError, match="synchronous"):
        test_agent(callback, ["hello"])
    with pytest.raises(TypeError, match="synchronous"):
        test_agent(lambda message, tools: tools["read"](), ["hello"], {"read": callback})


def test_invalid_return_value_and_non_callable_tool():
    with pytest.raises(TypeError, match="must return"):
        test_agent(lambda message, tools: 42, ["hello"])
    with pytest.raises(TypeError, match="callable"):
        test_agent(Mock(), ["hello"], {"read": "not callable"})
