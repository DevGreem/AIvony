# Design

## Context

The browser UI renders a completed run from `RunResult` and the published files
under the run directory. It has no live per-paper progress: `ReviewService.start`
returns the completed result and the view is rebuilt once. The gateway is a
non-streaming OpenAI-compatible client that normalizes one response per attempt
and records one `LLMCall` per attempt. The response cache stores the normalized
text, data, finish reason, token categories, and model version.

`add-browser-ui` design D4 deferred live progress to an additive follow-up. This
change does not implement that follow-up. It adds a smaller, honest surface: the
reasoning a provider already returns, captured per call and shown with the
finished run.

## Goals / Non-Goals

**Goals:**

- Capture optional reasoning text without changing any caller or any prompt.
- Publish a bounded, auditable, per-paper and per-run artifact.
- Show the reasoning in the UI, escaped and read-only, when it exists.
- Keep the UI service-only and make a missing provider reasoning an explicit
  "not available" state.
- Keep reasoning out of the dossier, the verdicts, the evidence, and the logs.

**Non-Goals:**

- Token streaming or a per-token progress channel. Progress is per completed
  model call.
- A chain-of-thought parity claim: the provider may return a summary, a redacted
  trace, or nothing.
- A new model provider, a provider capability flag, or a configuration toggle.
- Storing reasoning in SQLite, the run log, the dossier, or the prompt hash.
- Grading, scoring, or treating reasoning as evidence.

## Decisions

### D1. Capture the reasoning the provider already returns; do not stream

The existing client calls `chat.completions.create` without `stream=True` and
returns one normalized response. Adding streaming would change the retry, cache,
cost, limiter, and tool-call paths, and would require a progress channel from
`ReviewService` to NiceGUI. The reasoning text is not needed to decide anything,
so a non-streaming capture is the smallest change that satisfies "see the
model's reasoning". The UI shows reasoning when the run view refreshes, exactly
like the dossier.

Alternative considered: a streaming callback from the gateway to the UI.
Rejected for this change: it adds several failure modes and a new public event
surface for a diagnostic, non-graded feature.

### D2. The gateway normalizes reasoning defensively

`LLMResponse` gains `reasoning: str = ""`. The gateway reads the provider
message with `getattr` and a fixed precedence:

1. `reasoning_content` (DeepSeek, Qwen, vLLM, and compatible endpoints);
2. `reasoning` (OpenRouter and compatible endpoints).

A string is used as is. A list is joined from its string items and items with a
`text` string. Any other shape is ignored. Absence is not an error: the field is
empty and the UI shows not available. The OpenAI SDK keeps unknown response
fields (`extra="allow"`), so the adapter does not depend on a provider-specific
type. A future provider that names the field differently simply yields the
not-available state until the extractor is extended.

### D3. Reasoning is a published artifact, not a store column

The service writes one JSON artifact per scope:

- `<run>/.reasoning/papers/<paper_id>.json` for calls attributed to a paper;
- `<run>/.reasoning/collection.json` for run-level calls (the summarizer).

The path is derived from the run directory and the paper ID; it is not added to
`PaperResult.dossier_paths`, so the run history backend and the published
dossier contract do not change. The directory is hidden (`.reasoning/`) so it
cannot collide with a paper directory named `reasoning`, and the service skips
an unsafe scope (empty, path separators, `.`, `..`, or `.reasoning`) instead of
writing outside the run directory. The UI reads the artifact directly, as it
already reads `index.md`, `collection_summary.md`, and `run_log.json`. Old runs
and runs without reasoning have no artifact and render the not-available state.

A record is appended only when the provider returned a non-empty reasoning
string. A resume reopens the same run directory and appends to the existing
artifact, so attempts are preserved and auditable by `call_id`. Writes are
atomic (temporary sibling plus `os.replace`), bounded, and best-effort: a write
failure never fails the run.

### D4. One wrapper attributes reasoning exactly like the call recorder

`CallRecorder` already resolves the paper for every attempt: `begin_paper` before
a paper and `begin_run_scope` before the collection summary. The new
`ReasoningRecorder` wraps the same `LLMClient` and mirrors those two calls. It
uses `request.paper_id` when present, otherwise the current scope. It is
inserted between the real/mock/injected client and the budget wrapper, so every
successful model call is visible to it and a quota refusal is not recorded as a
reasoning response.

### D5. The cache round-trips the bounded reasoning

