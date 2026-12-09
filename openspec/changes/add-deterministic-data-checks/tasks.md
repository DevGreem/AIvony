# Tasks

## 1. Parsing and templates

- [ ] 1.1 Add `parse/code.py` and wire `.py`/`.R` files into `parse_folder` as `file_line` spans; verify line numbers, hashes, and an unreadable-file reason in `tests/test_parse.py`.
- [ ] 1.2 Implement the five check templates over bounded `SheetData` slices with exact/tolerance matching and a `no_template` reason; verify each template in `tests/test_checks.py`.
- [ ] 1.3 Implement conservative claim-to-data matching that returns candidates and refuses ambiguous matches; verify a matching CSV, a wrong column, and a missing sheet.

## 2. Checks and verdicts

- [ ] 2.1 Implement `inspect/checks.py` orchestration with the two-checks-per-paper cap; verify the cap, idempotence, and `--no-checks`.
- [ ] 2.2 Implement `inspect/apply.py`: materialize the evidence ref from the locator, apply support/contradiction rules, downgrade unrun claims, record the prior verdict, and mark confidence stale; verify each status branch.
- [ ] 2.3 Add the `check_results` table and repository methods; verify migration, round-trip, and duplicate-run idempotence.

## 3. Pipeline and output

- [ ] 3.1 Replace the reviewer's disabled data/code record with the inspected `DataCodeCheck` while keeping `execution_disabled` for code-only claims; verify a mixed paper.
- [ ] 3.2 Render checks, statuses, and locators in the data and code section; verify no fabricated result appears when the check did not run.
- [ ] 3.3 Add linter rules for structured check results and locators; verify a valid result, an invented result, and a quarantine reference.
- [ ] 3.4 Add the CLI `--no-checks` flag and record the reason; verify the text and JSON output.

## 4. Documentation and regression

- [ ] 4.1 Update `README.md` with what the checks cover, what they do not, and the `--no-checks` behavior; verify the documented mock command.
- [ ] 4.2 Add offline fixtures for a matching value, a mismatch, and an unreadable workbook; verify the end-to-end dossier passes lint.
- [ ] 4.3 Run `uv run pytest -q`, `uv run ruff check .`, `uv run pyright`, and `uv run openspec validate add-deterministic-data-checks --strict`; verify all pass.

## Workflow follow-up

- Archive the change and sync the `data-code-checks`, `claim-review`, `dossier-output`, and `document-parsing` main specs.
