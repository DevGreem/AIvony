# Proposal

## Why

A judging collection may contain a paper too large for the provider's context, and a real run can hit a rate limit or a deadline after several papers. Today the too-long policy is hardcoded to `stop`, there is no response cache, and `review` refuses an existing run directory, so a quota stop throws away completed work and forces a full re-spend.

The design lists a cache, `--resume`, the ask/stop/summarize choice, and the too-long record as M2; they are the difference between a resilient judge run and a failed one.

## What Changes

- Add a token threshold per paper/provider and `--on-too-long ask|stop|summarize`; default `ask` on a TTY and `stop` otherwise. Record the choice in the run manifest.
- `stop` marks the paper `too_long`, records `sections_not_assessed`, and continues with other papers; the run exits 3.
- `summarize` uses a deterministic extract (abstract, headings, tables/captions), never sends the missing sections to the reviewer, caps recommendation confidence at `medium`, and validates as a too-long record.
- Add a response cache keyed by provider, model, prompt hash, schema version, and temperature. A cache hit makes no network call and is recorded as a hit.
- Add `--resume <run-dir>`: replay the cache, skip already published papers, continue missing or failed papers, and publish each result once. The lockfile prevents concurrent writers.
- Enforce provider RPM, TPM, and RPD limits with a token bucket, persisted daily counters, `Retry-After` handling, and a hard retry cap. `plan` and `doctor` compare the estimate with the remaining quota and warn or stop before spend.
- Honor `--max-requests`, `--budget-usd`, and the deadline: stop starting new work, write what exists, print the resume command, and exit 3.
- Keep the exit-code contract: 0 complete, 2 preflight, 3 partial, 4 validation.

## Capabilities

### New Capabilities

- `run-resilience`: too-long handling, the response cache, resume/checkpoint replay, budget/deadline stops, and the idempotent partial-run contract.

### Modified Capabilities

- `cli`: `review` accepts `--resume` and `--on-too-long` and reports the resume path when a run stops early.
- `model-gateway`: cacheable calls use the response cache and record a hit without a provider request; provider rate limits are enforced before a call.
- `claim-review`: a too-long paper produces a valid `too_long` dossier with the sections it did not assess.

## Impact

- `src/aivony/review/too_long.py`, `src/aivony/llm/cache.py`, `src/aivony/llm/limiter.py`, `src/aivony/llm/gateway.py`, `src/aivony/llm/__init__.py`.
- `src/aivony/service/review_service.py`, `src/aivony/service/preflight.py`, `src/aivony/cli/main.py`, `src/aivony/types/run.py`, `src/aivony/store/files.py`, `src/aivony/store/repository.py`.
- `src/aivony/validate/rules.py`, `src/aivony/render/markdown.py`, `tests/`, `README.md`.
- No policy-matrix change; the confidence cap reuses the existing `medium` rule.

## Sequencing

- Priority: P0; protects the hidden-set run from context overflow and quota stops.
- Depends on: none. Benefits from `add-collection-artifacts` for the partial index.
- Blocks: none.
