# Design

## Context

`parse_folder` already loops over every visible PDF and builds one `PageQuality` per page, but the record has no file field and the store key is `(run_id, paper_id, page)`. `parse_quality` is compared as a list in `validate/rules.py` and rendered as a flat list. The locator model already carries `file` for page spans, table cells, and figure captions, so the missing piece is the quality record and its key.

See `proposal.md` for motivation and `docs/competition/data.md` for the folder format.

## Goals / Non-Goals

**Goals:**

- Support an article plus one or more PDF supplements without collisions.
- Keep every citation unambiguous about its file.
- Preserve parse-quality visibility and the confidence cap.
- Migrate existing run databases safely.

**Non-Goals:**

- Merging supplements into the article's page numbering.
- Supporting multiple article PDFs as separate papers; a folder is still one paper.
- Changing the locator union or the page-number convention.
- OCR for scanned pages.

## Decisions

### D1. `PageQuality.file` is the relative path

`PageQuality` gains a required `file: str` holding the paper-relative path (for example `supplements/supplementary_information.pdf`). The parser sets it from the `FileRecord.path`; the renderer prints it only when the paper has more than one PDF. This is the same path used by every locator, so a quality record and a citation can be matched directly.

### D2. The table is rebuilt, not patched

SQLite cannot change a primary key in place. Migration 2 creates `parse_quality_new` with `PRIMARY KEY (run_id, paper_id, file, page)`, copies existing rows using the single committed PDF path when one exists and an empty string otherwise, drops the old table, and renames the new one. A unique index on the new key protects future writes. Existing local runs remain readable; old rows with an empty file are marked legacy and are not used for a new run.

Alternative considered: add a column and a unique index, leaving the old primary key. Rejected because the old key still rejects two files with the same page.

### D3. Page numbers are per file and IDs are per paper

`parse_pdf` starts at page 1 for each file. `_SpanIds`, table IDs, and figure IDs remain global per paper, so `S1` and `T1` stay unique. A page locator resolves by `(file, page)` and a span locator by `span_id`; the renderer shows `supplement.pdf p. 1` when the file is not the article. No consumer may infer the file from the page number alone.

### D4. Classification already works per page; quality must follow

`classify_pages` scans every parsed page and already records the file in quarantine and held records. The change only makes the parse-quality record match that granularity. A supplement page can be quarantined independently; the article stays visible.

### D5. Validation and confidence are per file

`check_parse_quality` keys duplicates by `(file, page)`, validates the page is 1-based per file, and checks the record against the stored rows. The confidence cap triggers when any file has a skipped page. A clean supplement contributes no penalty; a broken supplement page does, because a claim may depend on it.

### D6. `plan` reports per-file pages

`PlanPaper` gains a compact per-file page count so a judge can see that a supplement was parsed. The text output stays short; `--json` carries the full mapping.

## Risks / Trade-offs

| Risk | Mitigation |
| --- | --- |
| A legacy database has no file on old rows. | Migration fills the known single PDF path or marks the row legacy; a new run writes complete rows. |
| A page number is ambiguous without the file. | Every locator already carries the file; renderers must show it when the paper has multiple PDFs. |
| A supplement has its own tables and figures with duplicate IDs. | IDs are allocated globally per paper; the file field disambiguates. |
| A supplement is actually a correction. | The existing page/file quarantine rules still apply; the supplement is parsed only if visible. |
| The migration fails halfway. | Run it in a transaction with `user_version`; keep the old table until the new one is populated and verified. |

## Migration Plan

1. Bump `SCHEMA_VERSION` to 2.
2. In a transaction, create the new table, copy rows, verify the count, drop the old table, rename.
3. Existing run databases are upgraded on open; a failed migration leaves the old table intact and exits with a clear error.
4. Rollback is the reverse migration for local runs; published artifacts are not affected.

## Open Questions

None. The exact display rule (show the file for every page or only for non-article PDFs) can be decided during implementation without changing the contract.
