# CLI and YAML v1

Install the checked-out project with `uv tool install --python 3.12 .` or `pipx install .`.
For an isolated wheel install, substitute a downloaded `.whl` file for the dot. `voicekit version`
prints the installed package version. Run `voicekit COMMAND --help` for flags.

| Command | Behavior |
|---|---|
| `init` | Copy the offline demo into an empty directory; refuse collisions |
| `validate` | Check syntax, paths, turn budgets, provider compatibility and replay alignment without credentials or network |
| `doctor` | Load the suite and check credential presence/format, not connectivity, permissions or balances |
| `list --tag regression` | Show matching IDs, names and tags |
| `run [id, file or directory]` | Run the first configured environment by default |
| `run --env local,staging --repeat 3` | Run each case three times per environment; compare pass rates to the first |
| `run --failed` | Select failing/error scenario IDs from the last saved run; compare across that batch's environments unless `--env` is set |
| `serve --port 8765` | Serve the current suite snapshot at 127.0.0.1 only; reload the browser for new history, restart for new files |
| `projects [folder]` | Open a local project library on port 8766. Defaults to `~/voicekit-projects`. |

`list`, `validate`, `doctor`, `run`, `serve` accept `--config path/to/voicekit.yaml`.
`list`, `run` and `validate` accept selectors and `--tag`. `doctor` and `validate` default to all
configured targets; use `--env` and a compatible subset for mixed suites.
`run`, `serve` and `projects` default to offline use. Add `--live` to permit network access.
The UI also asks for confirmation. Runs are sequential. Closing the tab doesn't cancel a run.

## Projects and agents

