# Local voice agent testing: implementation plan

**Status: offline replay and opt-in ElevenLabs text testing implemented.** See the [quickstart](../README.md).
FastAPI exposes the same Python runner over HTTP. Neither the CLI nor the application under test needs to run
a web server. FastAPI remains offline; hosted testing requires the Python adapter or an explicit CLI flag.

## Developer experience

Change a prompt, tool definition, or handler in a local checkout. Before opening a pull request, run:

```sh
voicekit test
```

The command runs offline, requires no credentials, and never places a call.
It prints a result for each scenario, identifies the first failed check, and writes a machine-readable report.

```text
PASS  existing-request    Lookup found a match; no new work queued
FAIL  withdrawn-request   Expected 0 jobs after withdrawal; observed 1
      Rerun: voicekit test withdrawn-request
```

**What this proves:** the current configuration renders, tool requests reach the right application code, and the
application handles the conversation correctly. Replay cannot tell us what a model would say or which tool it would
choose after a prompt change. Test those decisions separately with an opt-in hosted run.

## First scenario: prevent a duplicate request

A verified caller says they already submitted a request. The application should look it up, recognize the existing
record, and avoid creating a second one, even if a simulated post-call summary incorrectly recommends creating one.

```yaml
version: 1
id: existing-request
fixture: verified-caller-with-open-request
caller:
  - "I already submitted a request. Can you check?"
expect:
  tool_results:
    - name: lookup_request
      status: found
  effects:
    jobs_queued: 0
  outcome: already_exists
```

Keep scripted agent turns and tool requests in a separate synthetic replay file keyed by scenario ID. Never generate
the replay from `expect` or replay a saved success response in place of executing the handler.

## Library boundary

Expose `run(scenario, target, driver) -> result`. The CLI and FastAPI both call this function. Keep assertions and
application logic out of the HTTP routes. The application under test can use any framework.

| Component | Responsibility |
|---|---|
| Runner | Load scenarios, enforce limits, collect events, evaluate assertions, and report results. |
| Driver | Supply agent events from a replay or, later, a hosted conversation. Translate provider-specific messages here. |
| Target | Render the current agent configuration, invoke local tools, process call completion, and expose observed effects. |

The library ships with a fictional example and no application imports. Each consuming project owns its target,
fixtures, tool bindings, and business rules. Changing the provider or model should not require rewriting scenarios.

Run `voicekit init` in the consuming project. Keep `voice_tests/target.py`, `voice_tests/cases/<id>.yaml`, and
`voice_tests/replays/<id>.json` together. An ID can include agent folders: `voicekit test demo` runs the whole
group and `voicekit test demo/smoke` runs just one case. Link every tool request to its result by call ID and preserve event order
so a failure can identify the exact turn where behavior diverged.

## Worked example: catch a duplicate before opening a pull request

Run the following commands from `examples/` in the library checkout. These seven fictional cases are separate
from the minimal `demo/smoke` case created by `voicekit init`.

Suppose a change to the completion handler accidentally queues a second request. Save the scenario above as
`voice_tests/cases/existing-request.yaml`. The project target in `voice_tests/target.py` seeds one open request,
binds `lookup_request` to the local handler, and replaces the job queue with an in-memory recorder.

The matching `voice_tests/replays/existing-request.json` supplies the interaction, not its result:

```json
[
  {"type": "caller", "index": 0},
  {"type": "tool_call", "call_id": "t1", "name": "lookup_request", "arguments": {}},
  {"type": "end"}
]
```

The runner takes `caller[0]` from the scenario, executes the tool for the verified caller, and passes the result
to the completion handler. It then checks the queue. Here are three ways to run that same case.

### From the terminal

```sh
voicekit test existing-request
```

```text
FAIL  existing-request
  PASS  lookup_request.status   found
  FAIL  jobs_queued             expected 0, observed 1
```

### From FastAPI

Start the optional API from `examples/`:

```sh
uvicorn voicekit.api:create_app --factory --host 127.0.0.1 --port 8000
```

Open `http://127.0.0.1:8000/docs`, select **POST /runs** → **Try it out**, and submit the scenario ID.
Alternatively, in another terminal:

```sh
curl -sS http://127.0.0.1:8000/runs \
  -H 'Content-Type: application/json' \
  -d '{"scenario_id":"existing-request"}'
```

Example response, abbreviated:

