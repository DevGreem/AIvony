# Parallel execution plan

This file is a coordination aid for the active OpenSpec changes. It is not a
change and is ignored by `openspec validate`.

## Backlog

| Change | Priority | Depends on | Main files |
| --- | --- | --- | --- |
| `add-multi-pdf-support` | P0 | none | `parse/document.py`, `types/dossier.py`, `store/migrations.py`, `validate/rules.py` |
| `add-cost-ledger` | P0 | none | `llm/*`, `pricing.json`, `service/preflight.py` |
| `add-deterministic-data-checks` | P0 | none | `parse/code.py`, `inspect/checks.py`, `inspect/apply.py`, `store/migrations.py` |
| `add-collection-artifacts` | P0 | `add-cost-ledger` for populated cost | `review/summary.py`, `render/index.py`, `render/summary.py`, `render/run_log.py`, `service/review_service.py` |
| `add-run-resilience` | P0 | none | `review/too_long.py`, `llm/cache.py`, `llm/limiter.py`, `service/review_service.py` |
| `add-sandboxed-code-execution` | P1 | `add-deterministic-data-checks` | `inspect/tools.py`, `inspect/sandbox.py`, `inspect/inspector.py`, `service/review_service.py` |
| `add-vision-transcription` | P1 | none; `add-cost-ledger` for image cost | `parse/images.py`, `inspect/vision.py`, `review/reviewer.py` |
| `add-quarantine-controls` | P1 | none | `service/release_held.py`, `classify/*`, `llm/gateway.py`, `cli/main.py` |
| `add-resource-resolver` | P2 | none; `add-sandboxed-code-execution` for the fetch tool | `resolve/*`, `service/review_service.py` |
| `add-strict-json-schema` | P1 | wave-1 integration for `service/preflight.py` | `types/run.py`, `llm/*`, `service/preflight.py`, `config.example.toml` |
| `add-browser-ui` | P1 | core service | `ui/*`, `cli/main.py`, `pyproject.toml` |
| `add-desktop-ui` | P2 | `add-browser-ui` | `ui/native.py`, `cli/main.py`, `pyproject.toml` |
| `add-starter-collection-calibration` | P0 | a provider key; benefits from P0 changes | `.ai/`, tests, prompt/cap constants |
| `add-submission-package` | P0 | `add-starter-collection-calibration`, `add-collection-artifacts`, `add-cost-ledger` | `docs/*`, `README.md`, `CREDITS.md` |

## Shared hotspots

These files are touched by several changes. Land one change at a time in these areas, or keep each agent's diff small and rebase before merging:

- `src/aivony/service/review_service.py`
- `src/aivony/cli/main.py`
- `src/aivony/store/migrations.py`
- `src/aivony/types/run.py`
- `src/aivony/validate/rules.py`
- `README.md`

## Suggested batches

1. **Structural batch (parallel):** `add-cost-ledger`, `add-multi-pdf-support`.
   They touch different subsystems; merge cost first because collection artifacts consume its fields.
2. **Data batch (parallel, then merge):** `add-deterministic-data-checks`, `add-quarantine-controls`, `add-strict-json-schema`.
   Checks and quarantine both touch migrations; merge the checks migration first and rebase the quarantine migration. Strict schema only touches the gateway/preflight, so it can run alongside them.
3. **Run-level batch:** `add-collection-artifacts`, then `add-run-resilience`.
   Both edit the service loop; landing them in this order avoids a large rebase.
4. **Quality batch (parallel):** `add-sandboxed-code-execution`, `add-vision-transcription`.
   Both edit the reviewer/service; keep the data/code hook and the vision hook separate.
5. **Optional batch:** `add-resource-resolver`, `add-browser-ui`.
   The browser UI can start now against the current service; it must degrade gracefully around the features that are still landing.
6. **Native batch:** `add-desktop-ui` after `add-browser-ui`.
7. **Final batch:** `add-starter-collection-calibration`, then `add-submission-package`.
   The first produces real numbers and a real failure; the second writes them down.

## Agent prompt template

> Implement OpenSpec change `<name>` in this repository. Read
> `openspec/changes/<name>/proposal.md`, `specs/`, `design.md`, and `tasks.md`.
> Work in a dedicated git worktree. Do not edit other active changes. Keep the
> change's file ownership; if you must touch a shared hotspot, keep the diff
> minimal and note it. Verify with the commands in the tasks, including
> `openspec validate <name> --strict`. Do not archive the change until the user
> asks.
