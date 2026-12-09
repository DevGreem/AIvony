# Tasks

## 1. Repository skeleton, packaging, and hygiene

Covers `specs/repository-hygiene/spec.md`.

- [x] 1.1 Create `pyproject.toml` with the `src/` layout, Python `>=3.12,<3.15`, runtime dependencies (`pypdfium2`, `pdfplumber`, `openpyxl`, `xlrd`, `rdata`, `pydantic`, `typer`, `rich`, `openai`, `httpx`), a `dev` extra (`pytest`, `ruff`, `pyright`, `reportlab`, `xlwt`), the `aivony` console script, and tool configuration; verify `uv sync --extra dev` succeeds and `uv run python -c "import aivony"` works.
- [x] 1.2 Create the package stubs (`src/aivony/__init__.py`, `__main__.py`) and a minimal Typer app exposing `--help`; verify `uv run aivony --help` and `uv run python -m aivony --help` print the same command list.
- [x] 1.3 Extend `.gitignore` with data (`.ai/data/` and the legacy `docs/competition/data/`), output, cache, database, secret, PDF, workbook, and RDA patterns while allowing `examples/mini_paper/**/*.pdf`; verify `git status` shows no ignored fixture or data file.
- [x] 1.4 Add `LICENSE` (MIT), `CREDITS.md` (dependency licenses, competition data credit, model providers, reused code), `.env.example` (names only), and `config.example.toml` (providers, roles, caps, roots, no secrets); verify no value in `.env.example` or the config example contains a key.
- [x] 1.5 Create `scripts/make_fixture.py` and generate the committed synthetic fixture under `examples/mini_paper/` (three-page PDF: two article pages plus an embedded correction page, a `Corrected` banner, an instruction-like span, a table, a figure caption, `README.md`, `data/measurements.csv`, `supplements/correction.pdf`); verify the PDF opens with three pages, the correction header is detectable, and a table cell and figure caption are extractable.
- [x] 1.6 Create `scripts/check_repo_hygiene.py` and `tests/test_hygiene.py`; verify the script rejects a temporary tracked PDF outside the fixture, rejects `.ai/data/` and the legacy data path when tracked, and accepts the fixture PDF.
- [x] 1.7 Create `.github/workflows/ci.yml` for Ubuntu 3.12/3.14 and a Windows 3.12 smoke job running ruff, pyright, pytest, the schema drift check, the hygiene check, and the offline mock end-to-end test; verify the YAML parses and lists the required stages, then run the full command gate in task 10.5.
- [x] 1.8 Generate and commit `uv.lock`; verify `uv sync --frozen --extra dev` succeeds.
- [x] 1.9 Create a minimal README with install, `doctor`/`plan`/`review` usage, environment variables, output tree, limitations, and the design link; verify the documented install command installs the package and the commands match the planned CLI surface, then finalize it in task 10.4.

## 2. Domain types and Review Policy

Covers `specs/review-policy/spec.md`.

- [x] 2.1 Implement `types/enums.py` with the verdict, reason, basis, claim-status, evidence-tier, claim-type, paper-status, run-status, and role enums; verify the enum values match the design vocabulary.
- [x] 2.2 Implement `types/locators.py` with the seven locator kinds as a discriminated union, JSON encode/decode, validation, stable log form, and human-readable citation; verify `tests/test_locators.py` covers each kind and rejects missing fields.
- [x] 2.3 Implement `types/claims.py`, `types/dossier.py`, and `types/run.py` with frozen Pydantic models for claims, evidence, verdicts, derived values, gaps, questions, checks, dossier (including `schema_version` and `policy_version`), collection summary, run manifest, and config; verify model construction and JSON round-trip tests pass.
- [x] 2.4 Implement `policy.py` with `POLICY_VERSION`, `CLAIM_MATRIX`, `BASIS_CODES`, `CONFIDENCE_RULES`, `RECOMMENDATION_RULES`, `MATERIAL_TYPE_MAP`, and the numeric-literal allowlist; verify `tests/test_policy.py` asserts every claim type has a total mapping and the matrix matches the documented rows.
- [x] 2.5 Implement the recommendation function in `policy.py` and tests for the ordered rules, including central-contradicted, main-contradicted, reporting-gaps-only, all-verified, and no-main-claims cases; verify the tests pass.
- [x] 2.6 Implement `types/schema.py` to generate `schemas/dossier.schema.json` from the record models and add a drift test; verify the committed schema regenerates byte-identically.

## 3. Store, run layout, and atomic publish

Covers `specs/dossier-output/spec.md` storage requirements.