```json
{
  "scenario_id": "existing-request",
  "mode": "offline",
  "status": "failed",
  "checks": [
    {"name": "lookup_request.status", "expected": "found", "actual": "found"},
    {"name": "jobs_queued", "expected": 0, "actual": 1}
  ]
}
```

HTTP `200` means the run completed. The report's `status` says whether the test passed.

### From pytest, without starting a server

```python
from fastapi.testclient import TestClient
from voicekit.api import create_app


def test_existing_request_does_not_queue_duplicate():
    with TestClient(create_app()) as client:
        response = client.post("/runs", json={"scenario_id": "existing-request"})

    assert response.status_code == 200
    report = response.json()
    assert report["status"] == "passed", report["checks"]
```

This test fails with the example response. Fix the completion handler and rerun it. The observed job count
should drop to zero without changing the scenario or replay.

## Build order

### 1. Run one scenario offline

- [x] Create a small Python package with a CLI and pytest tests. Safely load versioned YAML and reject unknown fields.
- [x] Give each run fresh synthetic state, a fixed clock, and a unique conversation ID. Block Python socket connections
      before loading application code. Replace external stores, queues, and services with local substitutes.
- [x] Render the prompt and tool definitions from the working tree, including uncommitted edits. Fail on unresolved
      variables or missing tool bindings. Do not maintain a second copy of the tool schemas.
- [x] Replay caller and agent turns in order. Resolve session-supplied arguments such as conversation ID and history
      from the session, validate the request, and invoke the real handler through an in-process test client.
- [x] Feed the actual tool result into completion processing. Capture state changes and queued work without
      executing external actions. Check the final outcome, not just the HTTP response.

**Acceptance check:** deliberately break a tool argument, then introduce a duplicate enqueue in the example.
Each change must fail the scenario for the right reason. Restoring the example must make it pass.

### 2. Cover the smallest useful regression set

| Scenario | Required evidence |
|---|---|
| Existing request found | Correct record returned; zero new jobs. |
| Caller not verified | A premature tool call reveals no record and performs no protected lookup. |
| No match or lookup unavailable | Distinguish the two results; flag for review without creating a duplicate. |
| Caller withdraws or selects an unoffered option | No job, even if the simulated summary says yes. |
| Caller explicitly confirms an offered option | One job for that exact option, even after processing completion twice. Queued is not completed. |

Include the positive case so a broken runner that never queues anything cannot pass.

### 3. Make it useful before every pull request

- [x] Support the full suite and a single scenario by ID. Use the same command locally and in CI.
- [x] Write a versioned JSON report with scenario ID, execution mode, configuration fingerprint, checks, and safe
      expected/actual differences. Exclude secrets, raw transcripts, and tool payloads by default.
- [x] Exit `0` only when every required check passed, `1` for assertion failures, and `2` for invalid configuration,
      no matching scenarios, timeouts, or missing evidence. Never count an ignored event as a successful action.
- [x] Verify a clean install can run the fictional example twice without network access, credentials, or private code.
- [x] Connect the example application target. Change a local handler to return the wrong outcome, verify the command
      catches it, then restore the handler and verify it passes without a deployment or library change.
- [ ] Connect a consuming application's own fixtures and handlers in its private target module.

### 4. Expose the runner through FastAPI

- [x] Provide `voicekit.api:create_app` as an optional app factory. Discover trusted scenarios in `voice_tests/`
      at startup. Accept only a registered scenario ID, never a file path, arbitrary URL, or credentials.
- [x] Define Pydantic request and report models. Keep `POST /runs` synchronous and offline; return `404` for an
      unknown ID and `422` for malformed input. Each run must get a fresh target and isolated fixture state.
- [x] Use `TestClient` to verify that the API and CLI agree on passing and failing cases, including the observed
      effects. Run the same case twice to check that state does not leak between requests.

## Hosted text testing

Use `test_agent(agent=ElevenLabs(), ...)` or `voicekit test demo/smoke --live` with an isolated test agent.
The driver sends synthetic caller messages and executes client tools locally. Use per-conversation overrides
for supported configuration changes. Keep credentials and environment selection outside scenario files.

If the provider requires mocked responses, replay its observed requests locally and compare results. Label this
as a comparison, not an end-to-end run: the model did not receive the local response. Report a full integration
only when the actual local result went back into the same conversation.

Defer audio, telephony, model-based grading, additional providers, and a dashboard until the first suite reliably
catches regressions. A future dashboard can consume the same scenario and result formats.
