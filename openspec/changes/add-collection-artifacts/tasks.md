# Tasks

## 1. Summary model and derivation

- [ ] 1.1 Add a `RunLog` Pydantic model and generate `schemas/run_log.schema.json`; verify the schema drift test fails when a field is added without regeneration.
- [ ] 1.2 Implement `review/summary.py`: derive conflict, shared-data, and further-evidence assertions from dossiers, input hashes, and gaps; verify deterministic tests for each section, including the fewer-than-two-papers case.
- [ ] 1.3 Add the optional summarizer request and deterministic fallback; verify a failed or missing summarizer publishes the fallback and records the reason.
- [ ] 1.4 Add collection-summary validation rules for paper refs, locators, inference flags, and quarantine; verify good and bad summaries in `tests/test_linter.py` or a new collection test module.

## 2. Renderers

- [ ] 2.1 Implement `render/index.py` with one row per paper, including failed and unreviewed papers, and unavailable cost; verify against a mixed complete/partial run.
- [ ] 2.2 Implement `render/summary.py` for the three sections and their references; verify the Markdown mentions every paper and claim referenced in the record.
- [ ] 2.3 Implement `render/run_log.py` from SQLite; verify per-call, per-paper, and totals records against a mock run and that no key or prompt text appears.

## 3. Service and CLI integration

- [ ] 3.1 Publish the index, summary, and run log after the paper loop, including partial runs; verify a run with one failed paper still writes all three and keeps the existing exit code.
- [ ] 3.2 Extend `RunResult`/`PaperResult` and the CLI text and `--json` output with artifact paths; verify `aivony review --mock --json` names all three.
- [ ] 3.3 Resolve the optional summarizer role without breaking mock or three-role real configurations; verify `doctor` and `review --mock` still pass with no summarizer role.

## 4. Fixtures and documentation

- [ ] 4.1 Refresh `examples/expected_out/` with the mock index, summary, and run log; verify the offline end-to-end test compares all three.
- [ ] 4.2 Update `README.md` with the output tree and artifact descriptions; verify the documented mock command produces them.
- [ ] 4.3 Run `uv run pytest -q`, `uv run ruff check .`, `uv run pyright`, and `uv run openspec validate add-collection-artifacts --strict`; verify all pass.

## Workflow follow-up

- Archive the change and sync the `collection-artifacts` and `cli` main specs.