- [x] 3.1 Implement `store/db.py` and `store/migrations.py` with WAL, `busy_timeout`, foreign keys, `PRAGMA user_version=1`, and the slice tables from the design (`runs`, `papers`, `files`, `spans`, `parse_quality`, `claims`, `claim_decisions`, `verdicts`, `derived_values`, `model_calls`, `quarantine`, `events`); verify a temporary database migrates and round-trips a run row.
- [x] 3.2 Implement `store/repository.py` with typed insert/query methods returning domain models; verify `tests/test_store.py` inserts and reads a paper, visible span, claim, verdict, and call.
- [x] 3.3 Implement `store/files.py` for data/output root resolution, run directory creation, lockfile, input hashes, and atomic publish; verify tests cover a second writer being blocked and a path inside the git root being refused without `--allow-in-repo`.
- [x] 3.4 Add a quarantine repository method that stores only hash, label, reason, and redacted header; verify a test attempts to store body text and the repository rejects or drops it.

## 4. Parser

Covers `specs/document-parsing/spec.md`.

- [x] 4.1 Implement `parse/pdf.py` for page text, character offsets, bounding boxes, text hashes, page count, printed-page inference, and unparsable pages; verify tests extract text from the fixture and mark a text-free page unparsable.
- [x] 4.2 Implement `parse/tables.py` for table IDs, cells, captions, and extraction quality; verify tests resolve a table-cell locator from the fixture and report a failed extraction without fabricating cells.
- [x] 4.3 Implement `parse/spreadsheets.py` for CSV, XLSX, XLS, RDA, `.Rd`, `DESCRIPTION`, and `LICENSE`, with headers, row counts, dtypes, missingness, and bounded previews; verify tests cover each format and an unsupported file returns a reason.
- [x] 4.4 Implement `parse/document.py` to assemble `ParsedDocument`, spans, figures, page quality, and the conservative heading map; verify tests produce page, section, figure, and table locators from the fixture and leave uncertain headings without a section span.

## 5. Four-phase ingest and quarantine

Covers `specs/paper-ingestion/spec.md`.

- [x] 5.1 Implement `ingest.py` for manifest resolution (`--manifest`, `AIVONY_MANIFEST`, `<folder>/sources.csv`), material-type mapping, unknown fallback, the file allowlist, and single-paper-folder detection; verify tests cover each precedence path, an unknown material type, and a folder with `paper.pdf` at its root.
- [x] 5.2 Implement `classify/rules.py` for filename and header rules, deny-overrides, the `Corrected` versus `Correction to` distinction, and README-as-metadata; verify tests classify the separate correction, the embedded correction page, the corrected article, the visible article, and do not treat README text as evidence.
- [x] 5.3 Implement `classify/pages.py` and `classify/manifests.py` to scan every parsed page, build versioned visible/quarantine/held manifests with hashes, and keep the visible manifest an intersection that cannot widen; verify tests cover page/span quarantine, held pages, manifest hashes, and a classifier attempt to admit a prohibited file.
- [x] 5.4 Implement `persist_visible` so only visible spans reach the store and quarantine stores only the hash, label, reason, and redacted header; verify a test finds no quarantine body text in the store.
- [x] 5.5 Add manifest-level canary tests for the separate correction file, the embedded correction page, and the instruction span; verify the correction bodies are absent from visible spans and the instruction is flagged.

## 6. Provider gateway and mock

Covers `specs/model-gateway/spec.md`.

- [x] 6.1 Implement `llm/providers.py` for TOML provider/role configuration, precedence explicit override > role > default > environment, capability validation, and environment-key resolution; verify tests cover a role override, missing provider, missing key, and redaction.
- [x] 6.2 Implement `llm/gateway.py` with one `complete(role, request)` path, JSON-mode handling, normalized text/JSON/usage/finish-reason/model-version/latency, a per-attempt call record, and a normalized failure; verify a contract test against a local OpenAI-compatible stub covers a success and a failure.
- [x] 6.3 Implement `llm/mock.py` with recorded responses keyed by prompt hash, strict mode, and no network; verify tests cover a hit, a miss, and the absence of network calls.
- [x] 6.4 Add the `--mock` path to provider selection so the fixture can run without a key; verify a test selects the mock without reading any provider key.

## 7. Claim extraction, typing, and review

Covers `specs/claim-review/spec.md`.

