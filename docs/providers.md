# Providers and test isolation

Do not use real callers, production settings, credentials in YAML, or live integrations that cannot safely
be repeated. Review the workspace and service configuration, including webhooks, before `--live`.
Placeholders are examples. Only offline replay runs without explicit network approval.

## Replay

Set `provider: replay` and `file: transcripts/local.yaml`. The file maps scenario IDs to a sequence
of `{role: caller|agent|tool, text: ...}` lines. Use the tool name as text and optional `arguments: {...}`
for tool lines. The exact caller messages must match, and at least one reply is required.
This verifies saved evidence, not today's model, mock behavior or database. See the [demo](../src/voicekit/demo).

## ElevenLabs (experimental)

Use a dedicated test workspace with production integrations, transfers, workflows and lifecycle hooks
disabled. Set `environment` to the exact provider environment name, such as `stage` or `preview-42`.
Use 1–64 lowercase letters, digits, underscores or hyphens, starting with a letter. VoiceKit rejects
`prod` and `production`. The profile name used by `--env` is independent of this value.
VoiceKit passes the name through unchanged. Offline validation cannot check that the environment
exists. Verify every binding before a live run because [missing environment values can fall back
to production](https://elevenlabs.io/docs/eleven-agents/integrate/environment-variables).
The agent ID and key come from `agent_id_env` and `api_key_env` (defaults `ELEVENLABS_TEST_AGENT_ID`
and `ELEVENLABS_TEST_API_KEY`). `branch_id` and `prompt` (path to a prompt override) are optional.
The label `local` doesn't mean local inference. Prompts and responses may be retained by the provider.

**Scripted** tests use [Agent Messages](https://elevenlabs.io/docs/eleven-agents/api-reference/conversations/create).
Require access to read the test agent and its tools and create/message conversations. Only response-enabled
client tools are supported. Webhooks, MCP and unsupported system actions are rejected by preflight.
Mock or locally route each expected tool. An unexpected unbound call is an error, not a passing negative check.

**Native simulations** use `behavior` plus `expectations` as in [greeting.yaml](../examples/elevenlabs/scenarios/greeting.yaml).
The key must allow creating, running, reading and deleting tests. VoiceKit creates a temporary `VoiceKit:`
test per attempt and requests mocking of all mockable tools, with error-on-miss. Map mock names to the real
test tool IDs via `tool_ids: {lookup: tool_example}` in the environment. Shared provider mocks may apply.
No `client_routes` in this mode. Non-mockable operations are not sandboxed. On completion VoiceKit requests
deletion of that temporary test, not invocation history. Check the workspace after disconnects and timeouts.
Provider verdicts are supplemented by deterministic checks when requested.

### Configure the conversation

Set defaults on the environment and override them in individual scenarios. See the
[configuration](../examples/context/voicekit.yaml) and [scenario](../examples/context/scenarios/returns.yaml)
for a complete example. Run `voicekit validate --config examples/context/voicekit.yaml` offline.

- `prompt` points to a UTF-8 text file. The scenario file replaces the environment prompt.
- `dynamic_variables` combines the two mappings. Scenario values win for matching keys, including
  `false` and `0`. Use synthetic strings, numbers or booleans. Names beginning with `system__` or
  `secret__` are reserved.
- `first_message` overrides the opening line for native simulations. Use `""` to let the caller
  speak first. Scripted conversations start with the caller and reject this setting.

Omitting a setting at both levels keeps the agent's own behavior. VoiceKit sends simulation
overrides [for that test run](https://elevenlabs.io/docs/eleven-agents/api-reference/tests/run-tests).
It does not update the saved agent or run an application's call initialization code. For variable
instructions, generate synthetic prompt files before starting VoiceKit. Restart the UI after edits.

## OpenAI and local HTTP

`provider: openai` uses `model` and a dedicated key in `OPENAI_TEST_API_KEY` (override `api_key_env`).
This is a hosted **text model**, not a production phone agent. Only scripted turns are supported.
`provider: http` takes a fixed loopback `endpoint`, e.g. `http://127.0.0.1:5000/chat`. Both accept a
`prompt` file and use Chat Completions-style JSON. See [comparison](../examples/compare).

An HTTP endpoint receives POST `{"messages":[{"role":"user","content":"Hello"}]}` with conversation
history and optional `tools`. Return `{"choices":[{"message":{"role":"assistant","content":"Hi"}}]}`.
For a tool, return an assistant message with `tool_calls` containing objects like
`{"id":"c1","type":"function","function":{"name":"lookup","arguments":"{\"reference\":\"TEST-42\"}"}}`.
The runner appends a tool result with `tool_call_id` and sends the next request. Use unique IDs.
Declare each tool's argument schema under `parameters` in the scenario; otherwise an empty object schema
is offered. Validate all arguments in the application. Unexpected calls and missing replies are errors.

**Application tools:** in a scripted environment, `client_routes: {lookup: "http://127.0.0.1:5000/test/lookup"}`
routes `lookup` to a JSON POST instead of a scenario mock. Use one binding per name. The URL is fixed by
the local configuration, never chosen by the agent. Endpoints are loopback-only, without redirects,
provider authentication or environment proxies. Their JSON responses are sent to the agent. Use a local
test gateway for remote services. No automatic fixture reset or rollback.

## Instrumented audio (HTTP only)

```yaml
version: 1
name: Barge in during the greeting
caller: ["Please stop"]
audio:
  file: fixtures/stop.wav
  noise_amplitude: 100
  silence_ms: 500
  interrupt_at_ms: 750
  max_stop_ms: 300
  max_response_ms: 1200
  max_overlap_ms: 50
  max_word_error_rate: 0.1
```

Supply a synthetic mono PCM16 WAV inside the config directory, 8–48 kHz, up to 60 seconds. The runner
adds seeded uniform noise (amplitude in sample units) and appends zero samples. It sends base64 WAV in
`audio.wav`, `audio.silence_ms` and optional `audio.interrupt_at_ms` in the initial request. The sole
caller message is a reference, **not sent to the recognizer**. The instrumented endpoint plays the fixture,
schedules the interruption during its greeting if requested, and returns a regular reply plus:

```json
{"observation":{"transcript":"Please stop","speech_end_ms":1500,"reply_start_ms":2100,
 "prior_reply_stop_ms":900,"spoke_during_silence":false}}
```

Use one timeline in milliseconds. Report whether the agent spoke during the silence probe; when enabled
this must be false. Stop delay is the previous reply's stop time minus the scheduled interruption.
Response delay and overlap are the positive and negative parts of the new reply start minus caller speech end.
Word error rate is word edit distance divided by reference word count, case- and punctuation-insensitive
(default limit 0). Missing required observations are errors. `max_turn_ms` is the slowest whole chat turn,
including tools, not time to first audio. These are measurements from your instrumented adapter, not a
microphone, phone call or independent remote latency probe.
