# Compatibility and releases

VoiceKit uses PEP 440 versions. Alpha releases may change; scenarios and configs default to schema
version 1. Unsupported versions and unknown keys are rejected rather than silently ignored.
Reports have a separate version (`2` for JSON summaries). The Python modules, web endpoints and SQLite
layout are private implementation details. Back up scenarios in Git, not by copying the history database.

Before 1.0 we require a published migration path for breaking YAML changes, repeatable tests across the
supported Python/OS matrix, and evidence from at least two real hosted integrations. From 1.0, preserve
existing successful v1 inputs and CLI flags within a major version; deprecate before removal and document
breaking changes in the changelog. These guarantees do not cover third-party provider API changes.

## Consumer CI

Install a reviewed wheel and run `voicekit validate` then `voicekit run --env local --format junit
--no-history` against a replay target. Collect `voicekit-report.xml` even on failure. Never load untrusted
PR content in a job with provider credentials. Keep live jobs manual, budgeted and isolated.

## Maintainer checklist

1. Verify distribution rights, name, package ownership, history, dependencies and examples. Review the
   diff and ensure CI passes for the exact commit. Check the changelog, schemas and compatibility notes.
2. Use `uv build` and `twine check --strict dist/*` in a clean checkout. Install the wheel in an empty
   environment and run the quickstart. Smoke-test the web app. Document any outstanding live tests.
3. Tag the approved commit `v` plus its exact Python version. Create a GitHub prerelease for alpha
   versions and attach the wheel and source distribution. Never replace a published version.
4. Configure the [PyPI pending publisher](https://pypi.org/manage/account/publishing/) for `voicekit`,
   GitHub owner `cfm2606`, repository `voicekit`, workflow `release.yml`, environment `pypi`. Require
   reviewer approval and restrict the GitHub environment to release tags. Verify the distribution name
   is actually available; a registry lookup alone is not a reservation.
5. Dispatch `gh workflow run release.yml --ref v0.1.0a1` for the approved tag only. The workflow builds
   and tests separately from the OIDC publish job. Verify the published hashes, then try the exact
   version in a fresh `uvx` environment. No long-lived PyPI token is required.
