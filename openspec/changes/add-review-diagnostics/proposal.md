# Proposal

## Why

The core review slice is implemented, but when the real model returns a dossier that fails the linter the user only sees `validation_failed` and a `validation.json`. There is no record of the raw reviewer response or the normalized dossier before validation, so diagnosing an overclaim (wrong matrix row, confidence, derived placeholder) requires guessing.

`aivony review` also requires `--out`. An unset shell variable expands to an empty value and the CLI treats it as `.`, which is the repository root; the run then fails with a confusing "inside the git root" error. A safe default output removes that footgun.

This change records the diagnostics and the optional output behavior implemented after `add-core-review-slice`; it does not change the review policy, dossier schema, or exit codes.

## What Changes

- `aivony review --debug` writes `<out>/debug.jsonl` (machine-ready, one JSON object per event) and `<out>/debug.json` (human-readable, `indent=4`), with events `ingest`, `parse`, `classify`, `claims_extracted`, `claims_typed`, `review_response`, `dossier_pre_lint`, `validation`, `model_call`, `error`.
- The raw reviewer response and the pre-lint dossier are logged, so a validation failure can be traced to a claim, verdict, evidence tier, confidence, or placeholder.
- The service lints the record before placeholder re-materialization. Numbers inside `{{span:ID}}` are not reported as raw model literals; the same number typed outside a placeholder is rejected.
- Debug logging and lint-before-repair do not change a model overclaim (wrong confidence, long summary, unsupported `Verified`); those remain validation findings.
- The debug log never stores API keys or the full prompt; it is local and opt-in.
- The CLI prints the debug log path and, for a validation failure, the `validation.json` path.
- `--out` becomes optional. The default is `<out_root>/<folder>-<YYYYmmdd-HHMMSS>-<hex>`, where `out_root` is `config.out_root`, then `AIVONY_OUT`, then `~/.aivony/out`. Explicit `--out` still wins.
- An empty or `.` `--out` from an unset shell variable is treated as omitted, so it uses the default instead of targeting the repository root.
- README documents the debug workflow and the default output.

## Capabilities

### New Capabilities

- `review-diagnostics`: opt-in JSONL diagnostics for a review run and a safe default output directory when `--out` is omitted.

### Modified Capabilities

None.

## Impact

- `src/aivony/service/debug_log.py` (new), `src/aivony/service/review_service.py`, `src/aivony/review/reviewer.py`, `src/aivony/cli/main.py`, `tests/test_service.py`, `tests/test_cli.py`, `README.md`.
- No changes to policy, dossier schema, linter rules, exit codes, or provider configuration.
- Debug logs can contain paper text and model output; they stay under the run output and are never committed.
