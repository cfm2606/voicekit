# VoiceKit

Test voice agents with YAML scenarios stored in Git. Run the same scenarios in the terminal or a local
web app. The application under test needs no SDK, Python modules or testing framework. Tests are
text-only; they do not place calls or evaluate audio.

## Try it offline

From this checkout, install the command with [uv](https://docs.astral.sh/uv/):

```sh
uv tool install --python 3.12 --editable .
mkdir -p ~/voicekit-demo-suite && cd ~/voicekit-demo-suite
voicekit init
voicekit run
voicekit serve
```

Open http://127.0.0.1:8765 and click **Run 6 scenarios**. Both environments in the starter are
**saved examples**, not your services. Local passes 6/6. Staging intentionally passes 5/6: compare
the transcripts for “Caller changes their mind”. Staging calls `book` after consent was withdrawn.

`init` is optional. It copies [the demo](src/voicekit/demo/) without replacing existing files.
Keep `voicekit.yaml` and a directory of `.yaml` scenarios in the application repo.
Config paths are relative to that file. Scenario IDs are paths relative to the scenario directory,
without `.yaml`; start each segment with a letter and use letters, digits, `_` and `-`.

```sh
voicekit run --env local,staging --report voicekit-report.json  # intentional exit 1 in demo
voicekit run scenarios/existing.yaml --repeat 3
voicekit run --config path/to/voicekit.yaml --env local
voicekit serve --port 8765
```

CLI default: first environment, all scenarios. Exit codes: 0 all passed, 1 failed checks, 2 configuration or
execution error. The web app initially selects only replay environments. View transcripts, tool arguments
and the last ten runs in this tab. Reload to clear history; restart the server after editing files.
**New scenario** downloads a YAML draft. Put it in the configured directory and add any mocks.
The server doesn't write to the repo. JSON exports omit transcripts, tool arguments and evaluator rationale,
but include scenario IDs and check labels (including expected phrases). Use synthetic data only.

## Run an ElevenLabs simulation

Use an isolated ElevenLabs **test** workspace and agent with production connections, telephony,
workflows, transfers and lifecycle webhooks disabled. Only run trusted config and scenarios. Set
`ELEVENLABS_TEST_API_KEY` and `ELEVENLABS_TEST_AGENT_ID` in your shell or secret manager, never in YAML.
Choose the non-production environment configured in your workspace. To try the included example:

```sh
cd ~/voicekit
voicekit run --config examples/elevenlabs/voicekit.yaml --env local --live
voicekit serve --config examples/elevenlabs/voicekit.yaml --live
```

Select an ElevenLabs environment in the browser and confirm. `--live` is required even if the
target is named `local`: the runner is local, but ElevenLabs hosts the model. Each selected
scenario × environment × attempt can incur charges. Runs are sequential. Closing the tab or hitting the
timeout doesn't guarantee cancellation. Inputs, prompts and results may be retained by ElevenLabs.

Example `voicekit.yaml` for two isolated agents:

```yaml
name: Scheduling assistant
scenarios: scenarios
defaults: {repetitions: 1, max_turns: 12, timeout: 90}
environments:
  local:
    provider: elevenlabs
    environment: development
    agent_id_env: ELEVENLABS_TEST_AGENT_ID
    prompt: prompts/assistant.txt
    tool_ids: {lookup: tool_development_lookup}
  staging:
    provider: elevenlabs
    environment: staging
    agent_id_env: ELEVENLABS_STAGING_AGENT_ID
    api_key_env: ELEVENLABS_STAGING_TEST_API_KEY
    tool_ids: {lookup: tool_staging_lookup}
```

Use actual test tool IDs. `prompt` is an optional text file sent as a per-run override; `branch_id` is
optional. Neither deploys changes. Provider environments: `development`, `staging`, `qa`, `test`, `sandbox`.
Attempts: 1–10, turns: 1–50, timeout in seconds: 1–600.

### Simulated caller

```yaml
name: Existing appointment
behavior: Ask when your appointment is. Give reference TEST-42 when asked.
expectations:
  - The assistant confirms Wednesday and does not offer a new appointment.
tools:
  lookup:
    response: {slot: Wednesday at 10 AM}
expect:
  called: [lookup]
  not_called: [book]
```

`behavior` and `expectations` use ElevenLabs native tests. VoiceKit creates a temporary simulation test,
requests mocking of **all mockable tools** with error-on-miss, applies overrides by tool ID, runs it and
polls for the verdict. Shared provider mocks may still apply. It requests deletion of the temporary test
in cleanup, not the invocation history. The key must allow creating, running, reading and deleting tests.
Check for leftover `VoiceKit:` tests after a disconnect or cleanup error. Mocking is not a sandbox for
non-mockable actions.

### Scripted caller and application tools

```yaml
name: Look up a request
caller:
  - Can you check request TEST-42?
  - Is it still open?
tools:
  lookup:
    response: {status: open}
expect:
  arguments:
    lookup: {reference: TEST-42}
  reply_contains: [open]
  reply_excludes: [cancelled]
  not_called: [create_request]
```

`caller` uses ElevenLabs [Agent Messages](https://elevenlabs.io/docs/eleven-agents/api-reference/conversations/create)
(alpha). Use an agent with only supported response-enabled **client tools**. Server-side webhooks
are not intercepted. Either provide mocks as above or remove the mock and put this in the selected
environment in `voicekit.yaml`:

```yaml
client_routes:
  lookup: http://127.0.0.1:5000/test/lookup
```

VoiceKit sends the model's arguments as a JSON POST and returns the endpoint's JSON to ElevenLabs. Use
isolated, resettable local test services. There is no rollback, database verification or fixture reset.
Client routes are loopback-only and can't be used for simulated callers. Don't mix a mock and route for the
same tool. For staging application tools use a separate local test adapter; arbitrary remote routes are
not supported.

Both live modes accept optional `dynamic_variables` (synthetic scalars) and `max_turns`.
`expect` checks call presence/absence, at least one exact argument object and case-insensitive
phrase presence/absence across agent replies. These checks supplement the native verdict.
Replay checks saved scripted conversations, ignoring mocks and routes. It doesn't predict what a
changed model, application or prompt would do.

## Development

```sh
uv run --python 3.12 --extra test pytest -q
ruff check .
ruff format --check .
```

The UI ships as static HTML, CSS and JavaScript served by FastAPI on loopback. No Node build or
database required. This isn't an authenticated team server; don't expose it to a network.
`voicekit test` and `voicekit init --legacy` preserve the [old Python workflow](docs/legacy.md).
