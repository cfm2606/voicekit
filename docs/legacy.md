# Legacy Python target and SDK reference

This describes the earlier `voicekit test` workflow, not the standalone YAML runner.
For new suites use the [current quickstart](../README.md).

Replay a synthetic conversation against your local tool handlers and check what the application actually did.
For example, if a lookup found an existing request, did completion still enqueue duplicate work?

VoiceKit defaults to **offline replay**. To test actual model decisions, use the optional ElevenLabs text
adapter with a persisted test agent. Neither mode streams audio or places phone calls.

## Test a real ElevenLabs agent

Use a **dedicated test workspace** with synthetic data and no production integrations. Live requests may incur
charges and be retained by the provider. The adapter uses the [Agent Messages API](https://elevenlabs.io/docs/eleven-agents/api-reference/conversations/create)
(currently alpha). Your account must support it. Use a test key with access to read the agent and its tools
and to create and message conversations. No agent deployment or editing permissions are needed.

From the library checkout, install the optional dependency. Set `ELEVENLABS_TEST_API_KEY` in your shell or
secret manager, not in a profile or source file. VoiceKit never falls back to `ELEVENLABS_API_KEY`.

```sh
python -m pip install -e '.[elevenlabs]' pytest
export ELEVENLABS_TEST_AGENT_ID="agent_your_test_agent"
export ELEVENLABS_TEST_ENVIRONMENT="development"  # use your configured test environment
VOICEKIT_LIVE=1 python -m pytest -q examples/test_elevenlabs_live.py
```

Start with an agent that answers a greeting without any tools. The smoke test requires `VOICEKIT_LIVE=1`;
the SDK itself goes live when you explicitly pass `ElevenLabs()` to `test_agent`. Every invocation starts
a new conversation; all caller turns within that invocation share it. The caller speaks first.

```python
from voicekit import test_agent
from voicekit.providers import ElevenLabs

result = test_agent(
    agent=ElevenLabs(),
    conversation=["My reference is sample-1.", "Which reference did I give you?"],
)
assert "sample-1" in result.replies[-1].lower()
```

### Exercise a local client tool

On the test agent, define a **client** tool named `lookup_request`, with a required string `reference`
and **Wait for response** enabled. Instruct the agent to call it before giving the request status.
Registering a Python handler does not add a tool to the hosted agent.

```python
from unittest.mock import Mock

from voicekit import test_agent
from voicekit.providers import ElevenLabs

lookup = Mock(return_value={"status": "found", "state": "open"})
result = test_agent(
    agent=ElevenLabs(dynamic_variables={"customer_name": "Example"}),
    conversation=["Is request sample-1 still open?"],
    tools={"lookup_request": lookup},
)
lookup.assert_called_once_with(reference="sample-1")
assert result.tool_called("lookup_request")
assert "open" in result.replies[-1].lower()
```

The model supplies keyword arguments. Your local handler's string or JSON result goes back into the same
conversation. Return `{"status": "error"}` to simulate a tool failure. Unexpected exceptions fail the test,
and VoiceKit attempts to stop an outstanding client-tool turn. An unbound tool is an error, not a mock success.
`result.replies` and `result.conversation_id` stay in memory. Generated text is **not** proof of an application
outcome. Pass `observe=` with a no-argument function returning `Observation` from local state if you need one.

### Test a prompt edit or use a file-based case

`ElevenLabs(agent_id="...", prompt=Path("prompt.txt").read_text())` can send an uncommitted prompt for
one conversation. Use `dynamic_variables` when the agent loads its instructions from a template variable.
The agent must allow any overrides. You can also use `ElevenLabs(config="profile.json")`. This is a
connection profile, **not** a full agent export. Example:

```json
{
  "environment": "development",
  "dynamic_variables": {"customer_name": "Example"},
  "max_turns": 5,
  "max_tool_calls": 4,
  "timeout": 45
}
```

Optional profile fields include `agent_id`, `branch_id`, `prompt`, `llm`, `language`, and `tool_ids`.
Explicit Python arguments take precedence over profile values, then environment variables. The default
environment is `development`; `prod` and `production` are refused. Default budgets are 10 caller turns,
16 client tool calls and 60 seconds for provider requests. In-process Python callbacks are not preempted.

For a project created with `voicekit init --legacy`, bind the corresponding response-enabled `lookup` client tool
on your test agent. Use a single case ID, not a group:

```sh
voicekit test demo/smoke --live
voicekit test demo/smoke --live --config profile.json
```

Each command is a separate, billable run. The CLI sends the case's caller messages instead of reading its
replay. It routes client tools to `target.py` and runs the same completion and outcome checks. The local
target prompt is **not** automatically uploaded; use the profile's `prompt` to override the hosted prompt.
Add `reply_contains: ["open"]` under `expect` for case-insensitive substring checks on agent messages.
Reports identify `mode: live` and include check results, not the messages. The CLI worker times out after
65 seconds. FastAPI stays offline; HTTP requests cannot opt into spending provider credits.

### Live boundaries

- The adapter checks the selected agent/branch before creating a conversation. Use a simple test agent without
  workflows, procedures, subagents, transfers, MCP or external actions. `end_call`, `skip_turn` and
  `language_detection` are allowed built-ins. Only response-enabled client tools are observable by the SDK.
- **Server webhooks are not intercepted.** Use a test copy with client tools. If the agent permits tool ID
  overrides, `tool_ids=[]` disables attached custom tools for a text-only check. A subset must contain only
  attached client tool IDs. There is no automatic retry with broader permissions.
- The preflight is not a sandbox. Check workspace-wide hooks, data retention, environment fallbacks and
  model integrations yourself. Do not change tools during a run. Only send synthetic prompts, variables,
  caller messages and tool results. Hosted conversations are not deleted automatically.

## Write an offline Python test (no project setup)

Install just the library and pytest into a Python 3.12+ environment:

```sh
python -m pip install -e /path/to/voicekit pytest
```

Save this as `test_requests.py` anywhere in your application's test suite and run `pytest -q test_requests.py`.
No `voicekit init`, YAML, JSON, `voice_tests/` directory, or server is needed.

```python
from unittest.mock import Mock

from voicekit import test_agent


def my_agent(message, tools):
    if message == "Can you check its status?":
        record = tools["lookup_request"](reference="demo-1")
        if record["open"]:
            return "already_exists"
        tools["create_request"]()
        return "created"


def test_existing_request():
    lookup = Mock(return_value={"open": True})
    result = test_agent(
        agent=my_agent,
        conversation=["I already submitted a request.", "Can you check its status?"],
        tools={"lookup_request": lookup, "create_request": Mock()},
    )

    assert result.tool_called("lookup_request")
    assert result.tool_not_called("create_request")
    assert result.outcome == "already_exists"
    lookup.assert_called_once_with(reference="demo-1")
```

Replace `my_agent` with a synchronous function or callable object that handles one caller message at a time.
The same callable receives every turn, so it can keep state. The last return value sets `result.outcome`:
use a string, `None`, or `Observation(outcome="queued", effects={"jobs": 1})` for measured `result.effects`.
`result.tool_calls` is an ordered tuple of names, including repeats. Only invocations through the provided
`tools` mapping are tracked. Use `Mock` for argument assertions. Exceptions propagate directly to pytest.

**This helper runs your Python code in-process.** It does not block network access or replace dependencies
inside your application. Inject local fakes and avoid live credentials. Use the project runner below for
isolated replay and JSON reports.

## Start a file-based project instead

Install VoiceKit into your application's Python 3.12+ development environment. Run `init` from the
application's root, not from the library checkout. Replace `/path/to/voicekit` with your local checkout.

```sh
python -m pip install -e '/path/to/voicekit[api]'
voicekit init --legacy
voicekit test             # all cases
voicekit test demo        # one agent and its subgroups
voicekit test demo/smoke  # one case
```

`init --legacy` creates a runnable `voice_tests/` directory and refuses to overwrite an existing one. The starter
uses only the core package; omit `[api]` if you don't need HTTP. Replace the demo bindings with your own
and commit `voice_tests/` alongside your application, not in VoiceKit. Ignore `voicekit-report.json` in Git.

## Try the standalone examples

From the directory containing this README:

```sh
python -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[api,test]'
cd examples
voicekit test
voicekit test existing-request
```

The seven example cases run against `sample_app.py`, a fictional service desk with an in-memory queue.
`confirmed-request` delivers the completion event twice and expects exactly one pickup job, not a completed order.
To see a failure, temporarily remove the `if job not in self.jobs:` guard in `Desk.complete` and unindent the
append. Run `voicekit test confirmed-request`, then restore the guard and run it again.

The CLI writes `voicekit-report.json` (override with `--report PATH`). Exit codes:
`0` all passed, `1` assertion failed, `2` missing evidence, invalid input, timeout, or runner error.
The report contains counts, status codes and a fingerprint of the rendered prompt and tool schemas, not the
raw prompt, tool payloads or transcript. Use non-sensitive identifiers and status labels.

## FastAPI

Start from the directory containing `voice_tests/` (your application or `examples/`).

```sh
uvicorn voicekit.api:create_app --factory --host 127.0.0.1 --port 8000
```

Open `http://127.0.0.1:8000/docs` or use another terminal. For a newly initialized project:

```sh
curl -sS http://127.0.0.1:8000/scenarios
curl -sS 'http://127.0.0.1:8000/scenarios?agent=demo'
curl -sS -X POST http://127.0.0.1:8000/agents/demo/runs
curl -sS http://127.0.0.1:8000/runs \
  -H 'Content-Type: application/json' \
  -d '{"scenario_id":"demo/smoke"}'
```

`POST /runs` returns one report. `POST /agents/{agent}/runs` runs the group in order and returns a list
of reports. HTTP 200 means the tests finished: check each `status` for `passed` or `failed`.
Unknown IDs return 404, invalid requests 422, and worker or configuration errors 500. Restart after adding cases.
Changes to existing scenarios, replays and target code are picked up on the next run.
Keep the API local: it is unauthenticated and intended for trusted development use.

## Connect a project

The starter pairs each case with a replay using the same relative path:

```text
voice_tests/
  target.py
  cases/demo/smoke.yaml
  replays/demo/smoke.json
```

1. Write a case using [the YAML example](examples/voice_tests/cases/existing-request.yaml).
   YAML `id` can be the filename stem (`smoke`) or full ID (`demo/smoke`). Reports and `session.scenario_id`
   always use the full ID. Use that ID in your target to select different agent bindings. Flat cases still work.
   Use letters, digits, underscores or hyphens per segment, starting with a letter. Exact case IDs take
   precedence over group names on the CLI.
   Specify expected tool names and statuses **in order** (omitting `tool_results` expects no tools), integer effect
   counts and a final outcome. Use synthetic fixtures only.
2. Write a [replay](examples/voice_tests/replays/existing-request.json) independently of the expectations. Use `caller`
   events with consecutive zero-based indexes into `caller`, `agent` events with `text`, and `tool_call` events
   with a unique `call_id`, `name` and `arguments`. Finish with `end` and optionally `deliveries` (1–3).
   Tool responses always come from the current application. They cannot be supplied in a replay.
3. Adapt [target.py](examples/voice_tests/target.py). `create_target(fixture, session)` returns a `Target` with a rendered
   prompt, a mapping of tool names to `Tool` bindings, a completion callback, and a function returning `Observation`.
   Bind the application's own Pydantic request models. `inject` maps request fields to `conversation_id`, `history`
   or `now`; a replay cannot override them. Use `session.now` as the fixture clock, not the system clock.
   `session.history` contains ordered turns and tool calls/results linked by `call_id`. Derive observations from
   captured state, not from the scenario's expectations.
4. Run `voicekit test` in that directory. The runner itself has no application imports or web framework dependency.
   Install the `api` extra for the HTTP interface and the example's in-process `TestClient`.

For pytest or another Python client, no server is needed:

```python
from voicekit import Project


def test_smoke():
    report = Project().run("demo/smoke")
    assert report.status == "passed", report.model_dump()
```

## Isolation

For offline replay, `Project`, the CLI and FastAPI use a fresh Python worker per case with a temporary home, no inherited application
credentials, a 15-second default timeout and a 256-event limit. The worker rejects Python socket connections,
DNS lookups and subprocess launches before importing `target.py`. This is an accident guard, **not a sandbox**:
native libraries can bypass it and files in the checkout are readable. Use only trusted targets, disable automatic
credential loading, and replace databases, queues and external clients with test doubles. Use OS isolation for a
hard network boundary. The lower-level `run(scenario, target, driver)` runs in the calling process without worker
protections.

Run the package's tests with `pytest` from this directory after installing the `api` and `test` extras.
The regular suite uses a simulated HTTP transport, never a real provider key.
