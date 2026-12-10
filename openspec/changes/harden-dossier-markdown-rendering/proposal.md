# Proposal

## Why

A published dossier is Markdown, and different consumers render it with different
engines. The dossier renderer inserts record-derived text directly into the
document and escapes only `|`, so underscores, asterisks, brackets, and
backticks in that text become active Markdown. The NiceGUI dossier viewer
(Python-Markdown2) turns `inference_standard_not_met` into
`inference<em>standard</em>not_met`, `processed_data, paper_table` into italic
fragments, and quoted paper text into emphasis or links. GitHub and other
CommonMark viewers hide some of these cases but not all.

The linter cannot catch the corruption because it validates the record, not the
rendered prose. A dossier can therefore pass every rule and still display text
that the paper or the reviewer never wrote.

## What Changes

- Add one Markdown escaping layer to the dossier renderer. Every value taken
  from the record (summary, title, claim text, paper quote, reasoning, gap,
  question, outcome, warning, identifier, enum value, file path, locator) is
  rendered as literal text; only the renderer's own headings, lists, tables,
  labels, and inert code spans stay active Markdown.
- Escape the inline metacharacters that both consumer engines interpret and
  unescape: `\`, `` ` ``, `*`, `_`, `{`, `}`, `[`, `]`, `(`, `)`, `#`, and
  `!`; escape `|` only inside table cells, where the pipe would split a column.
- Flatten multi-line prose values to a single paragraph before escaping, so a
  value cannot start a heading or list.
- Keep the existing inert code spans for identifiers and add table-safe
  handling so a code span that contains `|` cannot break a table row.
- Add regression tests that render a dossier with underscores, asterisks,
  brackets, and pipes through CommonMark/GFM and Python-Markdown2 (the renderer
  NiceGUI uses) and assert that the visible text is unchanged and no emphasis,
  link, heading, list, or extra table column is produced.
- Add a regression test for the UI's HTML pre-escape: `<`, `>`, and `&` must
  stay unescaped in the Markdown artifact, because the UI escapes them before
  Markdown rendering and double escaping would display `&lt;` / `&amp;`.
- Regenerate the committed expected mini dossier Markdown. The JSON artifact
  stays byte-identical.

Out of scope: changing the dossier record, the linter, the policy matrix, the
reviewer prompt, the CLI, or the UI. Raw HTML neutralization stays with the UI
sanitizer; see the design for why the artifact cannot also escape `<`, `>`, and
`&` without breaking the current viewer. Old dossiers are not rewritten.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `dossier-output`: Markdown rendering SHALL emit record-derived text as
  literal text for emphasis, links, headings, lists, and table structure, and
  remain stable across the Markdown renderers that consume the published
  artifact.

## Impact

- `src/aivony/render/markdown.py` (escaping at each insertion point) and a
  small escaping helper, for example `src/aivony/render/escaping.py`.
- `tests/test_render.py` for the renderer-level regressions and
  `tests/test_end_to_end.py` for the committed artifact.
- `examples/expected_out/mini_paper/dossier.md` (regenerated); its JSON is
  unchanged.
- `pyproject.toml`: `markdown2` and `markdown-it-py` as test-only dev
  dependencies so the two consumer engines are part of the regression matrix.
- No change to `dossier.json`, the dossier schema, the linter, the policy, the
  prompts, the CLI, the UI, or the exit-code contract.

## Sequencing

- Priority: P1; the corruption is visible to judges in the dossier viewer and in
  exported Markdown, and it can mask or contradict evidence text.
- Depends on: none. The browser UI change benefits from it but is not required
  for the fix.
- Blocks: none.
