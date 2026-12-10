# Design

## Context

See `proposal.md` for why the corruption matters and `specs/dossier-output/spec.md`
for the required behavior.

`src/aivony/render/markdown.py` builds a document from a `DossierRecord` and a
placeholder resolver. It owns the structure (headings, bold labels, bullets,
tables), but it also inserts record values into that structure. The only
sanitization today is `_cell`, which collapses whitespace and escapes `|`; free
text is otherwise passed through as Markdown. `_literal` wraps identifiers in
inline code spans, but other identifiers, enum values, quotes, titles, and
prose are inserted raw.

Two consumers define the compatibility target:

- GitHub and other CommonMark/GFM viewers render the committed `dossier.md`.
- The NiceGUI dossier viewer renders the same file with Python-Markdown2
  through `prepare_content`, after `escape_markdown` runs `html.escape` over the
  whole document.

The consumers differ. CommonMark does not treat an intraword underscore as
emphasis; Python-Markdown2 does. The UI's HTML pre-escape also changes what a
backslash escape means: `\<` becomes `\&lt;`, which Markdown2 renders as the
literal text `&lt;`, not `<`. A correct artifact therefore has to respect both
pipelines at once.

Observed with NiceGUI 4.1.0: `html.escape("- **Reason:** inference_standard_not_met")`
followed by `prepare_content(..., extras="fenced-code-blocks tables")` produces
`inference<em>standard</em>not_met`. The same happens to
`processed_data, paper_table` and to any quote with a pair of underscores.

The linter validates the `DossierRecord`, not the Markdown, so it cannot detect
this class of corruption. JSON is canonical and must not change.

## Goals / Non-Goals

**Goals:**

- Make record-derived values literal for emphasis, strong text, links, images,
  headings, lists, and table structure in both consumer pipelines.
- Keep the renderer-owned structure intact and keep the JSON artifact
  byte-identical.
- Make the escaping rules explicit and testable, so a future renderer section
  cannot silently reintroduce raw interpolation.

**Non-Goals:**

- Rewriting already published dossiers.
- Changing the reviewer prompt to ask the model for Markdown or to avoid
  underscores. The artifact must be safe regardless of model output or paper
  text.
- Changing the UI HTML pre-escape, the linter, the policy, the schema, or the
  CLI.
- Neutralizing raw HTML (`<`, `>`, `&`), GFM strikethrough (`~~`), GFM math
  (`$...$`), or a leading `>` blockquote. No portable escape survives the UI's
  `html.escape`; those cases need a separate UI change that stops escaping the
  dossier before Markdown rendering. See Risks.
- Allowing intentional Markdown formatting inside record values. Record prose is
  plain text by definition; emphasis belongs to the renderer.

## Decisions

### Decision 1: Fix the artifact, not the viewer

Escape values when `dossier.md` is rendered, not when the UI displays it.

Alternative considered: switch the NiceGUI viewer to a CommonMark renderer or
post-process the Markdown in the UI. Rejected because the same file is consumed
by GitHub, editors, exports, and future viewers. A viewer-side fix would leave
the artifact corrupted for every other consumer, and post-processing HTML cannot
reliably distinguish intended emphasis from literal underscores.

Alternative considered: instruct the reviewer prompt not to use Markdown
characters. Rejected because paper quotes and titles are not model-authored and
still contain `_`, `*`, brackets, and backticks.

### Decision 2: One escaping boundary with plain-text and table-cell variants

Add a small module, for example `src/aivony/render/escaping.py`, with:

- `escape_inline(text)`: normalize whitespace, escape inline metacharacters,
  and neutralize a leading block marker. Used for prose inserted into
  paragraphs, headings, list items, and bold labels.
- `escape_cell(text)`: `escape_inline` plus `|` escaping. Used only for table
  cells, because Python-Markdown2 displays `\|` literally outside a table.

The renderer keeps two content kinds separate:

- `_literal(text)`: inert inline code span for identifiers and machine values.
  It is not escaped (code spans are literal), but a table version escapes `|`
  inside the span so a code span cannot split a row.
- Plain text: escaped with `escape_inline` or `escape_cell` exactly once.

Calling an escape function twice would double the backslashes, so insertion
helpers return raw text and the caller applies the escape that matches its
context. For example, quote truncation returns plain text; the claim table wraps
it in `escape_cell`, while the evidence list wraps it in `escape_inline`.

Alternative considered: escape every value with one function and use it in both
contexts. Rejected because `|` is only special inside a table and Python-
Markdown2 would show the backslash elsewhere.

### Decision 3: Escape only characters that survive both pipelines

`escape_inline` applies these transformations in order:

1. Collapse all whitespace runs, including newlines, to single spaces.
2. Backslash-escape `\`, `` ` ``, `*`, `_`, `{`, `}`, `[`, `]`, `(`, `)`, `#`,
   and `!`. Both engines unescape these and render the literal character, and
   `html.escape` does not touch the backslash or the escaped character.
3. Neutralize a leading block marker: if the normalized text starts with `-` or
   `+`, prefix a backslash; if it starts with a digit run followed by `.` or
   `)`, escape that punctuation. `#` and `*` are already escaped, and the text
   is a single line, so no other heading or list construct can start.

The renderer deliberately does **not** escape `<`, `>`, or `&`. The current UI
runs `html.escape` on the whole dossier before Markdown, so `\<` reaches
Markdown2 as `\&lt;` and displays as the literal string `&lt;`; escaping those
characters would therefore regress the viewer. Raw HTML stays the UI
sanitizer's responsibility. GFM strikethrough (`~~`) and math (`$...$`) are also
left alone because Python-Markdown2 preserves the backslash for `~` and `$`;
neutralizing them portably requires the same UI change. These limitations are
recorded in Risks and are out of scope.

