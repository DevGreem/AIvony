# Design

## Context

The browser UI (`aivony ui`) and the native shell (`aivony desktop`) share one
NiceGUI server and one set of screens. The shell starts the server, reads the
tokenized loopback URL, and hands it to pywebview; it never duplicates a screen.
The screens render view models from `aivony.ui.state` and call the injected
`ReviewService` through a factory. The UI package imports no store, parser,
reviewer, validator, or pipeline module.

Before this change all pages lived in one 2,000-line `screens.py`. That shape
blocked parallel work and kept the UI on default Quasar styling, raw status
tokens, oversized Markdown headings, and a flat run list. This change splits the
monolith, adds a small design system, and rebuilds the five screens while
preserving the service-only boundary, local-only security, read-only dossier
rule, and graceful degradation. It is integrated with the `features` branch so
the existing run-name, elapsed-time, provider-API-format, table-scroll, and
dossier-rendering work is preserved.

The frozen coordination contract is `.ai/composer/ui-refresh/contracts.md`
(local, not versioned). This design records the decisions; the contract records
file ownership and the exact component API.

## Goals / Non-Goals

**Goals:**

- Make every visible status, verdict, and execution state human-readable.
- Make the run list scannable and filterable without opening runs.
- Make the new-run form self-explanatory and hard to misconfigure.
- Make the run and dossier pages read like an evidence report, not a JSON dump.
- Make Settings usable with more than one provider.
- Keep the service-only boundary, local-only security, read-only dossier rule,
  and graceful degradation exactly as they are.
- Split the monolith so page work can proceed in parallel without shared-file
  conflicts.

**Non-Goals:**

- Any change to the review pipeline, store, schemas, policy, service, CLI flags,
  exit codes, or configuration format.
- New screens, new routes, live token streaming, plan estimates, or new provider
  features. Run names, elapsed times, and provider API format already exist on
  `features`; the UI displays them.
- An i18n framework. The UI copy becomes English; no other language is added.
- External fonts, CDNs, icon packs, or image assets. The brand mark is a static
  inline icon and the theme uses the system font stack.
- A visual-regression test framework. Page tests plus screenshot review are the
  evidence.

## Decisions

### D1. Split the monolith before changing behavior

`src/aivony/ui/screens.py` keeps only `build_pages`, which installs the theme
and calls one registrar per page. `pages/runs.py`, `new_run.py`, `run.py`,
`dossier.py`, and `settings.py` own one route each and export a `register_*`
function. Shared helpers that are not yet replaced live in `pages/common.py`;
the integration workstream deletes what is no longer used. `tests/test_ui_pages.py`
is split into `tests/ui_fakes.py` and one `tests/test_ui_page_*.py` per page, so
the split itself is provably behavior-preserving.

Routes stay exactly `/`, `/new-run`, `/runs/{ui_id}`,
`/runs/{ui_id}/papers/{paper_id}`, and `/settings`.

### D2. A small design system, not a framework

`theme.py` owns CSS variables, Quasar color registration, status/verdict colors,
and the light/dark palette. `components.py` owns the visual primitives.
`format.py` is pure Python: no NiceGUI import.

The palette is a quiet academic console: navy primary, teal accent, amber
warning, red danger, green success, off-white background, white cards with a
thin border and a soft shadow, and a 14 px radius. The system font stack is used;
no network font is fetched. Dark mode is a header toggle persisted in
`app.storage.user` (with a browser-storage fallback) and `ui.run` receives a
per-process `storage_secret` so the preference survives navigation.

No page builds its own badge, heading, card, or empty state: pages compose the
components.

### D3. Human labels have one source

`format.py` owns the mapping from machine tokens to labels. Known values include
`complete`/`ok`, `partial`, `failed`/`error`, `validation_ok`/`validation_failed`,
`not_run`, `running`, `stopped`/`stopped_by_user`, `too_long`, `published`,
`not_assessed`, `not_called`, `fewer_than_two_dossiers`, `vision_disabled`,
`execution_disabled`, `no_visible_code_file`, and the three claim verdicts.
Unknown values fall back to `humanize_token`: replace `_`/`-` with spaces and
capitalize the first word. The same mapping drives badges, filters, run status,
paper errors, and the at-a-glance card. All UI copy is English.

### D4. Runs are a dashboard, not a wall of cards

The Runs page keeps `Runs in this session` and `Previous runs` because their
data sources differ. Above both groups it shows four metrics (runs, papers,
complete, needs attention), a search input (folder, run id, output path), a
status filter (`All`, `Complete`, `Partial`, `Failed`, `Running`), a sort
selector (`Newest first`, `Oldest first`, `Name`), and date groups (`Today`,
`Yesterday`, or the date). Filtering and sorting are client-side over the
already-loaded entries; no backend method is added. The page groups by date
first and applies the sort inside each group, so a name sort cannot scatter the
same day across several groups. A history entry shows the display name and
measured duration when the feature provides them; a live run shows the folder.

### D5. New run is grouped and previews its output

The form is rebuilt as four sections: Source (paper folder, optional run name,
and a `Use examples/mini_paper` action), Mode (Mock and response cache with
one-line explanations), Capabilities (code execution, vision, and resource
resolution in an expansion with their warnings), and Output (output directory,
output-path preview, manifest, debug, allow-in-repo, and the too-long policy).
The preview is derived from the configuration store's `out_root` when the output
field is empty and never creates a directory or calls `resolve_out`. The Start
run action is primary and enters a busy state; form errors are rendered as
problem/cause/fix alerts. The payload forwarded to the service is unchanged,
including the optional `name` already supported by `features`.

