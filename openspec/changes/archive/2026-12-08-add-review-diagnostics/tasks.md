# Tasks

## 1. Debug diagnostics

- [x] 1.1 Create `DebugLog` writing JSONL events to `<run-dir>/debug.jsonl`; verify a debug run creates the file and a normal run does not.
- [x] 1.2 Log `ingest`, `parse`, `classify`, `claims_extracted`, `claims_typed`, `dossier_pre_lint`, `validation`, `model_call`, and `error` from `ReviewService`; verify the events and the no-prompt/no-key rule.
- [x] 1.3 Add the optional `debug_sink` to `review_paper` and emit the raw `ReviewResponse`; verify `review_response` appears before validation findings.
- [x] 1.4 Print the debug log path in the CLI and the `validation.json` path for a validation failure; verify `--json` stdout stays clean.
- [x] 1.5 Add service/CLI tests for debug events, validation paths, and key redaction; verify `uv run pytest tests/test_service.py tests/test_cli.py -q`.
- [x] 1.6 Document the debug workflow in `README.md`; verify the documented mock command writes `debug.jsonl`.
- [x] 1.7 Write a pretty `<run-dir>/debug.json` (`indent=4`) alongside the JSONL and print both paths; verify both files contain the same events.
- [x] 1.8 Lint the raw record before `repair`, so numbers inside `{{span:ID}}` or `{{derived:ID}}` are not reported as raw literals; verify a placeholder-cited number passes and a literal number fails.
- [x] 1.9 Add service/CLI tests for the pretty debug file and the placeholder/numeric rule; verify `uv run pytest tests/test_service.py tests/test_cli.py -q`.

## 2. Optional output directory

- [x] 2.1 Make `ReviewService(out=None)` resolve `<out_root>/<folder>-<timestamp>-<hex>` from `config.out_root`, `AIVONY_OUT`, then `~/.aivony/out`; verify a service run without `out` publishes under the resolved root.
- [x] 2.2 Make the CLI `--out` optional and treat an empty or `.` value as omitted; verify `--out ./run` still wins and an empty shell variable does not target the repository root.
- [x] 2.3 Add service/CLI tests for omitted and empty `--out`, unique run IDs, and the git-root refusal; verify the tests pass.
- [x] 2.4 Document the default output and the `--out` override in `README.md`; verify the documented command works.
- [x] 2.5 Print the resolved run directory in the review progress line (no `default output directory` placeholder) and verify the printed path equals `out_dir`.

## 3. Verification

- [x] 3.1 Run `uv run pytest -q`, `uv run ruff check .`, `uv run pyright`, and `uv run openspec validate add-review-diagnostics --strict`; verify all pass.
- [x] 3.2 Run `uv run aivony review examples/mini_paper --mock --debug` without `--out`; verify the default run directory, `dossier.json`/`dossier.md`, and `debug.jsonl`.
- [x] 3.3 Verify the core slice expected dossier still regenerates byte for byte and no new key or competition data appears in the repository.
