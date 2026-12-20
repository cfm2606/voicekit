# Security and privacy

The current alpha is the supported line. Please report security concerns privately through
[GitHub private vulnerability reporting](https://github.com/cfm2606/voicekit/security/advisories/new).
If unavailable, ask the maintainer for a private channel without revealing details in an issue.
Include the affected version, impact and a minimal synthetic reproduction. Never include API keys,
private prompts, customer data or live transcripts. Rotate any credential accidentally disclosed.

- Treat config, scenarios, prompts, audio, transcripts and local HTTP services as trusted project inputs.
  Review changes before enabling `--live`. Never run untrusted checkouts with secrets in the environment.
- Bind only to loopback. The UI has no user authentication and exposes scenario definitions to local
  clients. Do not share the port, proxy it to a network or run it on a shared machine.
- `voicekit projects` enables local writes to the selected library. Use a dedicated directory and
  review agent configuration and mock routes before starting with `--live`. Every agent uses the same
  server process and can reference credentials from its environment. Use separate processes for
  different trust boundaries. `voicekit serve` keeps the single-suite download-only editor.
- Use dedicated non-production agents, accounts, databases and minimal permissions. Network approval
  is not a sandbox. Verify lifecycle hooks, tool bindings and downstream effects yourself. Providers may
  retain prompts, conversation data and tool results. See [data flow](docs/providers.md).
- No telemetry. Saved summaries still contain IDs, tool names, timings and errors. Keep them private.
  Use `--no-history` and `serve --redact` where appropriate. See [retention](docs/usage.md).
- Only run offline tests in pull request workflows. Package publication uses a separate tag-only
  workflow with PyPI Trusted Publishing; no permanent registry token belongs in GitHub or source files.
