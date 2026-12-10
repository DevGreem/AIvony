# Tasks

## 1. Consent and configuration

- [x] 1.1 Add `--allow-exec`/`--no-exec` and the consent plumbing through `ReviewService`, `RunManifest`, and the CLI text/JSON output; verify default refusal, explicit consent, explicit refusal, and headless use.
  - Evidence: `src/aivony/cli/main.py` (mutually exclusive flags, text/JSON fields),
    `src/aivony/service/review_service.py` (`execution_consent` on `RunManifest`,
    `RunResult`, argv events, refused→`execution_disabled`), and
    `tests/test_cli.py::test_review_reports_default_execution_consent`,
    `::test_review_allow_exec_without_inspector_falls_back`,
    `::test_review_no_exec_records_refusal`, `::test_review_rejects_both_execution_flags`,
    `tests/test_service.py::test_service_records_disabled_execution_consent`,
    `::test_service_allow_exec_without_inspector_falls_back`, `::test_service_no_exec_records_refusal`.
- [x] 1.2 Add the `inspector` role to the example configuration and preflight capability check; verify a tool-capable and a tool-incapable provider.
  - Evidence: `config.example.toml` (commented `[roles.inspector]`, `supports_tools`
    note), `src/aivony/service/preflight.py::inspector_available` and
    `doctor`'s `execution` check, `tests/test_preflight.py::test_inspector_requires_consent_and_tool_support`,
    `::test_inspector_missing_role_falls_back`, `::test_doctor_reports_the_execution_tier`,
    `tests/test_config.py::test_config_parses_the_optional_inspector_role`,
    `tests/test_service.py::test_service_inspector_without_tools_falls_back`.

## 2. Sandbox

- [x] 2.1 Implement `inspect/sandbox.py` with temp directory, timeout, size cap, environment allowlist, and network-off defaults; verify timeout, size cap, env redaction, and non-zero exit.
  - Evidence: `src/aivony/inspect/sandbox.py` (`Sandbox.run_code`,
    `sandbox_environment`, `_execute` reader/workspace monitor), `tests/test_sandbox.py`
    (`test_environment_allowlist_has_no_keys_or_home`, `test_timeout_kills_the_script`,
    `test_size_cap_stops_large_stdout`, `test_size_cap_stops_large_artifacts`,
    `test_non_zero_exit_is_classified`).
- [x] 2.2 Add Docker detection and `--network=none` execution with the process fallback; verify the isolation tier and disclosure in the result.
  - Evidence: `detect_isolation_tier`, `Sandbox._run_docker` (`--network=none`,
    `--cpus=1`, `--memory=512m`, `--pids-limit=128`), `tests/test_sandbox.py::test_docker_detection_is_optional`,
    `tests/test_sandbox.py::test_process_tier_runs_a_trivial_script`,
    `tests/test_render.py::test_data_code_section_renders_code_execution_command_and_tier`
    (process-tier disclosure), `tests/test_inspector.py` (process tier used offline).
- [x] 2.3 Add the redacted output capture and failure taxonomy; verify no key-like value reaches the log or dossier.
  - Evidence: `FAILURE_CLASSES`, `redact_secrets`, `summarize_output`,
    `tests/test_sandbox.py::test_key_like_output_is_redacted`,
    `::test_redact_secrets_covers_bearer_and_aws_keys`,
    `tests/test_sandbox.py::test_environment_allowlist_has_no_keys_or_home`.

## 3. Inspector loop

- [x] 3.1 Implement the closed tool schemas and `read_data_slice`, `fetch_resource` (gated), and `run_code` (gated); verify an unknown tool, a path outside the manifest, and a quarantined target.
  - Evidence: `src/aivony/inspect/tools.py` (`closed_tool_specs`, `execute_tool`),
    `tests/test_inspector.py` (`test_closed_tool_specs_gate_run_code`,
    `test_read_data_slice_refuses_a_path_outside_the_manifest`,
    `test_read_data_slice_refuses_quarantine`, `test_fetch_resource_is_a_stub_without_a_resolver`,
    `test_run_code_requires_consent`, `test_run_code_refuses_quarantine`,
    `test_unknown_tool_is_a_normal_error`, `test_inspector_unknown_tool_continues_to_a_check`).
- [x] 3.2 Implement the bounded inspector loop with the `inspector` role and the 12-call/120-second/100 MB/two-check caps; verify the caps and idempotence.
  - Evidence: `src/aivony/inspect/inspector.py` (`run_inspector`, `MAX_LOOP_SECONDS`,
    `MAX_ARTIFACT_BYTES`, `caps.inspector_tool_calls`, `caps.data_checks_per_paper`),
    `src/aivony/service/review_service.py::_inspect` (dedupe by deterministic
    execution ID before insert/event), `tests/test_inspector.py::test_inspector_tool_cap_stops_the_loop`,
    `::test_inspector_check_cap_is_enforced`, `::test_execution_record_round_trip_is_idempotent`.
