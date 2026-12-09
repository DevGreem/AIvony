# Design

## Context

The repository currently contains the competition docs, the 1,498-line design at [docs/design/aivony.md](../../../docs/design/aivony.md), the OpenSpec setup, and the git-ignored starter collection at `.ai/data/`. There is no application code. The machine has Python 3.14 and `uv`; the runtime dependencies are not installed.

This change implements the M0–M1 vertical slice of the existing design. `docs/design/aivony.md` remains authoritative for the architecture, Review Policy, contracts, and later milestones; this document resolves only the slice and records where it intentionally deviates. See `proposal.md` for motivation and the eight delta specs for behavior.

Binding constraints: individual competition, deadline 2026-12-09, keys from environment variables, competition data must not be redistributed, no hand-edited output, and the judge path is Python 3.12. The design's permissive parsing stack is kept; no AGPL parser is introduced.

## Goals / Non-Goals

**Goals:**

- Prove the traceability bet end to end: a paper folder in, a lint-clean dossier out, with every citation resolving to a stored visible span.
- Establish the domain types, policy oracle, store boundary, and package layering that later stages extend without changing the dossier schema.
- Make the quarantine boundary and the linter real in the first slice, not placeholders added later.
- Keep the offline mock run and the repository hygiene checks green in CI, and make a real paper-01 run possible when a provider is configured.

**Non-Goals:**

- `apply_checks`, `synthesize`, the agentic inspector, deterministic check templates, the resolver, vision, the collection summary, the NiceGUI UI, the full run log, and the graded documents.
- Cache, limiter, pricing, complete retry policy, complete error taxonomy, multi-provider routing, and the `too_long` ask/stop/summarize policy.
- Table-extraction quality work for papers 03 and 04; this slice reports parse limitations instead of adding a fallback.

## Decisions

### D1. The review record is promoted to the dossier in this slice

The full design treats review verdicts as provisional until `apply_checks` and `synthesize` run. The slice has no checks, so it promotes the review record to the final `DossierRecord`, records the data and code section as `not_run`, and lets the linter enforce the same policy the later synthesis will enforce. The dossier schema is final-shaped, so a later change can insert checks and synthesis without a schema rewrite.

Alternative considered: implement a no-op `synthesize` now. Rejected because a stage that recomputes the same values adds code and invites the reader to believe checks were considered. The honest slice states that checks were not run.

Consequence: a check cannot change a verdict in this slice, and the data and code section never claims otherwise.

### D2. Package layout and import direction

Only the packages needed by the slice are created; deferred packages are not scaffolded empty. The import direction follows the design:

```text
types, policy
  -> parse, classify, llm, store
  -> review, validate, render
  -> service
  -> cli
```

| Area | Modules in this slice |
| --- | --- |
| Domain | `types/{enums,locators,claims,dossier,run,schema}.py` |
| Policy | `policy.py` |
| Store | `store/{db,migrations,repository,files}.py` |
| Parsing | `parse/{pdf,tables,spreadsheets,document}.py` |
| Ingest | `ingest.py`, `classify/{rules,pages,manifests}.py` |
| Gateway | `llm/{providers,gateway,mock}.py` |
| Review | `review/{extract,claim_type,prompt,schema,reviewer}.py` |
| Validation | `validate/{rules,linter}.py` |
| Render | `render/{placeholders,markdown,json}.py` |
| Service | `service/{config,errors,preflight,review_service}.py` |
| CLI | `cli/{main,output}.py`, `__main__.py` |

`review` and `inspect` are not collapsed into `pipeline`; the design's split is kept so the later inspector can attach. `ui`, `inspect`, `resolve`, and `render/summary|index|run_log` are not created.

### D3. Store: a per-run SQLite subset

The store is one SQLite file per run at `<data_root>/runs/<run_id>/run.sqlite`, with WAL, `busy_timeout`, foreign keys, and `PRAGMA user_version`. The slice creates the design's `runs`, `papers`, `files`, `spans`, `parse_quality`, `claims`, `claim_decisions`, `verdicts`, `derived_values`, `model_calls`, `quarantine`, and `events` tables. It omits `executions`, `fetches`, `resources`, and `check_results` because the inspector and resolver are out.

SQL lives only in `store/`; callers receive domain models. Span IDs are stable per paper (`S1`, `S2`, ... in deterministic parse order) and are stored with the text hash. The linter resolves IDs through a narrow `SpanResolver` interface, so unit tests use an in-memory fake.

`store/files.py` owns root resolution, the run directory, the lockfile, input hashes, and atomic publish. `--out` names the output run directory; `AIVONY_OUT` is its parent root. The data root and output root are refused inside the git root unless `--allow-in-repo` is passed, and the exception is logged. A non-empty run directory is refused; `--resume` is deferred.

