# Design

## Context

This change records the diagnostic and output-default work added after `add-core-review-slice`. The review pipeline already has a `--debug` flag and a `ReviewService(debug=...)`, but the flag only controlled tracebacks. Real runs against OpenCode/DeepSeek exposed a linter rejection (`validation_failed`) where the raw reviewer response and the pre-lint dossier were not available. The CLI also required `--out`, and an unset shell variable produced `.`, which the service refused as the repository root.

The review policy, dossier schema, linter, and exit codes remain unchanged. See `add-core-review-slice` for the pipeline contract.

## Goals / Non-Goals

**Goals:**

- Make a `validation_failed` dossier diagnosable from the raw reviewer response, the normalized pre-lint dossier, and the linter findings.
- Keep diagnostics opt-in, local, and free of keys and full prompts.
- Let `review` run without `--out` using a unique, safe path outside the repository.
- Keep all existing behavior and exit codes intact.

**Non-Goals:**

- Persisting the raw prompt or the provider response in SQLite.
- Automatically repairing policy overclaims or confidence mismatches.
- Creating a UI or an `inspect` command.
- Changing the dossier schema, policy matrix, or linter rules.

## Decisions

### D1. A JSONL sidecar and a pretty JSON view

`DebugLog` appends one JSON object per line to `<run-dir>/debug.jsonl`. JSONL is append-friendly, readable with `jq`/Python, and does not disturb the dossier publication contract. At the end of the run it also writes `<run-dir>/debug.json` with all events and `indent=4`, which is the file a human should open. The log is written only when `debug=True`; the normal run is unchanged.

Alternative considered: store the raw response in SQLite. Rejected for this change because the run database is an audit store, not a debugging console, and the raw response can be large and paper-derived. A local sidecar keeps the DB clean and is easy to delete.

### D2. Events mirror the pipeline, not the prompt

The service emits `ingest`, `parse`, `classify`, `claims_extracted`, `claims_typed`, `dossier_pre_lint`, `validation`, `model_call`, and `error`. The reviewer adds `review_response` through an optional `debug_sink` after decoding the closed response schema. No event contains the full prompt or an API key.

Alternative considered: log the full prompt. Rejected because it duplicates paper content, inflates the log, and increases the chance of leaking competition data or instructions.

### D3. A validated failure is still a failure

The debug log explains why the linter rejected a dossier; it does not make the dossier valid. A matrix-invalid `Verified` verdict remains a failure. The eventual fix is a better model, a better prompt, or a future `synthesize` stage, not a silent repair in this change.

### D4. Lint before placeholder re-materialization

The service lints the raw record with `{{span:ID}}` and `{{derived:ID}}` placeholders, then calls `repair` for the published JSON/Markdown. The numeric-literal rule removes placeholders before scanning, so a number that comes from a cited span is allowed; the same number typed into model prose is rejected. Validating the repaired record would make every quoted result look like a model-retyped literal.

### D5. Default output resolution

`ReviewService` accepts `out: str | Path | None`. When it is absent, or the CLI receives an empty/`.` value from an unset variable, the service resolves:

1. `config.out_root`
2. `AIVONY_OUT`
3. `~/.aivony/out`

and appends `<folder>-<YYYYmmdd-HHMMSS>-<4 hex>`. The run ID remains the directory basename. `prepare_run` still enforces the unique-directory, lock, and git-root rules. An explicit `--out` always wins.

Alternative considered: keep `--out` mandatory and only improve the error. Rejected because the user asked for a no-friction default and the empty-variable case is common in shell examples.

### D6. CLI contract

`review --debug` prints `debug log: <path>` to stderr. For a validation failure, the text output also prints the `validation.json` path. `--json` remains a single stdout document; diagnostics are stderr. Exit codes remain 0/2/3/4.

## Risks / Trade-offs

| Risk | Mitigation |
| --- | --- |
| Debug logs contain paper text or model output. | They are opt-in, local, under the run directory, and excluded from the repository; the log never contains keys or full prompts. |
| A large reviewer response creates a large log. | The log is a sidecar; users can delete it. It is not part of the dossier or DB. |
| The default out root is inside the repository. | `prepare_run` refuses it unless `--allow-in-repo` is passed; the README states this. |
| Empty `--out` is ambiguous. | The CLI treats empty/`.` as omitted; an explicit non-`.` path still wins. |
| Debug logging changes normal behavior. | It is gated by `debug`; the full suite and expected dossier must remain unchanged without it. |

## Migration Plan

No migration. The change is additive to `add-core-review-slice`; no schema or DB version changes. The debug sidecar and default output are covered by service/CLI tests and a mock run. Rollback is removing the debug sidecar and restoring the mandatory `--out` option.

## Open Questions

None for this change. Raw-prompt retention, log retention policy, and automatic policy repair belong to a future diagnostics/synthesis change.
