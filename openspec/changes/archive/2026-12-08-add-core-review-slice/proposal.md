# Proposal

## Why

The project has a complete design ([docs/design/aivony.md](../../../docs/design/aivony.md)) but no runnable code, and the competition deadline is 2026-12-09. The highest-risk assumption is not architecture but whether the traceability bet survives contact with a real paper: parse a folder, extract claims, run one review, and emit a dossier whose every citation passes a mechanical linter. This change builds that vertical slice before spending time on the collection summary, inspector, UI, and graded documents.

## What Changes

- **Repository skeleton and hygiene**: `pyproject.toml` (Python 3.12–3.14, `src/` layout, `aivony` entry point), `src/aivony/`, `tests/`, `examples/`, minimal offline CI, extended `.gitignore`, `LICENSE` (MIT), a repository hygiene script, and a minimal README quickstart.
- **Domain types and Review Policy**: enums, locators, claims, evidence, dossier, run and config models; `policy.py` as the single versioned source for the claim-type/evidence/basis matrix, confidence scales, and recommendation function.
- **Four-phase ingestion**: `ingest_files` → `parse_memory` → `classify_pages` → `persist_visible`, with file-, page-, and span-level quarantine, a visible-only store, and canaries for a separate correction file, an embedded correction page, and an instruction-like span in the visible article.
- **Minimal parser**: page-anchored text and bounding boxes with `pypdfium2`, tables with `pdfplumber`, CSV/XLSX/XLS/RDA/`.Rd` reading, section heading maps, scanned-page detection, and the seven locator kinds (six produced in this slice; `image_transcription` is defined for later vision work).
- **Review core**: `extract_claims`, `classify_types`, `review` with the reviewer role, a minimal OpenAI-compatible gateway with a deterministic mock, evidence candidates, provisional verdicts, placeholders, and structured gaps/questions/recommendation.
- **Dossier output**: the linter over the final record (schema, locators, placeholders, matrix, confidence, recommendation, word count, quarantine intersection) and Markdown/JSON rendering. In this slice the review record is promoted to the dossier; `apply_checks` and `synthesize` are not implemented, and the data/code section records `not_run`.
- **CLI**: `aivony plan`, `aivony doctor`, and `aivony review` with the exit-code and `--json`/`--manifest`/`--allow-in-repo`/`--mock` surface needed by the slice.
- **Fixtures**: a generated synthetic paper with two article pages plus an embedded correction page, CSV and correction canaries, a committed mock-run dossier that passes the linter, and a locally produced paper-01 dossier. The paper-01 dossier is a local run artifact under `~/.aivony/out`, not a committed file; only the synthetic fixture's dossier is committed.

## Capabilities

### New Capabilities

- `review-policy`: the normative claim-type, evidence-tier, verdict, confidence, and recommendation rules, and the domain vocabulary they constrain.
- `paper-ingestion`: folder intake, four-phase visible/quarantine manifests, page- and span-level deny-overrides, and the three correction/instruction canaries.
- `document-parsing`: page-anchored PDF text, tables, spreadsheets and R data, section maps, parse quality, and locator encoding.
- `model-gateway`: provider and role configuration, one completion path over OpenAI-compatible endpoints, normalized call records, and an offline mock.
- `claim-review`: claim extraction, claim-type classification, the per-paper review call, evidence candidates, placeholders, and the review record.
- `dossier-output`: mechanical validation of the final dossier and Markdown/JSON rendering with resolved citations.
- `cli`: the `plan`, `doctor`, and `review` commands, their pre-spend checks, output channels, and exit codes.
- `repository-hygiene`: distributable repository contents, competition-data boundaries, license/credits, and offline CI.

### Modified Capabilities

None; this is the first change and `openspec/specs/` is empty.

## Impact

- **New code**: `src/aivony/` (types, policy, ingest, parse, classify, review, llm, validate, render, store, service, cli), `tests/`, `examples/`, `scripts/`, `.github/workflows/ci.yml`.
- **New dependencies**: `pypdfium2`, `pdfplumber`, `openpyxl`, `xlrd`, `rdata`, `pydantic`, `typer`, `rich`, `openai`, `httpx`; dev: `pytest`, `ruff`, `pyright`, `reportlab`, `xlwt`.
- **New artifacts**: `schemas/dossier.schema.json`, `.env.example`, `config.example.toml`, `CREDITS.md`, `examples/expected_out/<paper_id>/dossier.md` and `dossier.json` (mock run), `scripts/make_fixture.py`.
- **Data**: reads the git-ignored `.ai/data/` starter collection; writes only to `~/.aivony` unless `--allow-in-repo` is passed.
- **Not in this change**: NiceGUI UI, agentic inspector, resolver, vision, collection summary, full run log, `apply_checks`/`synthesize`, `too_long` ask/stop/summarize, quality rubric, writeup, video, multi-provider cache/limiter/pricing, complete error taxonomy, and the M2–M5 test matrix.
- **Reference**: the architecture, contracts, and milestone definitions remain in [docs/design/aivony.md](../../../docs/design/aivony.md); this proposal intentionally does not reproduce them.