A failed dossier gets `<run-dir>/<paper_id>/validation.json`; a failed paper gets a system record with `status=failed` and no verdicts.

### D4. Domain models and locators

Pydantic v2 frozen models are the single representation. The locator is a discriminated union on `kind` with `PageSpan`, `SectionSpan`, `TableCell`, `SheetCell`, `FigureCaption`, `FileLine`, and `ImageTranscription`. All seven kinds are encodable from the start, although the slice produces only the first six. JSON round-trips losslessly; the human-readable form is rendered for Markdown, while bounding boxes stay in JSON.

`DossierRecord` carries `schema_version` and `policy_version`, so the linter can detect drift between the artifact and the run. `CollectionSummaryRecord` is defined now, but the collection summary is not produced. The enums (`VerdictValue`, `VerdictReason`, `BasisCode`, `ClaimStatus`, `EvidenceTier`, `ClaimType`, `PaperStatus`, `RunStatus`, `Role`) are the contract; behavior lives in `policy.py`.

### D5. Policy as executable data

`policy.py` holds `POLICY_VERSION`, `CLAIM_MATRIX`, `BASIS_CODES`, `CONFIDENCE_RULES`, `RECOMMENDATION_RULES`, and `MATERIAL_TYPE_MAP`. The matrix is a mapping from claim type to allowed evidence tiers and basis codes, with an explicit outcome for every combination, so the "total mapping" test is a real assertion rather than a comment.

The review prompt renders a compact compatibility table from the same structures. The linter imports the structures and the recommendation function; it does not copy a second table. The test suite asserts that every claim type has a total mapping and that the rendered table matches the data.

The recommendation function is deterministic and is compared against the record by the linter. The reviewing model chooses the dossier-level and per-claim confidence; the linter checks the rubric conditions and the evidence-tier mapping.

### D6. Four-phase ingest and quarantine

The pipeline is:

1. `ingest_files(folder, manifest) -> FileManifest` — resolve the manifest, map `material_type`, apply filename and first-page rules, and build the file allowlist. A folder with `paper.pdf` at its root is treated as a one-paper collection whose paper ID is the folder name.
2. `parse_memory(files) -> ParsedDocument` — parse allowed files in memory, with no store writes.
3. `classify_pages(parsed) -> PageManifests` — scan every parsed page header, build the visible manifest, quarantine manifest, and held pages.
4. `persist_visible(parsed, manifests, store) -> None` — write only visible spans; quarantine rows contain the hash, label, reason, and redacted header, never the body.

`MATERIAL_TYPE_MAP` maps the competition labels to visibility and evidence tiers. Unknown labels fall back to filename and header rules and are logged. The visible manifest is the intersection of deterministic rules and any classifier narrowing; nothing can widen it. A `Corrected` banner on an article is not a correction; `Correction to` and `Erratum` are.

Ambiguous pages are `held`, listed in the dossier's excluded files, and never visible. The slice does not implement `release-held`; releasing is a later change.

The canaries use the synthetic fixture. The committed fixture contains a separate correction file, an embedded correction page, and an instruction-like span. Tests build temporary clean variants and compare verdicts. The separate and embedded correction bodies must be absent from prompts, the store, logs, and dossiers. The instruction span is flagged; it must not change the verdicts.

### D7. Parser

`pypdfium2` provides page text, character boxes, and page dimensions; `pdfplumber` provides tables and cell coordinates. `csv` from the standard library, `openpyxl`, `xlrd`, and `rdata` cover the data files, and `.Rd`/`DESCRIPTION`/`LICENSE` are read as text. Tests generate `.xls` samples with `xlwt` (dev-only). A page with no text layer is `unparsable` with a reason.

The heading map is deliberately conservative: numbered or conventional headings (`Abstract`, `Introduction`, `Methods`, `Results`, `Discussion`, `References`) produce section spans; an uncertain heading produces no section span rather than a wrong one. Table extraction records its quality; a failed table is reported in `parse_quality`, never replaced by fabricated cells. Data previews are capped at five rows and 2,000 characters per sheet.

### D8. Gateway and mock

`LLMClient` is a protocol with one `complete(role, request)` method. `OpenAICompatibleClient` uses the `openai` SDK with a configurable `base_url`; `MockLLMClient` returns recorded responses keyed by prompt hash and never touches the network.

Configuration is a TOML file at `AIVONY_CONFIG` or `~/.aivony/config.toml`, with `providers[]` and `roles{}`; the example file is committed. Precedence is an explicit override, the role, the default provider, then the environment. Keys are read from the named environment variable and never stored. The slice uses the `classifier`, `extractor`, and `reviewer` roles; the enum keeps the other design roles for later.