The response cache is content-addressed by provider, model, prompt hash, schema
version, and temperature. Reasoning is part of the deterministic response for
that identity, so storing it makes a cache hit show the same reasoning instead of
a confusing "not available". `CacheEntry` gains `reasoning: str = ""`; old
entries deserialize to the empty string and are not discarded. The per-call cap
keeps an entry's growth bounded.

### D6. The UI parses and validates the artifact through shared types

`types/reasoning.py` defines the artifact schema and the caps. `ui/state.py`
reads the file through the existing `read_artifact` size guard, validates it
with the Pydantic model, and builds `ReasoningView`/`ReasoningCallView`. A
missing, malformed, oversized, or empty artifact becomes an unavailable view
with a note, never a traceback. The UI imports `aivony.types` only; the existing
import-boundary test still passes.

### D7. Reasoning is rendered as plain text and labeled as non-evidence

The dossier page gets a collapsed expansion. Inside, each call shows the role,
model, reasoning token count, and the text in `ui.code`, which escapes the
content and handles backticks safely. The panel carries a fixed label: the model
narration is not evidence and did not decide a verdict. The dossier Markdown,
the JSON, the run log, and the linter never see the reasoning text. The text is
selectable and copyable, like the dossier.

### D8. Tests are offline and use synthetic text

Gateway tests use the existing local HTTP stub with a `reasoning_content`
payload. Service tests use a fake client and a temporary out directory. UI tests
use a fake service and write a synthetic `.reasoning/*.json`. No test writes paper
text, a key, or a competition artifact, and no test calls a provider.

### D9. Live progress is one event per completed call, not per token

The UI runs `ReviewService.start` in a worker thread and only receives the
`RunResult` when the run ends. To show reasoning during the run, the service
accepts an optional `progress: ProgressSink` and invokes it with a
`ReasoningProgress` after each reasoning call is written. The recorder owns the
callback and swallows a sink failure, so live display never affects the run.
The callback executes in the run thread; it must be thread-safe and fast.

The UI pushes each event into a `SimpleQueue` on the `RunSession` from the
worker thread. The existing 0.75 s run-page timer drains the queue into a
bounded list and renders a "Live model reasoning (not evidence)" card while the
final view is absent. The live text is escaped, capped for display, and
ephemeral; the published `.reasoning/` artifacts remain the source of truth and
replace the live panel when `start()` returns. A missing event is not an error:
the page keeps the spinner and says it is waiting for the first model call.

This is deliberately not token streaming: the gateway stays non-streaming, and
the event carries a completed `ReasoningCall`.

## Risks / Trade-offs

| Risk | Mitigation |
| --- | --- |
| A provider names the field differently or returns no reasoning. | Empty value and an explicit not-available state; the extractor is one function to extend. |
| Reasoning is huge and grows the run directory. | 64,000 characters per call and 1,000,000 per artifact; truncation is marked. |
| Reasoning is mistaken for evidence. | Fixed panel label; reasoning is never rendered into the dossier or consumed by the linter. |
| Reasoning contains HTML, backticks, or a prompt injection. | Plain `ui.code` rendering with escaping; it is never executed or interpreted. |
| A reasoning write failure breaks a run. | Best-effort writer; OSError is swallowed and the run continues. |
| A resume duplicates or loses prior reasoning. | Append by `call_id` to the existing artifact; a malformed file is replaced, not fatal. |
| The cache grows or an old entry looks corrupt. | Per-call cap; old entries deserialize with an empty reasoning value. |
| The UI imports the service to parse the artifact. | The schema lives in `aivony.types`; the import-boundary test covers it. |
| A cache hit shows different reasoning than the original call. | Cache key is the full request identity, so the replay is the same response. |
| A slow or blocking progress sink stalls the run. | The callback runs in the run thread; the UI sink only enqueues and the docs require it to be fast and non-blocking. |
| The live list grows without bound. | The UI keeps a bounded list and drains the queue on each timer tick; the final artifacts are authoritative. |
| Live text and final artifact disagree. | The live event is built from the same `ReasoningCall` that is written to the artifact; the final view replaces the live panel. |

## Migration Plan

Additive. No database, store, dossier, policy, or CLI migration. Old runs have no
artifact and show not available. Rollback removes the extraction, the artifacts,
the panels, and the cache field; the UI and the pipeline keep working.

## Open Questions

None. The exact provider field names are handled by the documented precedence;
an unknown provider degrades to not available without a code change.
