import base64
import io
import json
import wave
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread
from xml.etree import ElementTree as ET

import httpx
import pytest
import yaml
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator

from voicekit.api import workspace
from voicekit.audio import Audio, Observation, measure, word_error_rate
from voicekit.cli import main
from voicekit.reports import history
from voicekit.runner import ReplayError
from voicekit.suite import Suite


@pytest.fixture
def demo(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert main(["init"]) == 0
    return Suite(Path("voicekit.yaml"))


def test_schemas_cover_starters():
    root = Path(__file__).resolve().parents[1]
    for kind in ("voicekit", "scenario"):
        schema = json.loads((root / "schemas" / f"{kind}-v1.schema.json").read_text(encoding="utf-8"))
        Draft202012Validator.check_schema(schema)
        validator = Draft202012Validator(schema)
        for directory in [root / "src/voicekit/demo", *(root / "examples").glob("*/")]:
            files = [directory / "voicekit.yaml"] if kind == "voicekit" else (directory / "scenarios").glob("*.yaml")
            for file in files:
                validator.validate(yaml.safe_load(file.read_text(encoding="utf-8")))


def test_offline_cli(demo, capsys):
    for command in ("version", "validate", "doctor"):
        assert main([command]) == 0
    assert main(["list", "--tag", "consent"]) == 0
    assert "change-of-mind" in capsys.readouterr().out
    assert main(["run", "--tag", "regression", "--env", "local,staging", "--format", "junit"]) == 1
    root = ET.parse("voicekit-report.xml").getroot()
    assert root.attrib["tests"] == "4" and root.attrib["failures"] == "1"
    assert main(["run", "--failed", "--format", "html"]) == 1
    report = Path("voicekit-report.html").read_text(encoding="utf-8")
    assert "Regression: change-of-mind" in report and "booking #" not in report
    assert len(history(demo)) == 2
    assert main(["run", "--no-history"]) == 0
    assert len(history(demo)) == 2


def test_saved_and_redacted_browser_results(demo):
    headers = {"X-VoiceKit": "workspace"}
    with TestClient(workspace(demo, redact=True), base_url="http://127.0.0.1") as web:
        response = web.post(
            "/api/runs", headers=headers, json={"scenarios": ["existing"], "environments": ["local"], "repetitions": 1}
        )
        assert response.status_code == 200 and response.json()[0]["transcript"] == []
        data = web.get("/api/suite").json()
        assert "TEST-42" not in json.dumps(data["history"])
        assert "transcript" not in data["history"][0]["results"][0]
        config = web.post("/api/config", headers=headers, json=data["config"])
        assert yaml.safe_load(config.text) == data["config"]


@pytest.mark.parametrize("field", ["version: 2", "version: 1\nversion: 1", "tags: [123]", "typo: true"])
def test_rejects_invalid_inputs(demo, field):
    Path("scenarios/check.yaml").write_text(f"name: Invalid\ncaller: [Hi]\nexpect: {{called: [tool]}}\n{field}")
    assert main(["validate"]) == 2


def test_hosted_preflight_and_tool_exchange(demo, monkeypatch, capsys):
    Path("voicekit.yaml").write_text("environments:\n  ai: {provider: openai, model: gpt-4.1-mini}\n")
    Path("support.txt").write_text("Use the lookup tool.")
    with Path("scenarios/existing.yaml").open("a") as scenario:
        scenario.write("prompt: support.txt\n")
    monkeypatch.delenv("OPENAI_TEST_API_KEY", raising=False)
    assert main(["validate"]) == 0
    assert main(["doctor"]) == 2
    assert main(["run", "existing", "--live"]) == 2
    requests = []

    def handle(_, req):
        assert req.url.host == "api.openai.com"
        assert req.headers["authorization"] == "Bearer synthetic"
        payload = json.loads(req.content)
        assert payload["messages"][0] == {"role": "system", "content": "Use the lookup tool."}
        requests.append(payload)
        if len(requests) == 1:
            assert payload["tools"][0]["function"]["name"] == "lookup"
            call = {
                "type": "function",
                "id": "one",
                "function": {"name": "lookup", "arguments": '{"reference":"TEST-42"}'},
            }
            message = {"role": "assistant", "tool_calls": [call]}
        else:
            assert "Wednesday" in payload["messages"][-1]["content"]
            message = {"role": "assistant", "content": "Wednesday"}
        return httpx.Response(200, json={"choices": [{"message": message}]})

    monkeypatch.setenv("OPENAI_TEST_API_KEY", "synthetic")
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", handle)
    assert main(["run", "existing"]) == 2 and not requests
    assert main(["run", "existing", "--live"]) == 0 and len(requests) == 2
    assert "synthetic" not in str(capsys.readouterr())


def test_audio_over_real_loopback(demo):
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            requests.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(
                json.dumps(
                    {
                        "choices": [{"message": {"role": "assistant", "content": "Hello"}}],
                        "observation": {
                            "transcript": "Test please",
                            "speech_end_ms": 2000,
                            "reply_start_ms": 2300,
                            "prior_reply_stop_ms": 650,
                            "spoke_during_silence": False,
                        },
                    }
                ).encode()
            )

    with wave.open("input.wav", "wb") as wav:
        wav.setparams((1, 2, 8000, 0, "NONE", ""))
        wav.writeframes(bytes(16000))
    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            Path("voicekit.yaml").write_text(
                f"environments:\n  test: {{provider: http, endpoint: 'http://127.0.0.1:{server.server_port}/chat'}}"
            )
            path = Path("scenarios/voice.yaml")
            path.write_text("""name: Audio
caller: [Test please]
audio:
  file: input.wav
  noise_amplitude: 150
  silence_ms: 250
  max_response_ms: 400
  interrupt_at_ms: 500
  max_stop_ms: 200
  max_overlap_ms: 0
""")
            assert main(["run", "voice"]) == 2 and not requests
            assert main(["run", "voice", "--live"]) == 0
            assert "Test please" not in json.dumps(requests)
            with wave.open(io.BytesIO(base64.b64decode(requests[0]["audio"]["wav"])), "rb") as audio:
                assert audio.getnframes() == 10000
                assert any(audio.readframes(8000)) and not any(audio.readframes(2000))
            path.write_text(path.read_text().replace("max_stop_ms: 200", "max_stop_ms: 100"))
            assert main(["run", "voice", "--live"]) == 1
        finally:
            server.shutdown()
            thread.join()


def test_missing_audio_evidence_and_word_errors():
    assert word_error_rate("This, is a test.", "this was a test") == 0.25
    spec = Audio(file="input.wav", silence_ms=200)
    with pytest.raises(ReplayError, match="silence"):
        measure(spec, "hello", Observation(transcript="hello", speech_end_ms=0, reply_start_ms=50))