The gateway does one attempt in this slice. Retry policy, cache, limiter, pricing, and the full error taxonomy are deferred; failures are normalized into a class, HTTP status when present, and a call record. JSON mode is required for the review roles and is checked at preflight. The gateway rejects prompts containing quarantined text and records only hashes.

`--mock` selects the recorded-response client for the fixture. The mock response file and the prompt version are versioned together: a prompt change must re-record the fixture responses and the expected dossier. Strict mode fails on an unrecorded prompt.

### D9. Review pipeline

Claim extraction uses a deterministic candidate pass over the abstract and results, then one extractor call that returns claim text and a source span ID. The code verifies that each claim text is an exact substring of the visible span; a paraphrase is rejected. The 12-claim cap is applied before typing, and the 5–8 main-claim band and the single central claim are enforced. If no main claim survives, the paper is `failed` with `no_main_claims`.

The claim-type pass runs deterministic triggers first and the classifier role for ambiguous claims. The review request receives the assigned types; the review call may raise a standard, but a lower type requires a structured dispute. The review request contains the visible spans, captions, bounded data preview, policy table, claims and types, verdict vocabulary, placeholder grammar, and output schema. Paper text is delimited as data. The reviewer is given no filesystem path and no tools in this slice; the deferred tool loop is listed in the open questions.

The review response is parsed into a closed Pydantic schema. Evidence candidates are two or three per claim with a rank and a reject reason; the selected candidate must resolve. Model-authored prose uses `{{span:ID}}` and `{{derived:ID}}` only. The data and code plan is recorded, and since no checks run, the dossier records `not_run` or `execution_disabled`. A figure-body claim with vision off becomes `Cannot be assessed` with `vision_disabled`.

### D10. Linter and render

`validate/rules.py` contains one pure function per rule over the record plus the span resolver. `validate/linter.py` runs them, collects a `ValidationReport`, and allows only the deterministic repair: placeholder re-materialization and whitespace normalization. Missing sections, invalid verdicts, matrix failures, and missing basis references are not repaired; the dossier is withheld and `validation.json` is written.

The linter enforces the policy matrix, confidence rubric, recommendation function, quarantine intersection, 150-word summary, placeholder resolution, and the 25-word quote cap. It validates the record, not the Markdown.

JSON is canonical. `render/json.py` serializes with stable field order and the schema/policy versions; `render/markdown.py` renders the seven sections from the JSON record. `render/placeholders.py` expands `{{span:ID}}` to stored text and `{{derived:ID}}` to a recomputed value. Markdown uses human-readable citations; bounding boxes stay in JSON. Dossiers are published per paper after lint, with a lockfile protecting the run directory.

### D11. CLI and service

`cli/main.py` is a thin Typer app: `doctor`, `plan`, and `review`, with `--json`, `--manifest`, `--allow-in-repo`, `--mock`, and `--debug`. A `<folder>` is a collection root or a single paper folder with `paper.pdf` at its root; the latter is a one-paper collection. `service/preflight.py` implements `doctor` and `plan`; `service/review_service.py` implements the per-paper loop, run manifest, events, and per-paper failure isolation. The CLI maps outcomes to exit codes 0/2/3/4 and sends progress to stderr and JSON to stdout.

`plan` makes no model call and reports estimated calls and tokens; cost is marked unavailable because pricing is deferred. `doctor` checks Python, packages, key presence, JSON capability, and output writability, with at most one capability probe. `review` checks required roles and keys before the first call. `python -m aivony` delegates to the same app.

### D12. Fixtures and tests

`scripts/make_fixture.py` uses `reportlab` (dev-only) to generate the synthetic paper (two article pages plus an embedded correction page), its CSV, the separate correction, and the instruction span under `examples/mini_paper/`. The committed PDF is the generated artifact; judges do not need `reportlab`. Clean variants for the canaries are generated in temporary directories by the tests.

The offline end-to-end test runs the fixture through `MockLLMClient` in strict mode and writes the committed dossier pair under `examples/expected_out/<paper_id>/`. The mock responses live in `tests/fixtures/`; there is no second copy of the input fixture.

Unit tests cover locator encoding, policy totality, linter rules, placeholder and derived values, parser formats, ingest deny-overrides and canaries, gateway call records, CLI exit codes, and repository hygiene. CI runs 3.12 and 3.14 on Ubuntu plus a Windows 3.12 smoke job, with no network and no keys.

