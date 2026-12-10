# Design

## Context

`Caps` is a frozen Pydantic model with seven integer fields. It is loaded from
`[caps]` in `config.toml`, validated, hashed into the run manifest, and passed
to the deterministic checks and the vision stage. Three fields were dead
configuration:

- `claims_per_paper` only existed in `Caps`; the extractor used the constants
  `MIN_CLAIMS`, `MAX_CLAIMS`, `MIN_MAIN_CLAIMS`, and `MAX_MAIN_CLAIMS`.
- `preview_rows` and `preview_chars` were read once into module constants
  (`PREVIEW_ROWS`, `PREVIEW_CHARS`) from a default `Caps()` instance.
- `reviewer_tool_calls` had no consumer; `run_inspector` hard-coded
  `Role.INSPECTOR` and `caps.inspector_tool_calls`.

The default run must keep publishing the committed mock dossier byte for byte,
so every wiring point is additive and defaults to the previous behavior.

A real collection run (`data-20261209-203611-0d38`, paper 4) failed with
`too_few_claims`: the extractor demanded five verified claims and the model
returned fewer. The hard floor is not a policy requirement; it was an
implementation choice that turned a valid short paper into a failed paper. The
revision in D1 removes it.

## Goals / Non-Goals

**Goals:**

- Make `claims_per_paper` bound the extractor without inventing or discarding
  verified claims, and accept any positive number of them.
- Make `preview_rows` and `preview_chars` bound every data preview used by the
  parser, the service, and `preflight.plan`.
- Let a consented run use a tool-capable reviewer as the tool model when no
  inspector role is available, bounded by `reviewer_tool_calls`.
- Keep the default caps, prompts, schemas, policy, dossier, and exit codes
  unchanged.

**Non-Goals:**

- New caps, new tools, or a new tool loop.
- Changing the extraction or reviewer prompts or their response schemas.
- Re-bounding the reviewer prompt's own preview truncation
  (`review/prompt.py` keeps its 5-row/2000-character guard); the parser cap is
  the outer bound.
- Automatically enabling tool use without `--allow-exec`.

## Decisions

### D1. The extractor accepts any positive claim count and promotes a main

`extract_claims` computes `max_claims = min(max(caps.claims_per_paper, 0),
MAX_CLAIMS)` and `max_main_claims = min(MAX_MAIN_CLAIMS, max_claims)`. The
acceptance loop checks `>= max_claims` before appending, so a non-positive cap
accepts no claim and the paper fails honestly.

The five-claim floor is removed: `MIN_CLAIMS` and `MIN_MAIN_CLAIMS` are 1. After
exact-substring verification, any positive number of accepted claims is valid.
When the model marks no claim as `main`, the first accepted claim is promoted to
main; `_central_index` then makes it central (it is the only main, and the
abstract preference falls back to the first main). Zero accepted claims raise
`ClaimExtractionError("no_main_claims", ...)`: the paper fails, no claim is
invented, and the policy already uses `no_main_claims` for a paper without a
main claim. At most `MAX_MAIN_CLAIMS` verified claims stay main.

`validate_app_config` therefore only requires every cap to be positive:
`claims_per_paper >= 1` is valid, including 1 and 4, and a zero is a
configuration error. The default of 12 equals `MAX_CLAIMS`, so the fixture
output and the prompt schema are unchanged.

### D2. Preview limits travel as a small value object

`PreviewLimits(rows, chars)` with `from_caps(caps)` replaces the module
constants. Each reader takes `limits: PreviewLimits | None = None`, and
`None` resolves to the default built from `Caps()`. `parse_folder` builds one
instance from its optional `caps` argument and hands it to `read_any`. This
keeps the readers callable without caps (existing tests and external callers)
while making the service and `preflight.plan` pass the actual configuration.
Row counting, dtypes, and missingness still scan every row; only the preview
changes.

### D3. The inspector is preferred, the reviewer is the consented fallback

`preflight.tool_loop_role(config, allow_exec, mock)` is the single selector:

1. no consent → `execution_disabled`;
2. mock → `mock_mode_has_no_tool_calling`;
3. a ready `inspector` role → `(Role.INSPECTOR, "ready")`;
4. a tool-capable `reviewer` with `reviewer_tool_calls > 0` →
   `(Role.REVIEWER, "reviewer_fallback")`;
5. otherwise the inspector's own failure reason, or `no_inspector_role`.

`inspector_available` is a thin wrapper so existing callers keep the
`(ready, reason)` contract, and `doctor` reports the chosen role in its
execution check. `run_inspector` takes `role` and `max_calls`; the caller
passes the cap for the chosen role, and the context message reports the same
number. The tools, the system prompt, and the answer schema are untouched. The
fallback exists only under `--allow-exec`, and the previous deterministic
fallback remains when neither role is usable. A zero `reviewer_tool_calls`
disables the fallback (`reviewer_fallback_disabled`); validation still requires
every cap to be positive, so a zero is also a configuration error.

### D4. Defaults preserve the committed dossier

`parse_folder` and the readers default to `Caps()`, `extract_claims` defaults to
12, and `tool_loop_role` returns the inspector path when one is configured. A
mock run never enters the tool loop, so `run_log`, events, and the mock dossier
are byte-identical to the committed fixture.

## Risks / Trade-offs

| Risk | Mitigation |
| --- | --- |
| A paper with only one verified claim produces a thin dossier. | It is an honest dossier for the evidence the paper supports; the policy and lint apply unchanged, and no claim is invented. |
| A model marks no main claim and the first claim is not the paper's main result. | Promotion is deterministic and documented; the alternative was failing the paper, and the central-claim preference still selects the first abstract claim when one is main. |
| A caller forgets to pass caps and gets the old default preview. | The default is the documented `Caps()` value, so behavior is explicit and backward compatible; the service and `plan` pass the configuration. |
| The reviewer fallback sends tool requests to a reviewer provider. | It only runs with `--allow-exec`, only when the provider declares `supports_tools`, and is bounded by `reviewer_tool_calls`. |
| A zero reviewer cap could look like "unlimited". | The selector treats a non-positive cap as disabled, and validation rejects zero caps. |
| The reviewer prompt now cites a smaller preview. | That is the configured cap taking effect; the prompt's own truncation guard still applies, so no prompt grows. |

## Migration Plan

Additive. Existing configuration files keep working: absent `[caps]` fields use
the defaults, and a configured `claims_per_paper` below five is now valid. A
paper that previously failed with `too_few_claims` is now reviewed with the
claims that survived verification; a paper with zero verified claims still
fails with `no_main_claims`. Runs stay byte-identical until an operator changes
a cap or configures a tool-capable reviewer.

## Open Questions

None.
