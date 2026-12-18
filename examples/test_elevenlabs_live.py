"""Optional, billable smoke test. Uses an isolated test agent without required client tools."""

import os

import pytest

from voicekit import test_agent
from voicekit.providers import ElevenLabs


@pytest.mark.skipif(os.getenv("VOICEKIT_LIVE") != "1", reason="Set VOICEKIT_LIVE=1 to run a real conversation")
def test_hosted_agent_replies():
    result = test_agent(agent=ElevenLabs(), conversation=["Hello, what can you help me with?"])
    assert result.conversation_id
    assert result.replies and result.replies[-1].strip()
