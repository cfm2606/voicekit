# Contributing

Start with a synthetic, reproducible case. Discuss new providers or breaking schema changes in an
issue first. Do not attach customer conversations, workspace credentials or private agent definitions.
By submitting changes you confirm you can contribute them under Apache-2.0.

```sh
uv venv --python 3.12
source .venv/bin/activate
uv pip install -e '.[test]' ruff mypy types-PyYAML playwright
python -m pytest -q
ruff check . --fix
ruff format .
mypy --check-untyped-defs src/voicekit
python scripts/schemas.py
python -m playwright install chromium
python scripts/browser_test.py
```

On Windows activate `.venv\Scripts\Activate.ps1`. Use a topic branch and explain the behavior before
and after your change. Include tests, docs and regenerated schemas if applicable. Do not add live keys
to CI. New features should work in both the CLI and local UI where applicable.

## Where to change behavior

`suite.py` loads YAML using a safe loader, validates the selected matrix and resolves input paths.
`cli.py` and `api.py` pass the same `Selection` to `execution.execute`. It runs the provider and
evaluates normalized evidence. `reports.py` handles summary-only exports and retention. The static
`web/` assets ship in the wheel; there is no Node build.

To add a provider:

1. Add a strict, discriminated target in `suite.py`. Reject unsupported modes during validation before
   a request. Read dedicated test credentials only when required. Never accept secrets in a scenario.
2. For scripted conversations implement `runner.Driver.events(session)`: yield `Caller` in order,
   `ToolCall` with a unique ID and JSON arguments, `Agent` replies, then `End`. Read `session.tool_reply`
   when the generator resumes. Keep transport, cancellation and response validation in `providers/`.
   For native simulation return normalized transcript and verdict instead of inventing client events.
3. Connect the target to `execution.py`, the UI profile choices and the provider reference. Preserve
   explicit live approval, budgets, isolated client routes and the shared evaluator.
4. Test success, missing permissions, unsupported capabilities, malformed replies, timeouts and output
   privacy using simulated transports or loopback services. Include a small YAML example.
