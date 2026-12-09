# Design

## Context

`classify/pages.py` already produces `HeldRecord` objects and excludes them from the visible manifest. There is no release service or CLI command, and the manifest version is only an event, not a durable active version. The gateway already has `_contains_quarantined_text` and `LLMRequest.quarantine_texts`, but the pipeline never populates that field, so the guard is unarmed.

See `proposal.md` for motivation and `docs/design/aivony.md` “Quarantine policy” and §6.

## Goals / Non-Goals

**Goals:**

- Let a user release a held page or span with an explicit, auditable decision.
- Keep the visible manifest immutable and versioned.
- Re-review only the affected paper.
- Arm the existing gateway guard without storing or logging the body.

**Non-Goals:**

- Releasing a correction, retraction, commentary, peer review, replication, or re-analysis.
- A UI for release decisions.
- Automatically releasing every held page.
- Changing the review policy or the quarantine rules.

## Decisions

### D1. Release is a service operation, not a file edit

`service/release_held.py` resolves the run and held record, re-parses the source file, re-runs the page/span classifier, and builds a new visible manifest. It writes the new version only after the deny-overrides pass. The CLI is a thin wrapper. This keeps the release path testable and prevents a user from editing the store by hand.

### D2. Deny-overrides still win after release

A held record is an ambiguity, not a permission. The release re-runs the same rules; if the page is a correction/retraction/commentary, the release is refused and the page stays excluded. A `Corrected` banner on an article is still visible; a `Correction to` header is still prohibited. The release cannot widen the manifest beyond the deterministic rules.

### D3. Manifest versions are durable rows

Add a `manifest_versions` table keyed by `(run_id, paper_id, version)` with the hash, visible file/page/span IDs, held IDs, reason, actor, and timestamp. The active version is the highest `version` with `active=1`. The previous version is never mutated. The existing `visible_manifest` event remains as an audit log, but the table is the source of truth for the release.

### D4. Only the affected paper is re-reviewed

The release marks the paper's prior dossier hash and re-runs the paper pipeline with the new manifest. Other papers are untouched. Publication is atomic: the new dossier replaces the old only after lint passes. If the re-review fails, the old dossier stays and the release event records the failure. This avoids re-spending the whole collection for one held page.

### D5. The guard is armed with quarantine hashes

`LLMRequest.quarantine_texts` is populated from the run's quarantine records (hashes plus redacted headers, never bodies where possible). The gateway already rejects a request that contains one before the network call. Because the prompt is built from visible spans, the guard should never fire in a normal run; the test injects a unique quarantined string to prove it does. The guard records a hash/generic reason, never the body.

### D6. Release audit is append-only

Every attempt, successful or refused, writes an event with the run, paper, held ID, actor/reason, old and new manifest hashes, decision, and timestamp. A refused release writes no manifest row. The event never contains the page body; the redacted header is already stored in the quarantine record.

## Risks / Trade-offs

| Risk | Mitigation |
| --- | --- |
| A user releases a prohibited page. | The same deny-overrides run again; the release is refused. |
| A release invalidates citations from other papers. | Only the affected paper's manifest and dossier change; other papers keep their versions. |
| Re-review fails after the manifest changes. | The new version is written only after validation; the old dossier remains active. |
| The guard rejects a legitimate prompt. | It compares exact registered bodies; visible spans are not registered. |
| The manifest table grows. | One row per release, not per run; compact IDs and hashes. |
| Concurrent release and review. | The run lock serializes writers. |

## Migration Plan

Add the `manifest_versions` table and the release service; no existing table changes. Existing runs have no versions table; they can be reconstructed from the `visible_manifest` event if needed, or marked legacy. Rollback removes the command and leaves the table unused.

## Open Questions

None. The exact actor identity (OS user or `--actor`) can be decided at implementation time; the event schema allows an optional actor.
