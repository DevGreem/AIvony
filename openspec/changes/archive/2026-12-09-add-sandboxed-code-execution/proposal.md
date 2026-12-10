# Proposal

## Why

Some claims can only be checked by running the authors' code, and the competition explicitly asks the system to check code when it is supplied. The current slice never executes anything: every code-dependent claim is `Cannot be assessed` with `execution_disabled`. That is honest but leaves a whole evidence class unused.

Execution is also the highest-risk capability in the project. It must be opt-in, disclosed, bounded, and unable to read keys or quarantined material.

## What Changes

- Add `--allow-exec` / `--no-exec`; execution is **off by default** and the choice is recorded in the run manifest and the dossier.
- Add a sandbox with a temporary directory, a timeout, a size cap, an environment allowlist with no API keys, and network off by default. Use Docker with `--network=none` when available; the process tier is disclosed as not a security boundary.
- Add the closed inspector tool set: `read_data_slice`, `fetch_resource` when the resolver is enabled, and `run_code` only when consent is granted. A cap of 12 tool calls, 120 seconds, 100 MB, and two checks per paper applies.
- Run one bounded inspector loop with the `inspector` role for data that does not fit a deterministic template; record every tool call and result.
- Produce `CheckResult` records with a locator, tier, source kind, and basis code, reusing the existing data/code check contract. A result without a locator cannot change a verdict.
- Record executions in the run store with isolation tier, exit code, duration, hashes, and failure class. Redact keys and full output; keep short quotes and locators only.
- Check `supports_tools` at preflight for the inspector role; fall back to deterministic checks when the provider lacks tool support.

## Capabilities

### New Capabilities

- `code-execution`: consent, sandboxing, the inspector tool loop, execution records, and the honest failure classes.

### Modified Capabilities

- `cli`: `review` accepts `--allow-exec`/`--no-exec` and reports the consent and isolation tier.
- `model-gateway`: the inspector role's tool capability is checked before spend.
- `dossier-output`: the data and code section records the execution status, isolation tier, and check evidence.

## Impact

- `src/aivony/inspect/tools.py`, `src/aivony/inspect/sandbox.py`, `src/aivony/inspect/inspector.py`, `src/aivony/inspect/__init__.py`.
- `src/aivony/service/review_service.py`, `src/aivony/service/preflight.py`, `src/aivony/cli/main.py`, `src/aivony/types/run.py`, `src/aivony/store/migrations.py`, `src/aivony/store/repository.py`.
- `src/aivony/render/markdown.py`, `src/aivony/validate/rules.py`, `tests/`, `README.md`, `CREDITS.md`.
- Optional runtime dependency: Docker is detected, never required. No new Python package is required for the process tier.

## Sequencing

- Priority: P1; valuable but high-risk, and the deterministic path covers the common case.
- Depends on: `add-deterministic-data-checks` for the shared check/apply contract; `add-resource-resolver` only if `fetch_resource` is enabled.
- Blocks: none; it is an optional capability.