Characters that only matter at a line start (`-`, `+`, ordered-list periods)
stay unescaped in the middle of a sentence to keep the source readable.
Characters that neither engine treats as active inline syntax (`"`, `%`, `,`,
`/`, `:`, `;`, `=`, `?`, `@`, `^`) are left unchanged.

Alternative considered: escape every ASCII punctuation character. Rejected
because Python-Markdown2 preserves the backslash for many of them and because
`<`, `>`, and `&` would double-escape in the UI. Alternative considered:
HTML-entity-encode every value. Rejected for the same UI reason and because it
makes the Markdown source unreadable.

### Decision 4: Apply the boundary to every insertion point

Every record value goes through the boundary:

- Summary: expand placeholders, collapse to one paragraph, `escape_inline`.
- Title and paper ID: escape/`_literal` as appropriate.
- Claim text: truncate and normalize as text, then `escape_cell` in the claim
  table and `escape_inline` in the evidence heading.
- Quotes and evidence lines: expand, truncate to 25 words, `escape_inline`.
- Verdict, reason, basis, status, schema/policy versions, unassessed sections,
  isolation tier, evidence tiers, confidence: plain escaped text, or `_literal`
  where the dossier already uses inline code.
- Gap, question, recommendation rationale, inference reasons, outcomes,
  warnings, skipped reasons: `escape_inline`.
- Locators, file paths, span IDs, claim IDs, template IDs: `_literal`, with
  table-safe pipe handling.
- Excluded-file reason/label/kind: `escape_cell` in the table.

Escaping happens after placeholder expansion and after quote truncation, so the
word-count cap and the linter's summary count are unaffected. The JSON record is
serialized before rendering and never contains escapes introduced by this
layer.

### Decision 5: Test both consumer pipelines, including the UI pre-escape

The regression suite renders a dossier containing the failure cases through:

- Python-Markdown2 with the NiceGUI extras (`fenced-code-blocks`, `tables`),
  preceded by `html.escape(text, quote=False)` to mirror `escape_markdown`.
- `markdown-it-py` in CommonMark mode with tables enabled, as the GFM/CommonMark
  representative.

Assertions check the visible text after stripping tags, the absence of
`<em>`, `<strong>`, `<a>`, `<h1>`/`<h2>`/`<h3>`, `<ul>`, and `<ol>`, and the
table column count. Both pipelines must agree on the visible text. A dedicated
test asserts that `<`, `>`, and `&` remain unescaped in the artifact and still
display literally through the UI pre-escape, so a future change cannot
"helpfully" escape them and regress the viewer.

`markdown2` and `markdown-it-py` become explicit dev dependencies. Both are
small, and `markdown-it-py` is already in the lock through `rich`; making them
explicit prevents a transitive-dependency change from silently disabling the
test.

Alternative considered: assert only that the source contains backslashes.
Rejected because it tests the implementation rather than the rendered output
and would not catch a character that one engine still interprets.

### Decision 6: Regenerate the committed expected dossier

`tests/test_end_to_end.py` compares the mock run's `dossier.md` byte for byte
with `examples/expected_out/mini_paper/dossier.md`. Regenerate that file with
the mock run and review the diff: only escapes inside record values may change.
`dossier.json` must remain byte-identical, which proves the change is
renderer-only.

No schema version bump is needed: the record shape, field values, and linter
contract do not change. The Markdown artifact changes, and its consumers already
treat it as a rendered view.

## Risks / Trade-offs

- **Source readability** → The raw Markdown gains backslashes. This is the price
  of correctness in every viewer; structural Markdown remains clean, and the
  rendered text is unchanged.
- **Model-authored emphasis stops rendering** → If the reviewer wrote `**x**`
  in its summary, it will display as literal asterisks. By design, record prose
  is plain text; emphasis is a renderer decision. The prompt is not changed.
- **Raw HTML is not neutralized by the artifact** → `<script>` and `<b>` in
  paper text still reach the UI's HTML pre-escape and GitHub's sanitizer. The UI
  already escapes them before Markdown; GitHub strips dangerous tags. A future
  change that removes the UI pre-escape MUST escape `<`, `>`, and `&` here
  first, and update the dedicated regression test.
- **GFM strikethrough and math remain active** → `~~x~~` and `$x$` can still
  format in GitHub. Portably escaping them requires the UI change above.
- **A leading `>` can still create a blockquote on GitHub** → The UI pre-escape
  neutralizes it, but GitHub does not. Same follow-up as raw HTML.
- **Bare URLs can still autolink in GFM** → `https://...` in a quote or prose
  remains an autolink on GitHub; there is no portable escape that also survives
  the UI pre-escape. Same follow-up as raw HTML.
- **One escape too many or too few** → Insertion helpers distinguish plain text,
  table cells, and code spans, and the renderer-level tests cover each section.
  Any new section must add a test for its insertion context.
- **Engine drift** → A future NiceGUI/Markdown2 upgrade or a new viewer could
  change the escape rules. The two-pipeline matrix makes drift visible; the
  explicit dev dependencies pin the tested majors.
- **Old dossiers stay broken** → The change does not rewrite published files.
  New runs are correct; the final judged run must be regenerated with the fixed
  renderer.

## Migration Plan

1. Land the renderer and escaping helper with unit and renderer tests.
2. Run the mock pipeline and regenerate the expected `dossier.md`; verify the
   JSON bytes and linter report are unchanged.
3. Run the full suite, `ruff`, and `pyright`.
4. Re-run the judged collection with the fixed renderer; old run directories are
   left untouched.

Rollback: revert the renderer change and restore the previous expected fixture.
No data migration or store change is involved.

## Open Questions

None.
