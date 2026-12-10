# Tasks

## 1. Run metadata

- [x] 1.1 Add `name: str | None = None` to `RunManifest`, `RunLog`,
  `RunHistoryEntry`, and `RunResult`; add `PaperResult.elapsed_ms` and
  `RunResult.elapsed_ms`. Verify the defaults keep every existing constructor
  call valid.
- [x] 1.2 Add `runs.name TEXT` and schema version 7 with an additive
  `ALTER TABLE` migration; write and read it in `Repository.insert_run` and
  `Repository.get_run`. Verify an old version-6 database migrates and reads a
  `NULL` name.
- [x] 1.3 Add `ReviewService(name=...)` with trim/empty/80-character/control
  validation, store the name in the manifest, and pass it to the run log and
  result. Verify `--name "  baseline  "` stores `baseline` and an empty value
  stores `None`.
- [x] 1.4 Read the name in `DefaultRunHistory` from `run_log.json`; expose it in
  `RunHistoryEntry` and `RunResult`. Verify a log without `name`, a malformed
  log, and a dossier-only run fall back to the run ID without raising.
- [x] 1.5 Emit `name` in `run_log.json` and use it in the index header
  (`# Paper index: <name> (<run_id>)`). Verify the no-name header is unchanged.

## 2. Timing

- [x] 2.1 Add a shared human-duration helper for the CLI (`842 ms`, `12.3 s`,
  `1m 02s`) and render per-paper and total elapsed time in the text output;
  `None` renders `unavailable`. Verify a finished paper, a missing end time,
  and a sub-second value.
- [x] 2.2 Add `elapsed_ms` to every paper entry and the top level of the
  `review --json` payload. Verify the fields are integers or null and never
  negative.
- [x] 2.3 Add `RunHistoryEntry.elapsed_ms` from the run-log timestamps and
  expose it to the UI view model. Verify an old log without `ended_at` yields
  `None`.

## 3. Anthropic-compatible transport

- [x] 3.1 Add `ProviderConfig.api_format: Literal["openai", "anthropic"] =
  "openai"` and parse it from TOML. Verify the default keeps old configs valid
  and an unknown value is rejected.
- [x] 3.2 Refactor the gateway so the prompt hash, quarantine check, vision
  check, cache, limiter, retry cap, cost, and call record are shared, and the
  OpenAI call is one transport behind the same normalized completion. Verify the
  entire pre-existing `tests/test_gateway.py` passes unchanged.
- [x] 3.3 Add `src/aivony/llm/anthropic.py` (or an equivalent transport module)
  that posts to `{base_url}/messages` with `x-api-key` and
  `anthropic-version: 2023-06-01`, maps system messages, text and base64 image
  blocks, usage (`input_tokens`, `output_tokens`, `cache_read_input_tokens`),
  `model`, and `stop_reason`. Verify text, JSON, and image requests with
  `httpx.MockTransport`; assert the base64 payload and key are absent from the
  call record.
- [x] 3.4 Map Anthropic HTTP and connection errors to the existing failure
  classes and honour `Retry-After` with the same hard cap. Verify 401, 429 with
  retry, 5xx, and a malformed JSON body.
- [x] 3.5 Extend capability validation: `api_format="anthropic"` requires
  `supports_json=true`, rejects `supports_json_schema=true`, and rejects
  `supports_tools=true`; a tool request that reaches the transport fails before
  the network call. Verify `doctor` reports an actionable message and
  `--vision` accepts an Anthropic provider with `supports_vision=true`.
- [x] 3.6 Add verified Claude rows to `pricing.json` only when the price and
  source URL are verified; otherwise leave them absent and make the unavailable
  behaviour explicit in the docs. Verify `pytest tests/test_pricing.py`.

## 4. UI

- [x] 4.1 Add a `Run name (optional)` field to the new-run form, pass it through
  `RunOptions` and `ReviewService`, and trim/ignore an empty value.
- [x] 4.2 Show the name (fallback `run_id`) in the run list and run page, plus
  the total and per-paper duration; unavailable stays `unavailable`.
- [x] 4.3 Add the `API format` selector to the provider card, write
  `api_format` into the provider document, and show the Anthropic
  tools/schema warning. Verify a load → edit → save round-trip preserves it.
- [x] 4.4 Extend the offline UI tests for the name field, name fallback,
  duration present/unavailable, and the `api_format` round-trip.

## 5. Documentation

- [x] 5.1 Document `--name`, the name-as-label rule, and the timing output in
  `README.md`; include the `--json` field names.
- [x] 5.2 Document `api_format`, the Messages API contract, the `base_url`
  shape, the Claude vision-role example, and the tools/strict-schema limitation
  in `README.md`, `config.example.toml`, and `.env.example`.
- [x] 5.3 Update `docs/design/aivony.md` for `ProviderConfig.api_format`,
  `RunManifest.name`, and the timing projection. State the no-new-dependency
  decision and the pricing caveat.

## 6. Integration

- [x] 6.1 Run `uv run ruff check .`, `uv run pyright`, and `uv run pytest -q`
  in the feature worktree; fix only integration errors, without changing the
  contract.
- [x] 6.2 Run `uv run aivony review examples/mini_paper --mock --name "smoke
  run" --json`; verify the name, per-paper time, total time, run log, and the
  committed schema.
- [x] 6.3 Run `uv run aivony doctor --mock` and one offline UI smoke test; verify
  the mock path still needs no key.
- [x] 6.4 Run `openspec validate add-run-metadata-and-anthropic --strict` and
  update the checkboxes above with evidence.
