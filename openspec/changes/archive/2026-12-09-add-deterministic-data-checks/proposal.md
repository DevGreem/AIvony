# Proposal

## Why

The competition requires checking the paper's data and code when they are supplied. The current dossier always records `execution_disabled` or `not_run`, even when the folder contains a CSV or workbook whose numbers directly support or contradict a claim. That makes the data and code check decorative and leaves a large grading gap.

Deterministic checks are the cheapest safe fix: they need no code execution, no network, and no consent, and they can cite the exact cell or file line behind a result.

## What Changes

- Read visible `.py` and `.R` files into `file_line` spans; never execute them in this change.
- Add a small library of vetted check templates over parsed data: row count, column sum, rate `n/N`, group comparison, and reported-versus-recomputed delta. Each template records its input file, sheet, columns, output, and the reported value it compares.
- Run the checks after the review and before synthesis for main claims that carry a quantitative value and a data or code plan. Cap the work at two checks per paper and bounded row slices.
- Attach each `CheckResult` to the claim and the data/code section. A check may change a verdict only when it carries a stored span, a tier, a `source_kind`, and a `basis_code`; `apply_checks` records the prior verdict and marks confidence stale when a main verdict changes.
- Record `ok`, `not_run`, `failed`, or `no_template` honestly. A failed or unavailable check that a claim depends on becomes `Cannot be assessed` with the check status as the reason and caps confidence at `medium`.
- Persist check results and render them in the data and code section; validate them in the linter.
- Add `--no-checks` to disable the stage and record `not_run` with the reason; checks are on by default.
- Do not run code in this change; `execution_disabled` remains accurate for code-dependent claims.

## Capabilities

### New Capabilities

- `data-code-checks`: deterministic data and code inspection, check results, verdict application, and the honest not-run contract.

### Modified Capabilities

- `claim-review`: the review plan identifies data/code claims and the checks that can be attempted.
- `dossier-output`: the data and code section is validated from structured `CheckResult` records, not prose.
- `document-parsing`: code files produce `file_line` spans for citation.

## Impact

- `src/aivony/parse/code.py`, `src/aivony/parse/document.py`, `src/aivony/inspect/checks.py`, `src/aivony/inspect/apply.py`, `src/aivony/inspect/__init__.py`.
- `src/aivony/review/reviewer.py`, `src/aivony/review/schema.py`, `src/aivony/types/claims.py` (existing types), `src/aivony/store/migrations.py`, `src/aivony/store/repository.py`.
- `src/aivony/validate/rules.py`, `src/aivony/render/markdown.py`, `src/aivony/service/review_service.py`, `src/aivony/cli/main.py`, `tests/`, `README.md`.
- No code execution, no new dependency, no network access.

## Sequencing

- Priority: P0; the competition requires data and code checks.
- Depends on: none. `add-starter-collection-calibration` validates the templates on real data.
- Blocks: `add-sandboxed-code-execution` reuses the check/apply contract.
