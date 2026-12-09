# Proposal

## Why

A real paper-01 run (`01_Meigs_2008_Type_2_Diabetes-20261209-193742-74ce`)
published a dossier with only three of eight claims `Verified`. The reviewer had
already cited paper-table evidence for six descriptive claims, but the
deterministic check stage produced five `no_template` results for C2–C6.
`inspect/apply.py` downgraded every dependent claim to `Cannot be assessed /
no_evidence` even though the existing evidence was valid under the policy
matrix. The user reasonably read the result as "the AI only accessed three of
eight pieces of evidence".

The omitted `basis_code: none` made the record harder to audit: the matrix
accepts a conservative basis for a descriptive claim supported by the paper's
own table, but the reviewer did not record one. The previous run used
`internal_consistency` for the same support.

The design of `add-deterministic-data-checks` says a check that does not run
downgrades a claim **that depends on it**. A supplementary check that finds no
template must not erase independent paper evidence the reviewer already cited.

## What Changes

- `inspect/apply.py`: before downgrading a claim for a `not_run`, `no_template`,
  `failed`, or `execution_disabled` check, keep the current verdict when it is
  `Verified` and at least one non-vision, matching evidence reference satisfies
  the policy matrix. Record the check as not applied
  (`metadata.checks.not_applied_due_to_existing_evidence`) and avoid a
  `no_evidence` gap. Claims without valid support keep the historical downgrade.
- `review/synthesize.py`: infer a conservative, matrix-valid basis for a
  `Verified` descriptive claim whose basis was omitted and whose support is a
  paper table or a transcription: `internal_consistency`. Record the fallback
  in `metadata.basis_fallback`. Other claim types keep the current downgrade
  path because the matrix allows several bases and picking one would be a
  guess.
- Tests: reproduce the paper-01 shape (six descriptive claims with paper-table
  evidence and five `no_template` checks, plus one predictive claim), cover
  `Verified` with and without valid evidence next to a failed check, and keep
  `ok` match/mismatch behavior unchanged.
- No prompt, schema, mock-response, policy-matrix, dossier-schema, or
  prompt-version change.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

None. The change restores the behavior the `claim-review` and data/code check
requirements already describe: checks are supplementary evidence, not a
replacement for the paper. The change declares `skip_specs: true`.

## Impact

- `src/aivony/inspect/apply.py`
- `src/aivony/review/synthesize.py`
- `tests/test_checks.py`, `tests/test_synthesize.py`
- `examples/expected_out/mini_paper/dossier.*` stay byte-identical because the
  mock already records a valid basis.
- A contradictory check still wins: a strong-tier `ok` mismatch continues to
  produce `Contradicted`, and a weak-tier mismatch remains a documented finding.

## Sequencing

- Priority: P0; it changes the dossier a judge sees on the hidden set.
- Depends on: `add-deterministic-data-checks` and `harden-missing-recommendation`.
- Blocks: none.
