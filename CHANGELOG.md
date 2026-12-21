# Changelog

## Unreleased

- Import multiple scenario YAML files into an agent, review local changes before replacing
  files, and download individual scenarios to share through Git.
- Add `voicekit projects` to create and switch between local projects and agents, with separate
  settings, scenarios and run histories. Save changes directly in the project library.
- Compare attempts by environment and see prohibited tool calls highlighted in the transcript.
  Switch projects from a compact menu on narrow screens.
- Support custom non-production ElevenLabs environment names and shared dynamic variables.
- Override prompt files per scenario and set opening messages for ElevenLabs simulations in YAML or the browser.

## 0.1.0a1 — initial alpha

- One YAML v1 runner for the CLI and browser, with an offline comparison demo.
- Validation, environment diagnostics, scenario listing, tag filters and failure reruns.
- SQLite summaries, pass-rate comparisons, JSON, JUnit and standalone HTML reports.
- Visual scenario and environment draft editing with validated YAML downloads.
- Experimental ElevenLabs native simulations and scripted calls, OpenAI text and local HTTP agents.
- Instrumented HTTP audio fixtures with noise, silence, interruption timing and transcription checks.
- Removed the pre-release SDK, Python targets, `voicekit test` and `init --legacy`. Use `voicekit run`
  and declare tool mocks or loopback routes in YAML instead.

Hosted integrations have simulated protocol tests, not provider certification.
