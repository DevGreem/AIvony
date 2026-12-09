# Proposal

## Why

The `paper-ingestion` spec says an ambiguous page is held “until an explicit release decision is recorded”, but there is no way to record that decision: no `release-held` command, no new manifest version, and no audit event. The README also documents that the gateway's `quarantine_texts` guard is not armed by the pipeline. Both are integrity gaps: a held page can never be reviewed, and the defense-in-depth check that should reject a quarantine body is never exercised.

## What Changes

- Add `aivony release-held --run <id> --held <id>` (and `--span <id>` for a held span). It re-parses the source, verifies the page or span is still a held ambiguity and not a prohibited correction/retraction/commentary, creates a new visible-manifest version, appends an audit event, and re-reviews the affected paper.
- Deny-overrides still block prohibited labels after release. A release decision cannot widen the manifest to a correction, retraction, commentary, peer review, replication, or published re-analysis.
- Arm the gateway `quarantine_texts` guard: the pipeline registers the quarantine hashes/texts for the run, and the gateway refuses a request that contains one before any network call. The guard never logs the body.
- Record the release actor/reason, the old and new manifest hashes, the parsed file/page, and the re-review outcome in append-only events.
- Add the CLI text/JSON output and the debug event; update the README limitation.
- Tests: release a held page, refuse a prohibited release, show the new manifest version, prove the guard rejects a prompt with a quarantine body, and keep the three canaries passing.

## Capabilities

### New Capabilities

- `quarantine-controls`: held-page release, manifest versioning, the audit trail, and the armed gateway guard.

### Modified Capabilities

- `cli`: adds `release-held` with its arguments and output.
- `model-gateway`: the quarantine guard is armed by the pipeline and rejects a request containing a quarantined body.

## Impact

- `src/aivony/service/release_held.py`, `src/aivony/service/review_service.py`, `src/aivony/classify/manifests.py`, `src/aivony/classify/pages.py`.
- `src/aivony/store/repository.py` (manifest versions, events), `src/aivony/llm/gateway.py`, `src/aivony/cli/main.py`, `tests/`, `README.md`.
- No policy-matrix, dossier-schema, or exit-code change.
- Priority: P1; integrity and spec compliance, not a graded feature. Depends on none.

## Sequencing

- Priority: P1; it closes a spec gap and removes a documented limitation, but it does not block the submission.
- Depends on: none.
- Blocks: none.
