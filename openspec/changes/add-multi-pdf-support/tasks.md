# Tasks

## 1. Model and migration

- [ ] 1.1 Add `PageQuality.file` and update the parser to set the relative path for every page; verify a single-PDF and a two-PDF paper.
- [ ] 1.2 Rebuild the `parse_quality` table with `(run_id, paper_id, file, page)` and migrate existing rows; verify the migration, row count, and a duplicate page across files.
- [ ] 1.3 Update `Repository` get/insert methods and the `dossier.json` contract; regenerate `schemas/dossier.schema.json` and verify the drift test; verify round-trip and legacy rows.

## 2. Parsing and classification

- [ ] 2.1 Ensure every visible PDF is parsed in a stable file order and every page retains its own page number; verify article plus supplement with duplicate page 1.
- [ ] 2.2 Ensure page/span quarantine and held records include the file and do not quarantine the article when only the supplement page is prohibited; verify both cases.
- [ ] 2.3 Verify table and figure IDs remain unique per paper across files.

## 3. Validation and rendering

- [ ] 3.1 Update `check_parse_quality` to key duplicates by `(file, page)`, validate each page, and compare the stored rows; verify a duplicate across files, a duplicate in one file, and a stored mismatch.
- [ ] 3.2 Update the confidence cap to trigger for any skipped page in any file; verify a clean supplement and a broken supplement.
- [ ] 3.3 Render the per-file parse quality compactly and show the file in citations when there is more than one PDF; verify the Markdown and JSON.

## 4. Plan, fixtures, and docs

- [ ] 4.1 Report per-file page counts in `plan` text and JSON; verify a two-PDF paper.
- [ ] 4.2 Add a two-PDF fixture (article plus supplement) with duplicate page numbers and a supplement table citation; verify the offline end-to-end test.
- [ ] 4.3 Update `README.md` to remove the “one visible PDF” limitation and describe the supplement behavior.
- [ ] 4.4 Run `uv run pytest -q`, `uv run ruff check .`, `uv run pyright`, and `uv run openspec validate add-multi-pdf-support --strict`; verify all pass.

## Workflow follow-up

- Archive the change and sync the `document-parsing`, `paper-ingestion`, and `dossier-output` main specs.
