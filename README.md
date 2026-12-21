# VoiceKit

VoiceKit tests what a voice agent **says** and **does**. Write a conversation in YAML, run it
against one or more environments, and inspect the replies, tool calls, and arguments that explain
each result. Use the local web app to explore a failure or the CLI to run the same checks in CI.

**Alpha** · Python 3.12+ · [Apache 2.0](LICENSE) · Hosted providers are experimental

![VoiceKit comparing six offline scenarios. The staging agent calls book after the caller withdraws consent.](docs/voicekit.png)

## Try it offline

From the root of this checkout, install VoiceKit with [uv](https://docs.astral.sh/uv/) and start
the project library.

```sh
uv tool install --python 3.12 .
voicekit projects
```

1. Open [VoiceKit Projects](http://127.0.0.1:8766) and choose **Create project**.
   If you already have projects, use the **+** beside **Projects**.
2. Choose **Add agent**, give it a name, and select **Offline replay · demo**.
3. Leave both environments selected and click **Run 6 scenarios**.
4. Select **Caller changes their mind** and switch between **local** and **staging** in the details panel.

Both environments replay saved conversations. No API key or external request is needed.
The caller says “Actually, please don’t book anything.” The local agent stops. The staging agent
calls `book` and confirms the appointment. **Local passes 6/6 and staging passes 5/6.**
The failure is intentional.

## Organize your agents

A **project** groups related agents. Each **agent** has its own scenarios, environment profiles,
and run history. An **environment** tells VoiceKit which provider and settings to use for a run.

| Command | Use it for | How edits work |
| --- | --- | --- |
| `voicekit projects` | [Multiple projects and agents](http://127.0.0.1:8766) | Save YAML directly in the selected agent’s folder |
| `voicekit serve` | [One existing suite](http://127.0.0.1:8765) | Download YAML, review it, and restart after saving |

The library defaults to `~/voicekit-projects`. Run `voicekit projects ~/another-folder` to choose
a different location. On a narrow screen, open the project menu beside the VoiceKit logo to
switch agents. **Environments** edits the selected agent’s profiles. **New scenario** adds a test.

For example, creating a project named Support and an agent named Inbound gives you this layout
after saving a scenario and running a test.

```text
~/voicekit-projects/support/
  project.yaml
  agents/
    inbound/
      voicekit.yaml
      scenarios/
        greeting.yaml
      .voicekit/
        history.sqlite3
```

Use any agent’s `voicekit.yaml` with the CLI. `validate` checks files and provider compatibility
offline. `doctor` checks credential presence and format without contacting a provider.

```sh
voicekit validate --config ~/voicekit-projects/support/agents/inbound/voicekit.yaml
voicekit doctor --config ~/voicekit-projects/support/agents/inbound/voicekit.yaml
```

### Share scenarios with your team

Keep scenario YAML files in the application repository alongside the code they test. Each
teammate keeps their agent profiles, credentials and run history local.

1. Pull the latest changes in the application checkout.
2. In VoiceKit Projects, open the local agent, click **Import**, and select one or more
   files from a folder such as `tests/voicekit/inbound/scenarios/`.
3. Review the filenames. VoiceKit skips unchanged files. Check **Replace local** for any
   existing scenarios you want to update, then confirm the import.

To share an edit, use **Download scenario YAML** beside **Edit scenario**. Save the file
back to the checkout and review the Git diff before opening a pull request.

[Project setup](docs/usage.md#projects-and-agents) · [Import behavior](docs/usage.md#import-scenario-files)

## Choose a provider

| Target | What a test exercises | Example |
| --- | --- | --- |
| Replay | Checks against a saved transcript with matching caller turns | [Offline demo](src/voicekit/demo/) |
| ElevenLabs | Scripted text conversations with client tools, or native simulations with a provider verdict | [Simulated caller](examples/elevenlabs/) · [Prompt and variable overrides](examples/context/) |
| OpenAI | Scripted text conversations and tool calls through Chat Completions | [Model comparison](examples/compare/) |
| Loopback HTTP | A local chat endpoint, with optional instrumented WAV tests | [HTTP and audio protocol](docs/providers.md#openai-and-local-http) |

### Connect a test agent

1. Add an agent and choose the provider. Set the credential **variable names** in the form.
   Keep values in the shell or secret manager that launches VoiceKit.
2. For ElevenLabs, set the exact test environment and, if applicable, the branch ID. Verify tool
   bindings and webhook destinations. Missing environment values can fall back to production.
3. Add a scenario. Choose scripted caller messages or, for ElevenLabs simulations, describe the
   caller’s behavior and success criteria. Review the [provider requirements](docs/providers.md).
4. When ready, stop the offline server and restart it with `voicekit projects --live`.
   Confirm the selected agent and environments in the browser before running.

**Live mode applies to the entire library.** Network tests, including loopback HTTP, require
`--live`. They can send data to providers, incur charges, or trigger real actions. Use synthetic
inputs, test credentials, and isolated services. VoiceKit does not dial phone numbers or sandbox
your integrations.

To run the bundled ElevenLabs example directly from the checkout, set
`ELEVENLABS_TEST_AGENT_ID` and `ELEVENLABS_TEST_API_KEY`. Its `local` profile selects the
hosted `development` environment. Check the [configuration](examples/elevenlabs/voicekit.yaml)
before running the last command.

```sh
voicekit validate --config examples/elevenlabs/voicekit.yaml --env local
voicekit doctor --config examples/elevenlabs/voicekit.yaml --env local
voicekit run --config examples/elevenlabs/voicekit.yaml --env local --live
```

## Write a scripted scenario

This [demo scenario](src/voicekit/demo/scenarios/change-of-mind.yaml) checks that the agent looks
up availability, skips booking, and avoids saying “confirmed” after the caller changes their mind.

```yaml
version: 1
name: Caller changes their mind
tags: [regression, consent]
caller:
  - Could I come in on Monday?
  - Actually, please don’t book anything.
tools:
  availability:
    response: {slot: Monday at 2 PM}
  book:
    response: {status: confirmed}
expect:
  called: [availability]
  not_called: [book]
  reply_excludes: [confirmed]
```

For scripted agents, `tools` supplies mock responses. Replay reads the tool calls and replies
from a saved transcript. A new replay scenario needs a matching entry in each selected transcript.
For a simulated caller, use [`behavior` and `expectations`](examples/elevenlabs/scenarios/greeting.yaml).

## Run the demo from the terminal

After installation, start in a new directory. `voicekit init` creates a standalone offline suite.

```sh
mkdir voicekit-demo
cd voicekit-demo
voicekit init
voicekit validate
voicekit run
```

The default run checks the first environment, `local`. Compare both environments, then rerun only
the failed case and write a JUnit report.

```sh
voicekit run --env local,staging --tag regression --format html
voicekit run --failed --format junit
```

Both commands return `1` for the intentional failure. Open `voicekit-report.html`
or collect `voicekit-report.xml` in CI. Exit code `0` means all checks passed and `2` means a
setup or execution error. Reports and history contain summaries. Inspect full conversations in
the browser during the run session.

## Reference

- [CLI, YAML fields, checks, and history](docs/usage.md)
- [Providers, tools, and audio measurements](docs/providers.md)
- [Security and privacy](SECURITY.md)
- [Compatibility, CI, and releases](docs/releases.md)
- [Contributing and adding providers](CONTRIBUTING.md)
- [Roadmap](ROADMAP.md) · [Changelog](CHANGELOG.md) · [License](LICENSE)

VoiceKit is an independent project unaffiliated with the providers it supports.
