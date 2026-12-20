# VoiceKit

**Test a voice agent before a real caller finds the regression.**

Describe a conversation in YAML, run it from a terminal or a local web app, and check what the agent
said **and what it did**. Compare environments, inspect tool arguments, and export results for CI.
No SDK or test framework in your application. Independent project, not affiliated with any voice provider.

**Alpha · Python 3.12+ · Apache-2.0** — Hosted providers are experimental. The demo works offline.

## Try a regression in under a minute

From a clone of this repository, install with [uv](https://docs.astral.sh/uv/):

```sh
uv tool install --python 3.12 .
mkdir voicekit-demo
cd voicekit-demo
voicekit init
voicekit validate
voicekit run
voicekit serve
```

Open **http://127.0.0.1:8765** and run both environments. No accounts, API keys, or external requests.
Both targets are saved examples. Click the failure and compare the last two turns:

| Caller changes their mind | Local replay | Staging replay |
|---|---|---|
| Caller | Actually, please don’t book anything. | Actually, please don’t book anything. |
| Next tool | None | `book({"slot":"Monday at 2 PM"})` |
| Reply | Of course. I haven't booked anything. | You're confirmed for Monday at 2 PM. |
| Suite result | **6/6 passed** | **5/6 passed** |

The broken staging example is intentional. Reproduce it without a browser:

```sh
voicekit run --env local,staging --tag regression --format html
voicekit run --failed --format junit
```

Both commands exit 1. Open `voicekit-report.html` or use `voicekit-report.xml` in CI.

## Write a scenario

Put `voicekit.yaml` and a `scenarios/` directory in your application or a dedicated QA repository.
`init` only creates the demo. For a real test, choose a provider and replace the example configuration.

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

Script exact turns with `caller`, or use `behavior` and `expectations` for an ElevenLabs simulated caller.
In the browser, **New scenario**, **Edit scenario**, and **Environments** download validated YAML.
Review and save it in the project, then restart the server. VoiceKit does not silently rewrite your files.

## Choose the right test

| Target | What it exercises | Example |
|---|---|---|
| Replay | Deterministic assertions on a saved transcript, not a new model decision | [Demo](src/voicekit/demo/) |
| ElevenLabs | Agent Messages with client tools, or native simulations with provider evaluation | [Greeting](examples/elevenlabs/) · [Scenario overrides](examples/context/) |
| OpenAI | A scripted text model and declared tools via Chat Completions | [Comparison](examples/compare/) |
| Loopback HTTP | A local agent, including instrumented WAV tests | [Protocol](docs/providers.md) |

Network runs require `--live`, even for localhost. They can cost money, disclose inputs to providers or
trigger writes. Use synthetic data, trusted suites, test credentials and isolated services. Do not point
at production. VoiceKit doesn't dial a phone or automatically sandbox your endpoints.

To try ElevenLabs from the checkout, configure `ELEVENLABS_TEST_AGENT_ID` and `ELEVENLABS_TEST_API_KEY`
in the shell or secret manager. Read the [provider requirements](docs/providers.md) first.

```sh
voicekit doctor --config examples/elevenlabs/voicekit.yaml --env local
voicekit run --config examples/elevenlabs/voicekit.yaml --env local --live
```

## Reference

- [CLI, configuration, checks and retention](docs/usage.md)
- [Providers, local app tools and audio measurements](docs/providers.md)
- [Compatibility, CI and release process](docs/releases.md)
- [Architecture and adding providers](CONTRIBUTING.md)
- [Security and private reporting](SECURITY.md) · [Roadmap](ROADMAP.md) · [Changelog](CHANGELOG.md)
- [Apache License 2.0](LICENSE)