- [x] 3.3 Add the `executions` table and repository methods; verify the migration and an execution record round-trip.
  - Evidence: `src/aivony/store/migrations.py` (`SCHEMA_VERSION = 5`, `executions`
    table and index), `src/aivony/store/repository.py` (`insert_execution`,
    `get_execution`, `get_executions`, `set_execution_consent`),
    `tests/test_store.py::test_migration_creates_schema_and_is_idempotent`,
    `tests/test_inspector.py::test_execution_record_round_trip_is_idempotent`.

## 4. Checks and dossier

- [x] 4.1 Convert execution results to `CheckResult` records with a `file_line` locator, tier, source kind, and basis; verify `apply_checks` accepts a valid result and rejects a missing/quarantined locator.
  - Evidence: `inspector._check_from_entry` (resolves a visible `file_line` span,
    `AUTHOR_DATA`, `FILE`, `INTERNAL_CONSISTENCY`; failed/unresolved checks carry
    no evidence), `tests/test_inspector.py::test_inspector_successful_check_resolves_and_verifies`,
    `::test_inspector_rejects_a_fabricated_execution_id`,
    `::test_inspector_rejects_uncited_output_and_downgrades`,
    `tests/test_linter.py::test_code_check_requires_a_file_line_locator`,
    `::test_valid_code_execution_check_passes_every_rule`.
- [x] 4.2 Render the execution status and isolation tier in the data and code section; verify disabled, failed, and successful cases.
  - Evidence: `src/aivony/render/markdown.py::_data_code_section` (status, tier,
    process disclosure, conditional `Command` column, locator),
    `tests/test_render.py::test_data_code_section_renders_code_execution_command_and_tier`,
    `tests/test_cli.py::test_review_no_exec_records_refusal` (disabled),
    `tests/test_inspector.py::test_inspector_failed_execution_never_contradicts` (failed).
- [x] 4.3 Add linter rules for execution records and claims; verify a failed execution cannot become `Contradicted` and an uncited output is not evidence.
  - Evidence: `src/aivony/validate/rules.py::_check_execution_result` and
    `check_execution_consistency`, registered in `ALL_RULES`;
    `tests/test_linter.py::test_code_check_rejects_a_missing_execution_id`,
    `::test_code_check_rejects_an_unknown_failure_class`,
    `::test_execution_disabled_cannot_carry_a_code_check`,
    `tests/test_inspector.py::test_inspector_failed_execution_never_contradicts`
    (a failed execution leaves the claim `Cannot be assessed`, never `Contradicted`).
- [x] 4.4 Verify the deterministic fallback when the inspector provider lacks tool support.
  - Evidence: `src/aivony/service/preflight.py::inspector_available`,
    `src/aivony/service/review_service.py::_inspect` (fallback before any call,
    `execution_fallback` event and dossier outcome),
    `tests/test_service.py::test_service_inspector_without_tools_falls_back`,
    `tests/test_cli.py::test_review_allow_exec_without_inspector_falls_back`.

## 5. Documentation and security review

- [x] 5.1 Document consent, sandbox tiers, caps, and the process-tier disclaimer in `README.md`; verify the documented commands and flags.
  - Evidence: `README.md` section "Code execution (opt-in)" (flags, tiers, caps,
    tool set, failure taxonomy, mock fallback); commands exercised in
    `tests/test_cli.py` and in the verification run below.
- [x] 5.2 Add a security test that asserts no `AIVONY_*_KEY` appears in subprocess output, execution records, dossiers, or logs.
  - Evidence: `tests/test_sandbox.py::test_environment_allowlist_has_no_keys_or_home`
    (sets `AIVONY_OPENROUTER_KEY` and `HOME`, asserts only `PATH`/`LANG`/`TMPDIR`),
    `::test_key_like_output_is_redacted` (no secret in the summary or record),
    `::test_redact_secrets_covers_bearer_and_aws_keys`; execution records carry
    only the redacted summary plus hashes.
- [x] 5.3 Run `uv run pytest -q`, `uv run ruff check .`, `uv run pyright`, and `uv run openspec validate add-sandboxed-code-execution --strict`; verify all pass.
  - Evidence: `740 passed, 11 skipped`; ruff and pyright clean;
    `Change 'add-sandboxed-code-execution' is valid`.

## Workflow follow-up

- Archive the change and sync the `code-execution`, `cli`, `model-gateway`, and
  `dossier-output` main specs.
