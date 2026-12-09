# Proposal

## Why

The competition explicitly scores speed and cost and requires estimated time and API cost per paper and per collection. The current `plan` marks cost as “pricing deferred”, and the gateway records `cost_free_usd = 0.0` and `cost_paid_usd = 0.0` for every call, so the run details deliverable cannot be produced and cost efficiency cannot be demonstrated.

## What Changes

- Add a committed `pricing.json` keyed by provider, model, tier, and effective date, with input, cached, output, reasoning, and image prices per million tokens plus `source_url` and `retrieved_at`.
- Add `llm/pricing.py` to load, validate, and look up prices; never hardcode prices in code.
- Make the gateway compute free-tier and paid-equivalent cost for each attempt and fill the existing `LLMCall.cost_free_usd` and `cost_paid_usd` fields. Unknown prices are recorded as unavailable, not as zero.
- Make `plan` estimate cost per paper and per collection from pricing, and say which models are unpriced; `doctor` reports unpriced configured roles.
- Aggregate per-paper cost into the `papers` table and expose run totals to the run log from `add-collection-artifacts`.
- Update the README and `config.example.toml` with the pricing file and cost reporting.

## Capabilities

### New Capabilities

- `cost-accounting`: the versioned price table, per-attempt cost computation, per-paper and run totals, and the unavailable-price contract.

### Modified Capabilities

- `model-gateway`: every attempt carries free and paid cost when a price entry exists, without inventing a price.
- `cli`: `plan` reports a cost estimate when pricing is available instead of always marking it deferred.

## Impact

- `pricing.json`, `src/aivony/llm/pricing.py`, `src/aivony/llm/gateway.py`, `src/aivony/llm/__init__.py`.
- `src/aivony/service/preflight.py` (`plan` and `doctor`), `src/aivony/service/review_service.py` (per-paper cost), `src/aivony/store/repository.py` (cost aggregation).
- `src/aivony/cli/main.py` (plan fields), `tests/`, `README.md`, `config.example.toml`.
- No policy, dossier-schema, or exit-code change.

## Sequencing

- Priority: P0; speed and cost are scored, and the run details require cost.
- Depends on: none.
- Blocks: the populated cost fields in `add-collection-artifacts` and `docs/RUN_DETAILS.md`.
