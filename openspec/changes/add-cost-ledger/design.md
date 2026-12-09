# Design

## Context

`LLMCall` already carries `cost_free_usd` and `cost_paid_usd` as floats defaulting to zero, and `papers.cost_usd` already exists. The gateway currently hardcodes both call costs to zero. `plan` has `estimated_cost_usd` and a `cost_note` fixed to “pricing deferred”. No price table exists.

See `proposal.md` for motivation. The design's cost ledger requirements are in `docs/design/aivony.md` §7 and §14.

## Goals / Non-Goals

**Goals:**

- One committed, auditable price table with provenance.
- Separate free-tier and paid-equivalent cost per attempt, paper, and run.
- Cost estimates in `plan` and explicit “unavailable” states.
- No secrets or paper text in cost artifacts.

**Non-Goals:**

- Billing reconciliation with a provider invoice.
- Currency conversion.
- Dynamic price scraping at run time.
- Charging or enforcing a budget; the existing budget caps stay as they are.

## Decisions

### D1. Prices are static data with provenance

`pricing.json` is the only source. An entry is keyed by `provider_id`, `model`, `tier`, and `effective_from`; the lookup picks the latest entry not after the run date. Each entry carries the five per-million prices, `source_url`, and `retrieved_at`. A freshness window (default 180 days) marks old entries as stale in the plan/doctor output but does not block a run.

Alternative considered: read prices from the provider API. Rejected for determinism, offline tests, and the rules' requirement that a judge can run with their own key.

### D2. Model matching is exact first, alias second

The lookup first matches the configured model, then the provider-returned model version, then a small alias map (for example a dated snapshot to its base model). A generic router such as `openrouter/auto` is deliberately unpriced: its actual model is only known after the call, so the call uses the returned model version when available and marks cost unavailable otherwise. This avoids inventing a price for a router.

### D3. Unavailable is `None`, not zero

`LLMCall.cost_free_usd` and `LLMCall.cost_paid_usd` become `float | None`. A zero means “measured zero” (free tier, or a cached hit); `None` means “no price”. The SQLite columns are nullable, so no migration is needed. The run log and index render `unavailable` for `None`. This is the only way to keep the deliverable honest.

### D4. Free and paid are independent views

`cost_free_usd` is what the configured tier actually pays (zero for a free tier). `cost_paid_usd` is the paid-equivalent price of the same usage. They are never summed. A paid-tier provider may have both values equal; a free-tier provider has a zero free value and a positive paid equivalent when a paid entry exists. A cached response records zero provider cost and `cached_tokens > 0`.

### D5. Cost is computed in the gateway, aggregated in the service

The gateway has the usage and the resolved provider/model, so it computes per-attempt cost before emitting the call. The service sums the stored call rows after each paper and writes `papers.cost_usd`; if any call is unpriced, it records the paper cost as partial (a nullable `cost_usd` plus a metadata flag) instead of a misleading total. The run log reads the same rows; there is no second accounting path.

### D6. Plan is an estimate, not a quote

`plan` reuses the token estimate already produced by `preflight.py` and applies the same price table, adding a stated assumption about cached and output tokens. It reports a range or a single estimate with the assumption; it never claims a measured cost. `doctor` treats an unpriced role as a warning, not a preflight failure, because a run can still proceed and report unavailable cost.

## Risks / Trade-offs

| Risk | Mitigation |
| --- | --- |
| Prices drift from the provider. | `source_url`, `retrieved_at`, and a stale warning; the table is updated by a small data change, not code. |
| Router models hide the real model. | Price the returned model version; mark unavailable when it is unknown. |
| A retry is counted twice. | One row per attempt is intentional: each attempt consumed tokens; the run log labels retries. |
| A paper total hides an unpriced call. | Mark the total partial and keep the per-call `None`. |
| Free-tier semantics differ by provider. | The tier is explicit in config; free cost is zero only when the entry says so. |

## Migration Plan

Additive and local. The price table and lookup module are new; nullability changes are compatible with existing SQLite rows. Existing runs keep their zero costs and are not retroactively priced. Rollback restores the zero defaults and removes the table from the plan/doctor output.

## Open Questions

None. The exact alias map can grow with the providers used in `add-starter-collection-calibration`.
