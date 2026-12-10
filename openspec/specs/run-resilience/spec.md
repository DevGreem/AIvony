# run-resilience Specification

## Purpose
Keeps a long or interrupted collection run honest and recoverable: a paper that does not fit is marked `too_long`, completed calls are cached, and a resumed run continues without re-spending or publishing twice.

## Requirements

### Requirement: A too-long paper has an explicit policy

Before the review call, the system SHALL estimate the request against the provider's context and the configured token threshold. When the paper exceeds it, the system MUST apply `--on-too-long ask|stop|summarize`, defaulting to `ask` on a TTY and `stop` otherwise, and record the effective policy in the run manifest.

#### Scenario: Non-interactive stop

- **WHEN** no TTY is present and no flag is given
- **THEN** the paper is `too_long` and the run continues with other papers

#### Scenario: Explicit summarize

- **WHEN** `--on-too-long summarize` is given
- **THEN** the deterministic summary path is used and the missing sections are recorded

#### Scenario: Policy is recorded

- **WHEN** the run manifest is read
- **THEN** it contains the effective too-long policy

### Requirement: A too-long record is a valid dossier

A `stop` paper SHALL carry `status=too_long`, a non-empty `sections_not_assessed`, and no fabricated verdicts for the sections it did not review. A `summarize` paper SHALL use the deterministic abstract/headings/tables extract, MUST NOT send the missing sections to the reviewer, and MUST cap recommendation confidence at `medium`. Both MUST pass the linter as system records and MUST make the run exit 3.

#### Scenario: Stop record

- **WHEN** a paper is stopped for length
- **THEN** its dossier is valid, names the sections not assessed, and no verdict is invented

#### Scenario: Summarize record

- **WHEN** a paper is summarized for length
- **THEN** its confidence is at most `medium` and the summary uses only the deterministic extract

#### Scenario: Other papers continue

- **WHEN** one paper is too long
- **THEN** the other papers are still reviewed and the run exits 3

### Requirement: The response cache prevents duplicate spend

The gateway SHALL consult a local cache keyed by provider, model, prompt hash, schema version, and temperature before a provider call. A cache hit MUST make no network request, MUST return the recorded response, and MUST be recorded as a hit with zero provider cost. A cache miss MUST write the normalized response atomically after success.

#### Scenario: Cache hit

- **WHEN** the same request is repeated
- **THEN** the response is served from the cache and no provider call is made

#### Scenario: Cache miss

- **WHEN** a request is new
- **THEN** the provider is called once and the normalized response is cached

#### Scenario: Strict mode

- **WHEN** the mock is in strict mode and a prompt has no recorded response
- **THEN** the test fails with the prompt hash

### Requirement: The response cache can be bypassed explicitly

The system SHALL allow the response cache to be bypassed explicitly. `review --no-cache` SHALL build the real client with `use_cache=False`, and the UI New run form SHALL offer a `Use response cache` switch, on by default, that starts the run with the cache bypassed when it is off. A bypassed run MUST NOT create, read, or write the cache and MUST still enforce the rate limiter and budget. The CLI and the run page SHALL report the recorded cache hits.

#### Scenario: CLI bypass

- **WHEN** `review --no-cache` is given
- **THEN** the service builds a client that ignores the cache and every request reaches the provider

#### Scenario: UI bypass

- **WHEN** the `Use response cache` switch is turned off in New run
- **THEN** the run is started with the cache bypassed

#### Scenario: No cache read or write

- **WHEN** a run bypasses the cache
- **THEN** no cache entry is created, read, or written for its requests

#### Scenario: Cache is on by default

- **WHEN** neither the CLI flag nor the UI switch disables the cache
- **THEN** the cache is consulted and a repeated request is served as a hit with no provider call

#### Scenario: Resume with the bypass

- **WHEN** `--resume` and `--no-cache` are combined
- **THEN** published papers are skipped and the pending papers are re-evaluated without reading the cache

#### Scenario: Hits are visible

- **WHEN** a completed run is shown in the CLI or the run page
- **THEN** the recorded `cache hits` count is displayed and a hit is described as a replayed response with no model call

### Requirement: Resume continues without republishing

`review --resume <run-dir>` SHALL reuse the existing run database and output directory, replay cached calls, skip papers already published as lint-clean, and continue missing or failed papers. It MUST take the run lock, MUST NOT reuse a different run ID, and MUST publish each paper at most once per run. It MUST refuse a directory whose database does not belong to the same run.

#### Scenario: Quota stop and resume

- **WHEN** a run stops after two papers and the user resumes
- **THEN** the two published papers are not re-reviewed and the remaining papers continue

#### Scenario: Concurrent writer

- **WHEN** a second process opens the same run
- **THEN** the lock prevents it from writing

#### Scenario: Wrong run directory

- **WHEN** the resume directory has no matching run database
- **THEN** the command exits 2 and explains the fix

### Requirement: Budget and deadline stop new work

The service SHALL honor `--max-requests`, `--budget-usd`, and the configured deadline. When a limit is reached it MUST stop starting new work, write the completed results, record the stop reason, print the resume command, and exit 3. It MUST NOT start a call that cannot finish within the remaining budget.

#### Scenario: Request cap

- **WHEN** the request cap is reached
- **THEN** no new call starts and the partial results are published

#### Scenario: Deadline

- **WHEN** the deadline is reached
- **THEN** the run stops starting work and reports the resume path

#### Scenario: Budget unknown

- **WHEN** a cost is unavailable and a budget is configured
- **THEN** the run does not assume zero cost and reports the limitation

### Requirement: Provider rate limits are enforced before a call

The gateway SHALL enforce per-provider and per-model RPM, TPM, and RPD limits before a call. It MUST persist daily counters, honor `Retry-After`, apply a hard retry cap, and refuse a call that would exceed the remaining quota instead of letting the provider reject it. `plan` and `doctor` SHALL compare their estimate with the remaining quota and warn or fail before spend when the estimate does not fit.

#### Scenario: RPM reached

- **WHEN** the provider's RPM limit is reached
- **THEN** the gateway waits or refuses the call without exceeding the limit

#### Scenario: RPD reached

- **WHEN** the daily request limit is exhausted
- **THEN** no new call starts and the run reports the quota stop with a resume path

#### Scenario: Retry-After

- **WHEN** the provider returns `Retry-After`
- **THEN** the gateway waits the stated interval before the next attempt

#### Scenario: Plan does not fit

- **WHEN** the plan estimate exceeds the remaining quota
- **THEN** `plan`/`doctor` warn or stop before the first call

### Requirement: Resume state lives in the run store

The run database SHALL be the source of truth for what completed: papers, calls, cache hits, and events. There MUST NOT be a second checkpoint file that can disagree with the store. A resumed run MUST be able to reconstruct which papers are published and which calls are cached.

#### Scenario: Reconstruct after crash

- **WHEN** the process exits between papers
- **THEN** the next run reads the store and continues from the last published paper

#### Scenario: Store and output agree

- **WHEN** a paper is recorded as published
- **THEN** its dossier files exist under the run directory

#### Scenario: No duplicate event

- **WHEN** a paper is resumed after publication
- **THEN** no second publication event is recorded
