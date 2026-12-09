# Proposal

## Why

`Caps` is the advertised hard bound of a run, but three caps never reached the
code they claim to limit:

- `claims_per_paper` was ignored: `extract_claims` always accepted up to the
  constant `MAX_CLAIMS = 12`.
- `preview_rows` / `preview_chars` were ignored: the spreadsheet readers always
  used the module constants derived from the default `Caps()` (5 rows, 2000
  characters).
- `reviewer_tool_calls` was ignored: the tool loop always ran as the
  `inspector` role and only used `inspector_tool_calls`. A run without an
  inspector role fell back to the deterministic path even when the reviewer was
  already configured with `supports_tools`.

Operators could lower a cap in `config.toml` and see no effect, which is worse
than not offering the cap at all: the dossier still reports a bounded run that
was not actually bounded.

A real run (`data-20261209-203611-0d38`, paper 4) also failed because the
extractor demanded five verified claims and the model returned fewer. The hard
floor was stricter than the review needs: a paper can have one or a few claims
whose evidence is worth assessing, and the dossier can still be honest about
them. The floor is removed here: any positive number of verified claims is
accepted, and the first claim is promoted to main/central when the model marks
none.

## What Changes

- `extract_claims` accepts the run caps and bounds accepted claims at
  `min(caps.claims_per_paper, MAX_CLAIMS)`. It accepts any positive number of
  verified claims: when none is marked `main`, the first accepted claim is
  promoted to main and central instead of failing the paper. Zero verified
  claims fail with `no_main_claims`; claims are never invented. At most
  `MAX_MAIN_CLAIMS` claims stay main. The service passes `self._config.caps`.
- `validate_app_config` allows `claims_per_paper >= 1`: a value of 1 or 4 is a
  valid bound. The default of 12 is unchanged.
- `parse_folder(..., caps=...)` passes a `PreviewLimits` built from the caps to
  the CSV, XLSX, XLS, and R data readers. The service and `preflight.plan`
  pass the configured caps, so the plan's preview estimate matches the run.
  The default preview stays at 5 rows / 2000 characters.
- The tool loop accepts a `role` and an explicit `max_calls`. The dedicated
  `inspector` role remains the preferred tool model; when it is absent or its
  provider cannot call tools, a tool-capable `reviewer` is used with
  `caps.reviewer_tool_calls`. The fallback still requires explicit
  `--allow-exec` consent, and a non-positive `reviewer_tool_calls` disables it.
  `inspector_available` and `doctor` report which role drives the loop.
- The extractor prompt, response schema, policy matrix, dossier schema, and
  exit codes are untouched. A default run (`--mock` or a real run without
  `--allow-exec`) publishes the committed mock dossier byte for byte.

## Capabilities

### New Capabilities

None. This change wires existing `Caps` fields into the code paths they already
describe; it does not add an externally observable capability.

### Modified Capabilities

None. The limits are already part of the configuration contract; the change
makes the implementation honor them. The change declares `skip_specs: true`.

## Impact

- `src/aivony/review/extract.py`, `src/aivony/service/config.py`,
  `src/aivony/service/review_service.py`.
- `src/aivony/parse/document.py`, `src/aivony/parse/spreadsheets.py`,
  `src/aivony/service/preflight.py`.
- `src/aivony/inspect/inspector.py`.
- Tests in `tests/test_extract.py`, `tests/test_parse.py`, `tests/test_config.py`,
  `tests/test_preflight.py`, `tests/test_service.py`, and
  `tests/test_inspector.py`. The `tests/test_config_io.py` fixture keeps
  `claims_per_paper = 4`, which is valid again.
- No dossier-schema, policy-matrix, prompt, store-schema, or exit-code change.

## Sequencing

- Priority: P1; the caps are already documented and configurable, so an ignored
  cap is a correctness bug in the submission.
- Depends on: the existing extraction, parsing, configuration, inspector, and
  preflight slices.
- Blocks: none. The fallback is additive and opt-in through `--allow-exec`.
