# Proposal

## Why

A run is identified only by a generated ID such as
`mini_paper-20261209-101500-a1b2`, and the UI, the CLI, and the run log show
that ID everywhere. A user who compares several runs has to remember which
timestamp was the baseline, which one used vision, and which one was the final
submission run.

The gateway speaks one wire format: OpenAI-compatible `POST /chat/completions`.
Claude exposes a different Messages API (`POST /messages`, `x-api-key`,
`anthropic-version`). The optional vision stage exists but the only documented
way to use it is an OpenAI-compatible provider with vision support. A judge or
author who already has a Claude key cannot use it without a translation proxy.

The run log and the paper index already store `elapsed_ms`, but the default CLI
output never shows it. The user cannot tell how long a paper took without
opening `run_log.json` or `index.md`.

## What Changes

- Add an optional, user-chosen **run name** (`--name`). It is a label stored in
  the run manifest, the run database, the run log, and the history entry; it is
  never the run ID, never part of a path, and never a lookup key. Existing runs
  without a name keep showing their ID.
- Add `api_format = "openai" | "anthropic"` to each provider. `anthropic` calls
  `POST {base_url}/messages` with `x-api-key` and `anthropic-version`, maps text,
  base64 images, usage, model version, and errors into the existing normalized
  call record, and supports the optional **vision** role. JSON output stays
  prompt-driven because the Messages API has no `response_format`; the prompts
  already embed the schema.
- Tools are not supported on the Anthropic format in this change: a provider
  that declares `supports_tools = true` or `supports_json_schema = true` with
  `api_format = "anthropic"` fails capability validation with an actionable
  message. The OpenAI path is unchanged.
- Show per-paper and total elapsed time in `aivony review` text and JSON output,
  and in the UI run page and history list. Reuse the timestamps already stored;
  `None` stays `unavailable`, never `0`.
- Document Anthropic-compatible endpoints (any endpoint implementing the same
  Messages API), the required `base_url` shape, the vision role example, and the
  tool/schema limitation.

## Capabilities

### New Capabilities

- `run-metadata`: the optional run name as a label, the per-paper and total
  elapsed reporting, and the honest fallback for legacy runs without either.

### Modified Capabilities

- `model-gateway`: providers declare one of two wire formats; the Anthropic
  Messages API is a first-class transport with the same cache, limiter, cost,
  retry, and call-record behaviour; unsupported tool/schema combinations fail at
  preflight.
- `cli`: `review` accepts `--name` and reports per-paper and total elapsed time
  in text and JSON output.

## Impact

- `src/aivony/types/run.py`, `store/migrations.py`, `store/repository.py`,
  `service/review_service.py`, `service/history.py`, `render/run_log.py`,
  `render/index.py`, `cli/main.py`, `cli/output.py`.
- `src/aivony/llm/gateway.py`, `llm/providers.py`, `llm/__init__.py`,
  `llm/anthropic.py` (new), `service/preflight.py`.
- `src/aivony/ui/state.py`, `ui/screens.py`.
- `schemas/run_log.schema.json`, `examples/expected_out/run_log.json`,
  `examples/expected_out/index.md`, `pricing.json` (only verified prices).
- `README.md`, `config.example.toml`, `.env.example`, `docs/design/aivony.md`.
- No new dependency: the Anthropic transport uses the existing `httpx`; the
  `openai` SDK stays the OpenAI transport. No change to the dossier schema, the
  policy, or the exit-code contract.

## Sequencing

- Priority: P1; usability of the run list and an alternative vision provider.
- Depends on: the branch content of `local/ui-all` (browser UI, vision, cache,
  run history, reasoning). It does not depend on an unmerged change.
- Blocks: none. A later change may add Anthropic tool use and a rename action.