- [x] 7.1 Implement `review/extract.py` for the deterministic candidate pass, exact-substring verification, the 12-claim cap, the 5–8 main band, the single central claim, and `no_main_claims`; verify tests reject a paraphrase, cap a 13th claim, and fail a paper with no main claim.
- [x] 7.2 Implement `review/claim_type.py` with deterministic triggers, classifier fallback for ambiguous claims, `claim_type_source`, and structured `type_dispute`; verify tests cover each trigger, a classifier claim, a raised type, and a rejected lower type without a dispute.
- [x] 7.3 Implement `review/prompt.py` with the page-anchored visible spans, captions, bounded data preview, policy table rendered from `policy.py`, claims and types, verdict vocabulary, placeholder grammar, and output schema; verify tests assert delimiters, the policy table, and the absence of quarantine text and filesystem paths.
- [x] 7.4 Implement `review/schema.py` with a closed response schema for the summary, claims, evidence candidates, verdicts, data/code plan, vision needs, derived values, gaps, questions, and recommendation; verify unknown fields and a fourth verdict are rejected.
- [x] 7.5 Implement `review/reviewer.py` to call the gateway, parse and validate the response, verify candidates, record `not_run`/`execution_disabled` for data/code, mark figure-body claims `vision_disabled`, and scope failures; verify tests cover a valid record, an invalid response, a paper failure, and a claim-scoped `model_unavailable`.

## 8. Linter, placeholders, and rendering

Covers `specs/dossier-output/spec.md`.

- [x] 8.1 Implement `validate/rules.py` for schema, required sections, the 150-word summary, locator resolution and hashes, placeholder resolution, and the numeric-literal allowlist; verify `tests/test_linter.py` covers each rule.
- [x] 8.2 Implement the verdict and policy rules: three verdicts, reason compatibility, `Verified`/`Contradicted` evidence and basis, matrix compatibility, type disputes, novelty, vision-only, confidence, recommendation, gap/question references, quarantine intersection, and policy-version drift; verify each rule has a passing and a failing test.
- [x] 8.3 Implement `validate/linter.py` to run all rules, allow only placeholder re-materialization and whitespace normalization, write `validation.json` on failure, and return a validation report; verify tests cover a deterministic repair and a missing section that cannot be repaired.
- [x] 8.4 Implement `render/placeholders.py`, `render/json.py`, and `render/markdown.py` for span/derived expansion, stable JSON, the seven Markdown sections, human-readable citations, and the 25-word quote cap; verify tests cover a resolved span, a derived value, a long quote, and a Markdown citation with no bounding box.
- [x] 8.5 Implement per-paper publication of `dossier.md`, `dossier.json`, or a failed system record with `validation.json`; verify a test publishes a passing dossier while another paper fails without blocking it.

## 9. Service and CLI

Covers `specs/cli/spec.md`.

- [x] 9.1 Implement `service/config.py` and `service/errors.py` for config loading/validation, the config hash, typed errors with problem/cause/fix, and redaction; verify tests cover a valid config, a missing role, and a message with no key or full paper text.
- [x] 9.2 Implement `service/preflight.py` for `doctor` and `plan`: Python/packages/key/JSON capability/output checks, one probe or `--no-probe`/`--mock`, inventory, call and token estimate, and cost marked unavailable; verify `plan` records no model call.
- [x] 9.3 Implement `service/review_service.py` to run the per-paper sequence, write the run manifest and events, isolate failures, and return complete/partial/invalid outcomes; verify a test with two papers where one fails still publishes the other.
- [x] 9.4 Implement `cli/main.py` and `cli/output.py` for `doctor`, `plan`, and `review`, with `--json`, `--manifest`, `--allow-in-repo`, `--mock`, and `--debug`, progress on stderr, JSON on stdout, and exit codes 0/2/3/4; verify CLI tests cover each command and exit code.
- [x] 9.5 Verify `aivony --help` and `python -m aivony --help` expose the same commands and that `--json` leaves stdout clean.

## 10. Fixture end-to-end, canaries, and paper-01 acceptance

- [x] 10.1 Author the strict mock responses for the synthetic fixture and generate the committed `examples/expected_out/<paper_id>/dossier.md` and `dossier.json`; verify a fresh mock run reproduces them and the linter passes.
- [x] 10.2 Add the end-to-end canary tests: separate correction, embedded correction, and instruction span; verify the verdicts and recommendation are identical with and without each correction and the bodies never appear in prompts, store, logs, or dossiers.
- [x] 10.3 Run `aivony review .ai/data/01_Meigs_2008_Type_2_Diabetes --manifest .ai/data/sources.csv --out <local-run-dir>` with a configured provider and verify exit 0 and a lint-clean dossier; if no provider key is configured, report the missing variable and do not fabricate the dossier.
- [x] 10.4 Finish the README quickstart with install, `doctor`, `plan`, `review`, `--mock`, environment variables, output tree, limitations, and the design link; verify every documented command runs as written, including the mock review without a key.
- [x] 10.5 Run the full offline gate (`ruff`, `pyright`, `pytest`, schema drift, hygiene, mock end-to-end) and `openspec validate add-core-review-slice --strict`; verify all pass and the repository contains no competition data, key, or unexpected large binary.

## Workflow follow-up

- Archive the change after the implementation and review are accepted.
- Record the real paper-01 provider, model, time, and cost in the later run-details change; do not add them to this slice.