Run `voicekit projects` and visit [the library](http://127.0.0.1:8766). Choose **Create project**
or the **+** next to Projects, then **Add agent**. On narrow screens, open the project menu
beside the VoiceKit logo. Select an agent to see its environment profiles, scenario checks and
recent runs. After a run, select a result to see the checks and conversation for that environment.
The transcript highlights prohibited tool calls.

For example, create **Support**, add **Inbound** with ElevenLabs, and choose **stage** as the
local profile and provider environment if that is your exact test environment. Enter the branch ID
if testing a specific branch. Store the agent ID and key in your shell or secret manager under
the variable names shown. Use **Environments** to review these names or add a comparison profile.
Use **New scenario** to describe the caller and success criteria.
See [provider setup](providers.md) before enabling live runs.

Add an **Offline demo** agent with the replay provider to try the bundled scenarios immediately.
Extra replay scenarios require matching transcripts in that agent's replay files. Other providers
start with an empty scenario folder. Each agent remains an independent suite for CLI use.

```text
~/voicekit-projects/support/
  project.yaml
  agents/
    inbound/
      voicekit.yaml
      scenarios/
      .voicekit/history.sqlite3
    offline-demo/
      voicekit.yaml
      scenarios/
      transcripts/
```

```sh
voicekit validate --config ~/voicekit-projects/support/agents/inbound/voicekit.yaml
voicekit doctor --config ~/voicekit-projects/support/agents/inbound/voicekit.yaml
```

Save buttons write the selected YAML file directly and may replace its formatting and comments.
Keep prompts, transcripts and audio inside the agent folder. To import an existing suite, copy its
files into a new folder such as `support/agents/returns/` in an existing project. Use lowercase
letters, numbers and hyphens for folder IDs, `voicekit.yaml` for the config and `scenarios/` for cases.
Refresh after external edits. Stale tabs must reload before running or saving changed configurations.

Use `voicekit projects ~/another-library --port 8767` for a different folder or port. The
`--live`, `--no-history` and `--redact` flags apply to the entire library. The web app still asks
for confirmation before a network run.

### Import scenario files

Use **Import** in the project header to copy reviewed scenario definitions into the selected
agent. You can import offline. The folder in your application checkout can contain just the
scenarios, for example `tests/voicekit/inbound/scenarios/greeting.yaml`.

- Select up to 100 UTF-8 files, each at most 256 KiB. Use `.yaml` or `.yml`, one scenario per
  file, without YAML aliases. The filename stem becomes the scenario ID. Choose distinct
  names even when files come from different folders. Imports save as `scenarios/<id>.yaml`.
- VoiceKit checks all definitions and referenced local files before saving. Keep referenced
  prompt and audio fixtures in the local agent folder. A malformed file stops the batch.
  Run `voicekit validate --config path/to/voicekit.yaml --env stage` with your own profile name
  to check compatibility with the target provider.
- **New** files are added. **Unchanged** definitions keep their local formatting.
  For a matching ID with different content, **Replace local** is opt-in per file.
  Unselected local scenarios remain in place, including files removed from Git.
- Imports are snapshots. Pull and reimport to pick up changes. Editing a copy in VoiceKit
  leaves the checkout untouched. **Download scenario YAML** exports one saved definition,
  including any scenario-level prompt path, dynamic variables and mock data. Review these
  values before sharing. Comments and formatting can change.

## Configuration

```yaml
version: 1
name: Support agent
scenarios: scenarios
defaults: {repetitions: 1, max_turns: 12, timeout: 90}
environments:
  local:
    provider: replay
    file: transcripts/local.yaml
  staging:
    provider: elevenlabs
    environment: staging
    agent_id_env: ELEVENLABS_STAGING_AGENT_ID
    api_key_env: ELEVENLABS_STAGING_TEST_API_KEY
```

Paths are relative to the configuration. Give each environment a unique name. The scenario ID is
its relative path below `scenarios`, without `.yaml`. Organize by agent using subdirectories.
Each segment, tag and tool name must start with an ASCII letter and may contain letters, digits,
`-` or `_` (maximum 80 characters). Quote YAML booleans like `"yes"`, times and dates used as strings.
Duplicate keys and unrecognized fields are rejected. Repetitions: 1–10. Timeout: 1–600 seconds per attempt
(provider calls use the remaining budget, not a hard process kill). Caller turns: 1–50. Scripted drivers
allow at most 16 tool calls. Defaults are shown above.

## Scenario fields

`name` and one caller mode are required. `version` defaults to 1. Optional `tags`, `description`,
`max_turns`, `dynamic_variables` (ElevenLabs scalars), `parameters` (tool JSON schemas for chat),
`audio`, `tools` and `expect` are documented here and in the [provider guide](providers.md).

- `prompt` overrides the environment prompt for ElevenLabs, OpenAI and loopback HTTP. Use a
  nonempty UTF-8 file inside the configuration directory and a relative path. Replay uses saved text.
- `dynamic_variables` and `first_message` (ElevenLabs simulations only for the latter)
  override [environment settings](providers.md#configure-the-conversation). In the scenario editor,
  open **Agent settings for this scenario** to change these fields. Only use synthetic inputs.
- `caller`: ordered list of user messages. Supply a deterministic check or audio test.
- `behavior`: a simulated caller description; supply 1–30 natural-language `expectations`.
- `tools.NAME.response`: static JSON value returned on every request. Not a real side effect.
- `expect.called` / `expect.not_called`: lists of required/prohibited tool names.
- `expect.arguments`: mapping from tool name to exact argument object. At least one call must match.
- `expect.reply_contains` / `expect.reply_excludes`: case-insensitive substrings anywhere in an agent
  reply. Each required phrase must appear within one reply; all checks must pass.

For IDE completion associate `voicekit.yaml` with [the configuration schema](../schemas/voicekit-v1.schema.json)
and `scenarios/**/*.yaml` with [the scenario schema](../schemas/scenario-v1.schema.json). Runtime validation
also checks relationships between fields, files and targets that JSON Schema cannot express.

## Results

Exit codes: 0 passed, 1 failed expectation, 2 setup/transport/execution error. Errors outrank failures.
`--report PATH` writes JSON unless `--format json|junit|html` specifies otherwise. A format without a
path writes `voicekit-report.json`, `.xml` or `.html` in the current directory. Choose a dedicated output
path: files are replaced. The browser exports the full selected batch, not just the visible rows.
An environment below the first selected environment's pass rate for a case is flagged as a regression;
this is descriptive, not a statistical significance test.

History keeps the latest 50 batches per config filename in `.voicekit/history.sqlite3` next to the config.
Use `--no-history` to disable reads and writes, including `--failed`. Delete this database when no runner
is using it to clear local history for that directory. Reports and history store IDs, mode, tool names,
check outcomes, metrics, timings and safe error messages, not transcripts, mock values, tool arguments,
expected phrases or judge rationale. The browser can inspect live results in memory. `serve --redact`
hides conversation details in results; it does **not** hide the suite definitions from the editor.
