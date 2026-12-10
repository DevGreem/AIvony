# Proposal

## Why

The local browser and desktop UI works, but a hands-on review of the running app
found presentation and interaction defects that make the evidence harder to read
and the app harder to use:

- Raw machine tokens leak into the UI (`not_run`, `not_assessed`, `not_called`,
  `fewer_than_two_dossiers`, `no_visible_code_file`) and one dialog was still in
  Spanish while the rest of the app is in English.
- Dossier and collection Markdown render with document-level headings inside
  cards, so the index and summary dominate the page and wide tables clip at the
  card edge.
- The Runs page is a flat list of large cards with no summary, search, status
  filter, sort, or date grouping.
- New run is one long ungrouped form with a small Start run button and no
  preview of where the run will be published.
- The run page shows raw execution states and no per-paper recommendation or
  verdict summary; the dossier page has no at-a-glance block or print path.
- Settings provider cards wrap awkwardly, rate-limit labels truncate, and the
  validation message and actions are not anchored to the form.
- The shell is default Quasar: no active navigation, no page hierarchy, no dark
  mode, and no shared visual language across pages.

The UI is P1 and not a graded artifact, but it is the surface used to inspect the
run and record the demo; these defects cost reading time in every session.

## What Changes

- Add a small UI design system: `theme.py` (palette, typography, CSS variables,
  status/verdict colors, light/dark mode), `format.py` (human labels, timestamps,
  relative dates, path shortening), `components.py` (header/nav, page heading,
  section card, status badge, metric, empty state, alert, copy button, article
  Markdown), and `paper_widgets.py` (shared paper status, checks, execution, and
  reasoning widgets).
- Humanize every known status, verdict, execution state, and reason token
  through one mapping; unknown values keep the raw token in a neutral badge.
  Standardize all UI copy in English.
- Refresh the shell: brand mark, active navigation, page titles, a dark-mode
  toggle persisted across pages, accessible focus states, and one page
  container.
- Rebuild the Runs page: summary metrics (runs, papers, complete, needs
  attention), search, status filter, sort, date groups, compact run cards, and a
  useful empty state. Live and previous runs keep their distinction.
- Rebuild New run: grouped Source / Mode / Capabilities / Output sections, an
  output-path preview derived from the resolved out root without creating a
  directory, advanced options in an expansion, a primary Start run action with a
  busy state, and form errors rendered as problem/cause/fix alerts.
- Rebuild the run page: a run header with humanized status, formatted timestamps,
  a copyable output path, metrics, per-paper at-a-glance recommendation,
  confidence, and verdict counts, a primary Open dossier action, an English
  execution dialog, and tabbed index/summary/run-log/debug artifacts.
- Rebuild the dossier page: a sticky toolbar (back, status, Copy dossier,
  Print), an at-a-glance card, readable article typography and table scrolling,
  and print CSS. Raw JSON, validation, checks, and reasoning stay read-only and
  collapsible; Copy and Print appear only when the Markdown exists.
- Rebuild Settings: responsive provider cards, a Rate limits expansion, grouped
  roots/roles/caps, a compact validation alert, a dirty-state indicator, and a
  sticky action bar. Cross-view edits are guarded so switching between Form and
  Advanced TOML cannot silently discard the other view's changes.
- Extend the UI view model with a `DossierSummaryView` parsed from the published
  `dossier.json` (recommendation, confidence, claim count, verdict counts,
  degraded parse). Missing or malformed JSON degrades to an explicit
  not-available state; the pipeline is untouched.

Out of scope: any change to the review pipeline, store, schemas, policy, service,
CLI flags, exit codes, configuration format, live token streaming, plan
estimates, i18n, new provider features, or external fonts/assets.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

None. This is a presentation and interaction refresh inside the existing browser
UI and desktop shell; it adds no externally visible capability and declares
`skip_specs: true`. The service-only boundary, local-only security, read-only
dossier rule, and graceful-degradation rules are unchanged.

## Impact

- `src/aivony/ui/theme.py`, `format.py`, `components.py`, `paper_widgets.py`
  (new); `src/aivony/ui/pages/` (new modules); `src/aivony/ui/screens.py` (thin
  registrar); `src/aivony/ui/state.py` (`DossierSummaryView` and the safe
  summary parser); `src/aivony/ui/app.py` (`storage_secret` for the theme
  preference).
- `tests/test_ui_format.py`, `tests/test_ui_components.py`,
  `tests/test_ui_state.py`, `tests/ui_fakes.py`, and
  `tests/test_ui_page_*.py`; `tests/test_ui_pages.py` retired after the split.
- `README.md`, `docs/design/aivony.md`, `.gitignore` (`.nicegui/`).
- No change to the dossier schema, policy, review pipeline, store schema,
  configuration file, CLI flags, or exit codes.
- No new runtime dependency; the `ui`/`desktop` extras and the core install are
  unchanged.

## Sequencing

- Priority: P1; usability and demo quality, not a graded artifact.
- The UI branch was integrated with `features` so the run-name, elapsed-time,
  provider-API-format, table-scroll, and dossier-rendering work already on that
  branch is preserved; the final branch only adds the UI refresh on top.
- Blocks: none. It does not touch the review pipeline or other active OpenSpec
  changes.
