# Tasks

## 1. Price table and lookup

- [ ] 1.1 Create `pricing.json` with the configured example providers and a documented entry schema; verify JSON parsing and the provenance fields in a unit test.
- [ ] 1.2 Implement `llm/pricing.py` with tier/date lookup, exact/alias model matching, freshness reporting, and `None` for unknown prices; verify each branch with unit tests.
- [ ] 1.3 Change `LLMCall.cost_free_usd` and `LLMCall.cost_paid_usd` to `float | None` and update the store/run-log consumers; verify existing rows and mock runs still load.

## 2. Gateway and aggregation

- [ ] 2.1 Compute free and paid cost in the gateway from usage and the resolved model; verify a priced call, a router call, a free-tier call, and an unpriced call.
- [ ] 2.2 Add per-paper cost aggregation and a partial-cost marker; verify two papers, a failed paper after some calls, and a paper with one unpriced call.
- [ ] 2.3 Add `--json`/text fields for cost availability and totals in the run result; verify no key or prompt text appears.

## 3. Plan and doctor

- [ ] 3.1 Make `plan` estimate per-paper and collection cost from the token estimate and pricing; verify the priced and unpriced cases.
- [ ] 3.2 Make `doctor` report unpriced configured roles as a warning; verify it does not fail preflight.
- [ ] 3.3 Update `config.example.toml` and `README.md` with the pricing file, cost fields, and the unavailable contract; verify the documented commands run.

## 4. Integration

- [ ] 4.1 Wire the run log/index fields from `add-collection-artifacts` to the new cost values; verify a mock run renders `unavailable` rather than zero when prices are absent.
- [ ] 4.2 Add pricing fixtures for the tests without network access; verify the offline suite passes.
- [ ] 4.3 Run `uv run pytest -q`, `uv run ruff check .`, `uv run pyright`, and `uv run openspec validate add-cost-ledger --strict`; verify all pass.

## Workflow follow-up

- Archive the change and sync the `cost-accounting`, `model-gateway`, and `cli` main specs.
