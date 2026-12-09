# Proposal

## Why

A read-only security audit of the integrated pipeline found one high-severity
integrity gap, four medium-severity issues, and four low-severity issues. The
high and medium findings were real:
- common correction/retraction variants were not recognized by the quarantine
  denylist;
- the armed guard could reject legitimate prompts because it registered short
  quarantine fragments;
- `too-long summarize` could include captions from quarantined pages;
- ingestion followed symlinks and could read files outside the paper folder;
- `release-held --held` on a span released the whole page instead of the span.

A later real paper-01 run exposed one more integrity leak: a visible **page
span** still contained a quarantined child span, so the guard rejected the whole
review. The fix is included here as SEC-010.

## What Changes

- Expand the quarantine denylist for author/publisher/editorial corrections,
  correction notices, retraction notes, "authors have retracted", "retracted
  article/paper/study", and filenames with a year glued to the word.
- Require a minimum body length before a quarantine fragment is registered with
  the gateway guard, and keep the full body in memory only.
- Filter tables and figures in `too-long summarize` by visible spans so a
  quarantined caption never reaches the prompt or the dossier.
- Skip symlinked paper directories and files during ingestion; record a warning
  and do not hash or read the target.
- Normalize `release-held --held` on a span record to a span release, not a page
  release.
- Compare UI tokens as bytes so a non-ASCII token returns 403, not 500.
- Reject a non-finite `budget_usd` before any model call.
- Exclude a visible page span when it contains a quarantined or held child span;
  keep the rest of the page's section spans visible and restore the page span
  when the child is released.
- Document the two residual low-risk items: the release command trusts the run
  database for the input root/output directory and does not re-verify input
  hashes (SEC-006), and CI installs without the lockfile and uses actions by tag
  (SEC-009).

## Capabilities

### New Capabilities

None.

### Modified Capabilities

None. The fixes enforce requirements that already exist in the quarantine,
ingestion, model-gateway, UI, and review specs. This is a hardening change, so
the change declares `skip_specs: true`; the main specs do not gain a new
externally visible behavior beyond the documented fixes.

## Impact

- `src/aivony/classify/rules.py`, `src/aivony/classify/pages.py`,
  `src/aivony/service/review_service.py`, `src/aivony/review/too_long.py`,
  `src/aivony/ingest.py`, `src/aivony/service/release_held.py`,
  `src/aivony/ui/security.py`.
- Tests in `tests/test_classify.py`, `tests/test_quarantine.py`,
  `tests/test_resilience.py`, `tests/test_ingest.py`, `tests/test_ui_security.py`,
  and the regression tests for the page-span containment.
- No dossier-schema, policy-matrix, store-schema, or exit-code change.
- SEC-006 and SEC-009 remain documented limitations until a separate change
  addresses them.

## Sequencing

- Priority: P1; integrity and robustness. The high/medium fixes are already in
  the branch and covered by tests.
- Depends on: the existing quarantine, ingestion, guard, release, and UI slices.
- Blocks: none. It is a hardening pass, not a new capability.