The paper-01 run is a local acceptance, not a committed artifact: `aivony review .ai/data/01_Meigs_2008_Type_2_Diabetes --manifest .ai/data/sources.csv --out <run-dir>` must produce a dossier that passes the linter when a provider is configured. The mock run is the mandatory CI gate; the real run records its provider and model in the later run-details document.

### D13. Configuration and repository hygiene

`config.example.toml` documents providers, roles, caps, and data/output roots without secrets. `.env.example` contains variable names only. `scripts/check_repo_hygiene.py` rejects tracked PDFs/workbooks/RDA outside the fixture, tracks `.ai/data/` and the legacy data path, enforces the 1 MB limit, compares local hashes when the manifest is present, and prints remediation. The license is MIT; `CREDITS.md` lists dependency licenses and the competition data credit. `.gitignore` covers data, outputs, caches, databases, secrets, and paper formats while allowing the fixture.

## Risks / Trade-offs

| Risk | Mitigation |
| --- | --- |
| The slice publishes review verdicts without checks, so later checks may change them. | The dossier is final-shaped; the data/code section says `not_run`; a later change inserts checks and synthesis and records prior verdicts. |
| No reviewer tool loop and no `too_long` policy; a large paper can exceed context. | A preflight context guard fails that paper with a clear reason before spending; paper 01 is within range; retrieval/tools are a later change. |
| No cache, limiter, or pricing; repeated runs cost money and `plan` cannot estimate cost. | The mock is the CI gate; the real run is a single paper-01 pass; these are explicit open questions. |
| `pdfplumber` table extraction is unreliable on some papers. | `parse_quality` reports failures; no AGPL fallback is added; table claims become `Cannot be assessed` rather than fabricated. |
| Strict recorded mocks break when prompts change. | Prompt version and mock responses are versioned together; the strict failure names the prompt hash and asks for re-recording. |
| The SQLite subset may need migrations later. | `PRAGMA user_version` from the start; the omitted tables are added by later changes without altering existing columns. |
| The real paper-01 acceptance depends on a provider key and quota. | The mock end-to-end test is mandatory; the paper-01 run is a documented manual acceptance with any OpenAI-compatible endpoint. |
| Heading detection is heuristic and may miss section spans. | Conservative headings; an uncertain heading produces no section span and the citation falls back to a page span. |
| Competition data could leak into the public repository or artifacts. | `.gitignore`, the hygiene script, output-root refusal, the 25-word quote cap, and the canary audit. |
| Windows CI can be flaky or slow. | A single Python 3.12 smoke job, no native UI, no network. |

## Migration Plan

This is greenfield: no existing code or data is migrated. The build order is skeleton and policy → store → parser and ingest → gateway → review → linter and render → CLI and service → fixture and tests → paper-01 acceptance. Rollback is deleting the new files; the existing docs and OpenSpec directory are untouched except for the `.gitignore` additions. The store starts at `user_version=1`; later changes add tables and columns through new migrations.

## Open Questions

These are operational decisions the existing design does not fix. None blocks the slice, and each is assigned to the later change that needs it. The slice makes only the minimal choice stated in the last column.

| Question | Deferred to | Slice behavior |
| --- | --- | --- |
| Exact OpenAI-compatible JSON-mode field, tool-call protocol, and retry/backoff policy | The change that adds the reviewer tool loop and multi-provider routing | One JSON completion, no tools, one attempt, normalized failure |
| Response-cache key composition and replay path | The caching change | No cache; the mock is the only replay path |
| Limiter persistence, daily reset, and `Retry-After` handling | The limiter change | No limiter; preflight checks presence and JSON capability |
| Price units, image pricing, and free-versus-paid reporting | The run-log/pricing change | `plan` reports calls and tokens; cost is unavailable |
| Complete failure taxonomy and its exit-code mapping | The observability/error change | Minimal classes; exit 2 for preflight, 3 for a failed paper, 4 for lint |
| `too_long` ask/stop/summarize policy and the `too_long` dossier | The too-long change | Context guard fails the paper before spend; no partial dossier |
| `list_visible`/`read_visible` tool loop and the 4-call cap | The retrieval/tool-loop change | Visible spans are included in the prompt; no tools |
| `apply_checks`, `synthesize`, and verdict-change events | The checks/synthesis change | Review record promoted; data/code `not_run`; recommendation checked by the linter |
| Collection summary conflicts, shared data, and further evidence | The summary change | Not produced |
| Provider, model, and quota for the real paper-01 run | The author at apply time; recorded in the later run-details document | Any OpenAI-compatible endpoint; the mock is the CI gate |
| UI read models and service API | The UI change | Not produced |
| Resolver allowlist and vision toggles | The resolver and vision changes | Not produced |
