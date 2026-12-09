# Proposal

## Why

The competition says a paper folder may include supplements, and the starter collection already ships a supplementary PDF. The parser currently reads several PDFs but `PageQuality` has no file field and the SQLite key is `(run_id, paper_id, page)`, so two PDFs with a page 1 collide. `README.md` documents this as unsupported, which is a real risk for the hidden judging set.

## What Changes

- Add the relative file path to `PageQuality` and make parse quality per file and page.
- Change the `parse_quality` table key to `(run_id, paper_id, file, page)` and migrate existing databases.
- Build parse quality for every visible PDF and page; keep span, table, and figure IDs unique within the paper.
- Classify every visible PDF page, including supplement pages, with the same quarantine and held rules; record the file in every exclusion.
- Validate parse quality per file, count skipped pages per file, and cap confidence when any page is skipped.
- Render a compact per-file parse-quality view and report per-file page counts in `plan`.
- Add a two-PDF fixture (article plus supplement) with duplicate page numbers; verify no key collision and a resolvable supplement citation.
- Update the README limitation.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `document-parsing`: parse quality is per file and page, not per page only.
- `paper-ingestion`: every visible PDF in a paper folder is parsed and classified, including PDF supplements.
- `dossier-output`: parse-quality validation and confidence caps are computed per file.

## Impact

- `src/aivony/types/dossier.py` (`PageQuality.file`), `src/aivony/parse/document.py`, `src/aivony/classify/pages.py`.
- `src/aivony/store/migrations.py`, `src/aivony/store/repository.py`, `src/aivony/validate/rules.py`, `src/aivony/render/markdown.py`, `src/aivony/service/preflight.py`.
- `tests/`, `examples/mini_paper/` or a test fixture with two PDFs, `README.md`.
- No policy-matrix or exit-code change.

## Sequencing

- Priority: P0; the hidden judging set may include PDF supplements and the current key collides.
- Depends on: none.
- Blocks: none.
