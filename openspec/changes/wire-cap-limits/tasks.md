# Tasks

## 1. claims_per_paper

- [x] 1.1 Accept `caps: Caps | None` in `extract_claims` and bound accepted
  claims at `min(caps.claims_per_paper, MAX_CLAIMS)`; derive the main-claim
  limit as `min(MAX_MAIN_CLAIMS, limit)`. Evidence:
  `tests/test_extract.py::test_extract_honors_the_claims_per_paper_cap`
  (cap 6 accepts exactly six) and
  `tests/test_extract.py::test_extract_honors_a_five_claim_cap`.
- [x] 1.2 Remove the five-claim floor: `MIN_CLAIMS` and `MIN_MAIN_CLAIMS` are 1,
  so one, four, and five verified claims are all valid. Evidence:
  `tests/test_extract.py::test_extract_accepts_a_single_claim`,
  `tests/test_extract.py::test_extract_accepts_four_claims`,
  `tests/test_extract.py::test_extract_accepts_a_subset_of_main_claims`, and
  `tests/test_extract.py::test_extract_honors_a_four_claim_cap`.
- [x] 1.3 Promote the first accepted claim to main and central when the model
  marks none; zero verified claims fail with `no_main_claims`. Evidence:
  `tests/test_extract.py::test_extract_promotes_the_first_claim_when_no_main_is_marked`
  and `tests/test_extract.py::test_extract_without_any_claim_fails`.
- [x] 1.4 Keep the default at 12 and the fixture unchanged. Evidence:
  `tests/test_extract.py::test_extract_caps_claims_at_twelve` still passes;
  the mock dossier diff is empty.
- [x] 1.5 Allow `claims_per_paper >= 1` in `validate_app_config`; a cap of 4 is
  valid again and `tests/test_config_io.py` keeps its `claims_per_paper = 4`
  fixture. Evidence:
  `tests/test_config.py::test_validate_app_config_accepts_a_low_claims_cap`.
- [x] 1.6 Pass `self._config.caps` from `ReviewService`. Evidence:
  `tests/test_service.py::test_service_passes_the_configured_caps_to_parse_and_extract`.

## 2. preview_rows / preview_chars

- [x] 2.1 Replace the `PREVIEW_ROWS`/`PREVIEW_CHARS` globals with
  `PreviewLimits.from_caps` and thread the limits through `read_csv`,
  `read_xlsx`, `read_xls`, `read_rda`, and `read_any`. Evidence:
  `tests/test_parse.py::test_read_csv_honors_the_preview_row_limit` (2 rows)
  and `tests/test_parse.py::test_read_csv_honors_the_preview_char_limit`
  (5-character budget keeps one row).
- [x] 2.2 Add `caps` to `parse_folder`, use it in `_read_data_file`, and pass
  the configured caps from `ReviewService` and `preflight._plan_paper`.
  Evidence: `tests/test_parse.py::test_parse_folder_applies_the_preview_caps`;
  `tests/test_preflight.py::test_plan_passes_the_configured_caps_to_the_parser`.
- [x] 2.3 Keep the default 5 rows / 2000 characters. Evidence:
  `tests/test_parse.py::test_read_csv_keeps_the_default_preview_limits`,
  `tests/test_parse.py::test_parse_folder_default_preview_matches_five_rows`,
  and the unchanged fixture test that expects 5 preview rows.

## 3. reviewer_tool_calls

- [x] 3.1 Add `role` and `max_calls` to `run_inspector`; derive the cap from
  `caps.reviewer_tool_calls` or `caps.inspector_tool_calls` when not passed,
  and report the same value in the context message. Evidence:
  `tests/test_inspector.py::test_inspector_uses_the_reviewer_fallback_with_its_own_cap`
  (one call, `tool_cap`) and
  `tests/test_inspector.py::test_inspector_default_role_keeps_the_inspector_cap`.
- [x] 3.2 Select the role in `preflight.tool_loop_role`: inspector first,
  reviewer fallback only with consent, a tool-capable provider, and a positive
  `reviewer_tool_calls`. Evidence:
  `tests/test_preflight.py::test_tool_loop_falls_back_to_a_tool_capable_reviewer`
  and `tests/test_preflight.py::test_tool_loop_needs_consent_and_a_positive_reviewer_cap`.
- [x] 3.3 Wire the selected role and cap through `ReviewService._inspect`.
  Evidence: `tests/test_service.py::test_service_uses_the_reviewer_as_the_tool_model`
  (captures `role=Role.REVIEWER`, `max_calls=3`).
- [x] 3.4 Report the chosen role in `doctor` without failing when the inspector
  is absent. Evidence:
  `tests/test_preflight.py::test_doctor_reports_the_reviewer_tool_fallback`;
  the existing deterministic-fallback doctor test still passes.

## 4. Compatibility

- [x] 4.1 Default caps, prompts, schemas, policy, dossier schema, and exit codes
  unchanged. Evidence: `uv run pytest -q` (all tests pass, including the
  fixture/mock end-to-end tests).
- [x] 4.2 The committed mock dossier is byte-identical. Evidence:
  `uv run aivony review examples/mini_paper --mock --out <tmp>` followed by
  `diff -q` on `dossier.json` and `dossier.md` (both silent).
- [x] 4.3 The real-run regression (`data-20261209-203611-0d38`, paper 4,
  `too_few_claims`) is covered: a paper with one or four claims is reviewed,
  not failed. Evidence:
  `tests/test_extract.py::test_extract_accepts_a_single_claim` and
  `tests/test_extract.py::test_extract_accepts_four_claims`.

## 5. Verification

- [x] 5.1 `uv run pytest -q`, `uv run ruff check .`, `uv run pyright`,
  `uv run openspec validate wire-cap-limits --strict`, and
  `uv run openspec validate --all --strict` pass.
- [x] 5.2 No `ui/`, `llm/`, `store/`, `resolve/`, prompt, schema, policy, or
  docs file changed; `openspec/specs/` and `.ai/` untouched.
