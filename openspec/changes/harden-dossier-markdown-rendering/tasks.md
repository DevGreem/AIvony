# Tasks

## 1. Escaping helper

- [x] 1.1 Add `src/aivony/render/escaping.py` with `escape_inline` and `escape_cell`; verify unit tests cover every escaped character, whitespace collapse, and leading `-`, `+`, and ordered-list markers.
- [x] 1.2 Unit-test that `escape_inline` leaves `|` unchanged outside a table and `escape_cell` escapes it inside a cell; verify a value is escaped exactly once at each insertion point and quotes are not double-escaped after truncation.

## 2. Renderer boundary

- [x] 2.1 Add `markdown2` and `markdown-it-py` to the dev dependencies, refresh the lock, and verify both import from the project environment.
- [x] 2.2 Wire `escape_inline` into summary, title, status, schema/policy versions, unassessed sections, claim text, quote, gap, question, recommendation rationale, outcome, warning, confidence, and enum insertions in `src/aivony/render/markdown.py`; verify the existing render tests still pass.
- [x] 2.3 Wire `escape_cell` into every table cell and add a table-safe code-span helper for identifiers and locators; verify a dossier with `|` in a path, quote, and locator keeps its column count.
- [x] 2.4 Collapse multi-line summary and free-text blocks to one paragraph before escaping; verify a summary starting with `#`, `-`, or `1.` renders as a paragraph.

## 3. Renderer regression matrix

- [x] 3.1 Add a renderer test that passes `inference_standard_not_met`, `internal_consistency`, `processed_data, paper_table`, and a filename with two underscores through both Python-Markdown2 (with `fenced-code-blocks` and `tables`, preceded by `html.escape` as the UI does) and `markdown-it-py` (CommonMark with tables); verify no `<em>` or `<strong>` appears and the visible text is identical.
- [x] 3.2 Add scenarios for `*`, `_`, `[`, `]`, a backtick, and a quoted `|`; verify neither pipeline creates emphasis, links, headings, lists, or an extra table column.
- [x] 3.3 Verify the dossier's own headings, bold labels, bullets, and tables still render as structure in both pipelines.
- [x] 3.4 Add a regression test that `<`, `>`, and `&` stay unescaped in the artifact and display literally through the UI `html.escape` plus Markdown2 pipeline; verify a future escape of those characters fails the test.

## 4. Published artifact

- [x] 4.1 Regenerate `examples/expected_out/mini_paper/dossier.md` with the mock pipeline; verify `dossier.json` is byte-identical and the end-to-end byte comparison passes.
- [x] 4.2 Verify the regenerated expected dossier still passes the linter and that only record-derived text gained escapes.
- [x] 4.3 Update the Markdown renderer note in `docs/design/aivony.md` §61 to state that record values are escaped for emphasis, links, headings, lists, and table structure, while raw HTML handling stays in the UI sanitizer.

## 5. Verification

- [x] 5.1 Run `uv run pytest -q` and verify the full suite passes.
- [x] 5.2 Run `uv run ruff check .` and `uv run pyright` and verify both pass.
- [x] 5.3 Run one real dossier through both consumer pipelines and verify no record value produces emphasis, a link, a heading, a list, or a broken table row.
- [x] 5.4 Run `uv run openspec validate harden-dossier-markdown-rendering --strict` and verify the change is valid.

## Workflow follow-up

- Archive the change after the project's review requirements are satisfied.
- Regenerate the final judged collection with the fixed renderer; do not rewrite old run directories.
