# Design

## Context

`ReviewService.start` rejects an existing output directory, the run database is the only durable state, `_TOO_LONG_POLICY` is hardcoded to `stop`, and there is no response cache. `LLMCall.cached_tokens` exists but no cache writes it. The design requires `--resume`, `--on-too-long`, a cache, and a budget/deadline stop in M2.

See `proposal.md` for motivation and `docs/design/aivony.md` §4, §13, and §16.

## Goals / Non-Goals

**Goals:**

- Never fabricate coverage for a paper that did not fit.
- Avoid re-spending on calls that already succeeded.
- Resume a partial run safely and publish each paper once.
- Stop before a budget or deadline is exceeded, not after.

**Non-Goals:**

- Distributed workers or concurrent writes to one run.
- A second checkpoint store beside SQLite.
- Semantic or embedding cache; the key is exact.
- Retrying a permanently failed paper automatically on resume; the user can decide.

## Decisions

### D1. The threshold is derived from the provider, not a magic number

The estimator compares the assembled request plus the output reserve with the provider's `max_context` and the configured threshold (default 90% of the usable context). The check happens before the review call, after extraction and typing, because those calls already carry the paper text. A paper can be `too_long` even if the provider is large; the policy is about the request, not the PDF page count.

### D2. The too-long policy is explicit and recorded

`--on-too-long` accepts `ask`, `stop`, and `summarize`. `ask` is only used when stdin is a TTY; otherwise the default is `stop`. The effective value goes into `RunManifest.too_long_policy`. `stop` writes a `too_long` record with `sections_not_assessed` and no verdicts for the missing sections. `summarize` builds a deterministic extract from the abstract, headings, and tables/captions, sets `sections_not_assessed`, caps confidence at `medium`, and never sends the missing sections to the reviewer. Both pass the linter as system records and make the run exit 3.

Alternative considered: silently truncate the paper. Rejected because it hides missing evidence and violates the honesty goal.

### D3. The cache is a content-addressed file store

`llm/cache.py` writes one JSON file per `sha256(provider | model | prompt | schema_version | temperature)` under `<data_root>/cache/responses/`. The file contains the normalized response, usage, model version, and a timestamp; it never contains the prompt or a key. Writes are atomic (temp file + replace). A hit returns the response and marks `cache_hit=true`; a miss calls the provider. The key includes the prompt and schema versions, so a policy or prompt change invalidates old entries without a manual purge.

### D4. Resume uses the run store as the only checkpoint

`--resume <run-dir>` opens the existing `run.sqlite` and output directory. It validates that the run ID matches and takes the lock. A paper whose `papers.validation_status` is `ok` is skipped. A paper that failed is retried from the review stage when the user resumes; its old failed files are replaced atomically. A paper with no record is reviewed. No second checkpoint file exists. The lockfile prevents two writers, and publication events are written once per paper per attempt, with the attempt recorded.

### D5. Budget and deadline are checked before work starts

Before each paper and before each model call, the service checks `max_requests`, `budget_usd`, and the deadline. If a limit is reached, it records `stopped_by_budget`/`stopped_by_deadline`, writes the completed results, prints the resume command, and exits 3. It does not start a call whose worst-case cost cannot fit the remaining budget when the provider is priced; when the cost is unknown, it reports the uncertainty rather than assuming zero.

### D6. Failure and partial states are first-class

A paper failure remains a `failed` record; a too-long paper is `too_long`; unreviewed papers are listed in the index. The run status is `partial` when any paper is not `ok`. The exit code is unchanged. The resume path is printed to stderr so `--json` stdout stays clean.

### D7. The limiter is local and persistent

`llm/limiter.py` owns a token bucket per provider and model for RPM/TPM and a persisted daily counter for RPD under the data root. It reads `Retry-After` on a 429 response, waits with jitter, and refuses a call that would exceed a hard limit. The limiter is separate from the run budget: the budget stops the run, the limiter keeps each provider inside its published limits. `plan` and `doctor` read the same counters and compare the estimate with the remaining quota.

## Risks / Trade-offs

| Risk | Mitigation |
| --- | --- |
| A cache hit serves a stale answer after a code change. | The key includes prompt/schema/policy versions; a change invalidates it. |
| A cache grows without bound. | Per-run cleanup/retention policy and a size cap; entries are small JSON. |
| Resume after a config change produces a mixed run. | The manifest records the config hash; resume warns when it differs. |
| A failed paper is retried forever. | Each resume is an explicit user action; no automatic loop. |
| The threshold is too aggressive. | Configurable threshold; the paper is marked too long, never silently truncated. |
| A budget stop publishes a partial index. | Marked partial, with the resume command and no fabricated rows. |

## Migration Plan

Additive. The cache directory is new; no database table is required for the cache. `RunManifest` already has `too_long_policy`; the service starts honoring it. Existing runs remain valid and are not resumed unless the user asks.

## Open Questions

None. The exact 90% threshold and the output reserve can be tuned during `add-starter-collection-calibration`.
