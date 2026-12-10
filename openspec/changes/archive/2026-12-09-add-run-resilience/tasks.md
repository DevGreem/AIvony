# Tasks

## 1. Threshold and too-long records

- [x] 1.1 Add the request/token estimate and threshold check before the review call; verify a small paper, a paper over the threshold, and a provider with a different context. — `review/too_long.py:estimate_review`, `service/review_service.py:_too_long_estimate`; `tests/test_resilience.py::test_too_long_stop_publishes_a_valid_system_record`.
- [x] 1.2 Add `--on-too-long ask|stop|summarize` with the TTY default and manifest recording; verify the non-interactive default and each explicit value. — `cli/main.py:review_command`, `service/review_service.py:_resolve_policy`; `tests/test_cli.py::test_review_on_too_long_stop_records_the_policy`, `tests/test_resilience.py::test_too_long_stop_publishes_a_valid_system_record`.
- [x] 1.3 Implement `review/too_long.py` and the deterministic extract; verify `sections_not_assessed`, the confidence cap, and a lint-clean too-long record. — `review/too_long.py:build_extract`, `build_stop_dossier`, `build_summarize_dossier`; `tests/test_resilience.py::test_too_long_summarize_caps_confidence_and_omits_missing_sections`, `tests/test_linter.py::test_lint_accepts_a_too_long_stop_record`.
- [x] 1.4 Verify other papers continue and the run exits 3 when one paper is too long. — `tests/test_resilience.py::test_too_long_continues_with_other_papers`.

## 2. Response cache

- [x] 2.1 Implement `llm/cache.py` with the content-addressed key, atomic write, read, and corrupt-entry handling; verify hit, miss, and corrupt cases. — `llm/cache.py`; `tests/test_cache.py::test_cache_miss_then_hit_makes_one_provider_request`, `test_corrupt_cache_entry_is_a_miss_and_is_replaced`.
- [x] 2.2 Wire the cache into the gateway and record hits with zero provider cost; verify a repeated prompt makes no provider request. — `llm/gateway.py:complete`; `tests/test_cache.py::test_cache_miss_then_hit_makes_one_provider_request`.
- [x] 2.3 Add cache cleanup/retention and a size cap; verify old entries do not break a new run. — `llm/cache.py:prune`; `tests/test_cache.py::test_prune_drops_expired_entries_and_enforces_the_cap`.
- [x] 2.4 Add an explicit cache bypass (`review --no-cache` and the New run switch) and show the cache hits in the CLI and run page; verify a bypass makes no read or write and `--resume` still re-evaluates only pending papers. — `llm/__init__.py:make_client`, `llm/gateway.py:OpenAICompatibleClient`, `service/review_service.py:ReviewService`, `cli/main.py:review_command`, `ui/state.py:RunOptions`, `ui/screens.py`; `tests/test_cache.py::test_no_cache_client_calls_the_provider_every_time`, `tests/test_service.py::test_service_forwards_the_cache_bypass_to_make_client`, `tests/test_cli.py::test_review_forwards_the_cache_bypass_to_the_service`, `tests/test_ui_pages.py::test_new_run_cache_switch_defaults_on_and_forwards_the_bypass`.

## 3. Resume and partial runs

- [x] 3.1 Add `--resume <run-dir>` and the run-ID/database validation; verify a matching run, a wrong directory, and a concurrent writer. — `cli/main.py`, `store/files.py:prepare_resume`, `service/review_service.py:start`; `tests/test_resilience.py::test_resume_rejects_a_missing_run_directory`, `test_resume_rejects_a_concurrent_writer`, `test_resume_skips_published_and_retries_failed`.
- [x] 3.2 Skip lint-clean published papers, continue missing/failed papers, and publish each paper once; verify a quota stop followed by a resume. — `service/review_service.py:start`, `store/files.py:publish_dossier(replace_existing=...)`; `tests/test_resilience.py::test_resume_skips_published_and_retries_failed`, `tests/test_cli.py::test_review_resume_continues_without_a_new_run`.
- [x] 3.3 Add budget/deadline checks before work; verify the stop reason, partial results, resume command, and exit 3. — `service/review_service.py:_RunBudget`; `tests/test_resilience.py::test_budget_request_cap_stops_with_a_resume_command`, `test_deadline_stops_before_the_first_paper`, `test_quota_stop_records_a_resume_command`.
- [x] 3.4 Verify the store is the only checkpoint and that a simulated crash between papers resumes correctly. — `tests/test_resilience.py::test_resume_skips_published_and_retries_failed` asserts one `run_started`, one `run_resumed`, and one publication event per paper.
- [x] 3.5 Implement `llm/limiter.py` with RPM/TPM buckets, persisted RPD counters, `Retry-After`, and a hard retry cap; verify an RPM wait, an RPD stop, and a retry. — `llm/limiter.py`, `llm/gateway.py:_create_with_retries`; `tests/test_resilience.py::test_limiter_waits_for_rpm_and_refuses_exhausted_rpd`, `test_limiter_honors_retry_after`, `test_gateway_honors_retry_after_and_retries`.
- [x] 3.6 Make `plan`/`doctor` compare the estimate with the remaining quota; verify a fitting and a non-fitting estimate. — `service/preflight.py:_quota_warnings`, `_quota_check`; `tests/test_resilience.py::test_plan_and_doctor_report_remaining_quota`.

## 4. Output and documentation

- [x] 4.1 Report the too-long policy, cache hits, stop reason, and resume path in text/JSON without polluting stdout; verify `--json` remains one document. — `cli/main.py:_run_payload`, `review_command`; `tests/test_cli.py::test_review_budget_stop_prints_resume_to_stderr`, `test_review_on_too_long_stop_records_the_policy`.
- [x] 4.2 Update `README.md` with the new flags, cache location, too-long behavior, and resume workflow; verify the documented commands. — `README.md` sections "Resilience: context, cache, resume, and budgets" and "Output tree"; the mock commands in the definition of done run successfully.
- [x] 4.3 Add offline tests for a cache hit, a too-long stop, a summarize path, and a resume; verify no network is needed. — `tests/test_cache.py`, `tests/test_resilience.py`.
- [x] 4.4 Run `uv run pytest -q`, `uv run ruff check .`, `uv run pyright`, and `uv run openspec validate add-run-resilience --strict`; verify all pass. — 634 passed, 11 skipped; ruff clean; pyright 0 errors; change valid.

## Workflow follow-up

- Archive the change and sync the `run-resilience`, `cli`, `model-gateway`, and `claim-review` main specs.
