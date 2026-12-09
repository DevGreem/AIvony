# Tasks

## 1. Threshold and too-long records

- [ ] 1.1 Add the request/token estimate and threshold check before the review call; verify a small paper, a paper over the threshold, and a provider with a different context.
- [ ] 1.2 Add `--on-too-long ask|stop|summarize` with the TTY default and manifest recording; verify the non-interactive default and each explicit value.
- [ ] 1.3 Implement `review/too_long.py` and the deterministic extract; verify `sections_not_assessed`, the confidence cap, and a lint-clean too-long record.
- [ ] 1.4 Verify other papers continue and the run exits 3 when one paper is too long.

## 2. Response cache

- [ ] 2.1 Implement `llm/cache.py` with the content-addressed key, atomic write, read, and corrupt-entry handling; verify hit, miss, and corrupt cases.
- [ ] 2.2 Wire the cache into the gateway and record hits with zero provider cost; verify a repeated prompt makes no provider request.
- [ ] 2.3 Add cache cleanup/retention and a size cap; verify old entries do not break a new run.

## 3. Resume and partial runs

- [ ] 3.1 Add `--resume <run-dir>` and the run-ID/database validation; verify a matching run, a wrong directory, and a concurrent writer.
- [ ] 3.2 Skip lint-clean published papers, continue missing/failed papers, and publish each paper once; verify a quota stop followed by a resume.
- [ ] 3.3 Add budget/deadline checks before work; verify the stop reason, partial results, resume command, and exit 3.
- [ ] 3.4 Verify the store is the only checkpoint and that a simulated crash between papers resumes correctly.
- [ ] 3.5 Implement `llm/limiter.py` with RPM/TPM buckets, persisted RPD counters, `Retry-After`, and a hard retry cap; verify an RPM wait, an RPD stop, and a retry.
- [ ] 3.6 Make `plan`/`doctor` compare the estimate with the remaining quota; verify a fitting and a non-fitting estimate.

## 4. Output and documentation

- [ ] 4.1 Report the too-long policy, cache hits, stop reason, and resume path in text/JSON without polluting stdout; verify `--json` remains one document.
- [ ] 4.2 Update `README.md` with the new flags, cache location, too-long behavior, and resume workflow; verify the documented commands.
- [ ] 4.3 Add offline tests for a cache hit, a too-long stop, a summarize path, and a resume; verify no network is needed.
- [ ] 4.4 Run `uv run pytest -q`, `uv run ruff check .`, `uv run pyright`, and `uv run openspec validate add-run-resilience --strict`; verify all pass.

## Workflow follow-up

- Archive the change and sync the `run-resilience`, `cli`, `model-gateway`, and `claim-review` main specs.