### D6. The run page reads like a report

The run header shows the display name (or folder/run id), status pill, start
time, copyable output path, exit code, paper count, cache-hit state, and the
measured run elapsed time. A stopped run shows `Stopped by user` and its partial
result. A history run without a run log shows `published (legacy, no run log)`
and `Exit code: not recorded`; the UI never presents a reconstructed value as
recorded.

Each paper card shows the paper id, status, validation state, elapsed time, an
at-a-glance block (recommendation, confidence, claim count, verdict counts) when
the dossier JSON is available, the sections-not-assessed warning, a primary
**Open dossier** action, an **Execution results** button, and a collapsed raw
JSON. When the summary is unavailable the block says so and does not invent a
recommendation. A `failure_reason` is shown only when the run log records an
actual failure; a `not_assessed` collection summary is not mislabeled as one.

The collection artifacts become tabs: Index, Collection summary, Run log, and
Debug. Missing artifacts render an explicit not-available state. The live phase
keeps the cooperative Stop run button, the append-only live reasoning panel, and
the stable scroll position from the run-controls change.

### D7. The dossier is an article

The dossier page gets a sticky toolbar with the back link, paper id, status
pills, **Copy dossier**, and **Print**. Copy and Print appear only when the
Markdown exists; otherwise the toolbar shows a short unavailable note. The
at-a-glance card is above the article. The article uses a scoped
`.aivony-article` style: the container is full width, prose keeps a readable
measure (`max-width: 78ch` on paragraphs, lists, headings, and blockquotes),
and tables, `pre`, and `code` use the full width inside `.aivony-scroll` with
horizontal scrolling. This fixes both the oversized-heading problem and the
clipped index/dossier tables.

Print uses `@media print`: the header, navigation, toolbar, and action buttons
are hidden; the article expands to the page and keeps its citations. Raw
`dossier.json`, validation, checks, executions, and reasoning stay read-only,
escaped, and collapsed.

### D8. Settings is a form with a state

Settings keeps the Form / Advanced TOML tabs and the exact backend contract. The
layout becomes a configuration-path card with copy, a compact live-validation
alert, roots and roles in responsive grids, provider cards with a header and a
**Rate limits** expansion (the three limit fields no longer truncate), a
provider **API format** select with the Anthropic note, caps and budget in a
collapsible **Limits & budget** card, and a sticky action bar with Save,
Validate, Export, Load example, Reset, and a dirty-state indicator.

The form and the TOML editor have independent dirty flags. Switching to
Advanced syncs the editor from the form only when the editor is clean; if both
views have unsaved edits the editor is not overwritten. Save, Validate, and
Export are blocked while the inactive view has unsynchronized edits, and an
invalid form no longer closes the Advanced tab. Save/import/reset semantics,
atomic writes, `0600`, backup on reset, and the no-secrets rule are unchanged.

### D9. The view model parses the dossier, not the pipeline

`DossierSummaryView` is built by a pure function in `ui/state.py` from the
already-published `dossier.json`: recommendation, confidence, claim count,
verdict counts, degraded parse, and an explicit unavailable note. Missing,
malformed, or pathological JSON (including deep nesting and huge numeric
literals) returns an unavailable summary instead of raising; the same safe
parser is used by the checks and executions views. This is display-only: the
verdicts, recommendation, confidence, policy, and dossier are never recomputed.

### D10. Verification is tests plus screenshots

Each workstream keeps its own tests and runs the full suite. Integration runs
`pytest`, `ruff`, `pyright`, and `openspec validate improve-ui-experience
--strict`. The web tester starts `aivony ui --no-open` against the real published
runs, captures the five pages in light and dark mode, and verifies the run
status, table width, dark-mode persistence, Settings cross-view guard, and
dossier actions. The reviewer audits the diff for boundary violations,
accessibility regressions, and missing tests. A blocker returns to the owning
page workstream; a nit goes to integration.

## Risks / Trade-offs

| Risk | Mitigation |
| --- | --- |
| The module split changes behavior | The split is mechanical; the original page tests are moved unchanged and pass before page work. |
| Page work diverges on components | The component API and markers are frozen in the contract; pages do not create their own badges/cards. |
| Raw statuses reappear in a new page | `format.py` is the single mapping; page tests assert human labels for known tokens. |
| Markdown CSS breaks escaping | `article_markdown` keeps `escape_markdown` + `sanitize=True`; the script-tag test stays. |
| Dark mode has poor contrast or does not persist | Palette tokens are defined once; the toggle is persisted with a storage secret and covered by a navigation test. |
| New-run preview creates a directory | The preview is a pure string built from the configured out root; it never calls `resolve_out`. |
| Settings loses edits across tabs | Independent dirty flags plus save/validate/export guards; tests cover both directions and an invalid form. |
| The refresh loses features from `features` | The final branch is based on `features` and ports run names, elapsed times, API format, table scrolling, and dossier rendering; the full suite covers them. |
| The refresh grows beyond the UI | The contract forbids pipeline/store/schema/service/CLI edits; the reviewer checks the boundary. |

## Migration

No data migration. Published dossiers, run logs, reasoning artifacts, and
configuration files are read exactly as today. Only the presentation and the
page module layout change. The old `tests/test_ui_pages.py` is retired after its
tests are moved; no product module is removed.
