# Proposal

## Why

The browser UI shows the final dossier, but not how the model reached it. Some
providers now return the model's own reasoning text (`reasoning_content` or
`reasoning`) next to the answer. Capturing that text gives the user a visible
"show your work" surface, helps explain a surprising verdict, and makes the demo
more convincing. It is not evidence: the dossier, the verdicts, the confidence,
and the recommendation must not consume it.

Not every provider returns reasoning. The feature must degrade to an explicit
"not available" state and must never invent a reasoning text. Token streaming is
out of scope: the gateway still returns one response per call, but the service
emits a progress event after each completed call so the run page can show the
reasoning while the run is still in progress.

## What Changes

- Capture the provider's reasoning text in the gateway's normalized
  `LLMResponse` (`reasoning_content` first, then `reasoning`), capped per call,
  and store it in the response cache so a cache hit can replay it.
- Publish per-scope reasoning artifacts under the run directory:
  - `.reasoning/papers/<paper_id>.json` for every model call attributed to a paper;
  - `.reasoning/collection.json` for run-level calls such as the collection
    summarizer.
  Each record carries the role, provider, returned model, reasoning token count,
  timestamp, call ID, and the reasoning text. The artifact is append-only across
  a resume, written atomically, capped, and never fails a run.
- Show a collapsed **Model reasoning (not evidence)** panel on the dossier page
  and a collection-reasoning panel on the run page. The text is escaped and
  rendered as plain text; a missing artifact shows an explicit not-available
  state.
- Emit a `ReasoningProgress` event after each recorded model call and show a
  live **Live model reasoning (not evidence)** panel on the run page while
  `start()` is still running. The live panel is bounded and ephemeral; the
  published artifacts remain the source of truth and replace it when the run
  finishes.
- Keep the UI service-only and artifact-based: it reads `.reasoning/*.json` from
  the published run directory and imports no store, service, or pipeline module.
- Add offline tests for extraction, cache round-trip, service attribution and
  caps, UI parsing, escaping, and the unavailable state.
- Update `README.md` and the UI section of `docs/design/aivony.md`.

Out of scope: live token streaming; changing the dossier schema, verdicts,
policy, cost, store schema, CLI flags, or exit codes; including reasoning in the
dossier or evidence; sending reasoning anywhere.

## Capabilities

### New Capabilities

- `ui-reasoning`: the reasoning artifact schema and publication, the per-paper
  and collection panels, the escaped read-only rendering, the not-available
  state, the service-only boundary, and the "not evidence" rule.

### Modified Capabilities

- `model-gateway`: the normalized response carries the provider's reasoning
  text, bounded and optional, and the response cache round-trips it.

## Impact

- `src/aivony/types/reasoning.py` (new), `src/aivony/types/run.py`
  (`LLMResponse.reasoning`), `src/aivony/types/__init__.py`.
- `src/aivony/llm/reasoning.py` (new), `src/aivony/llm/gateway.py`,
  `src/aivony/llm/cache.py`, `src/aivony/llm/mock.py`, `src/aivony/llm/__init__.py`.
- `src/aivony/service/reasoning.py` (new), `src/aivony/service/review_service.py`,
  `src/aivony/service/__init__.py`.
- `src/aivony/ui/state.py`, `src/aivony/ui/screens.py`.
- `tests/test_gateway.py`, `tests/test_cache.py`, `tests/test_mock.py`,
  `tests/test_reasoning.py` (new), `tests/test_ui_state.py`,
  `tests/test_ui_pages.py`.
- `README.md`, `docs/design/aivony.md`.
- No change to the dossier schema, verdicts, policy, store schema, cost, CLI
  flags, or exit codes.

## Sequencing

- Priority: P2; explainability and demo value, not a graded artifact.
- Depends on: the current `feat/wave2-integration` base (browser UI, run history,
  configuration editor, gateway cache) only.
- Blocks: none. It is independent of the review pipeline and can land without
  touching the policy or the dossier contract.
