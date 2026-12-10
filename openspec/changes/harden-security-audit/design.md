# Design

## Context

The audit covered the integrated pipeline after the checks, quarantine,
resilience, sandbox, vision, and resolver slices. It found one high-severity
integrity gap, four medium-severity issues, and four low-severity issues. The
fixes are deliberately small and enforce the existing contracts; they do not add
a new capability. A real paper-01 run then found a page-span containment leak
(SEC-010) that belongs to the same hardening pass.

## Goals / Non-Goals

**Goals:**

- Recognize the common correction/retraction variants before they reach a
  prompt or a dossier.
- Keep the armed guard useful without rejecting ordinary prompts.
- Keep quarantined captions out of the too-long prompt and dossier.
- Keep ingestion inside the paper folder.
- Make `release-held --held` do what it says for a held span.
- Make the UI token comparison and the budget guard robust.
- Exclude a visible page span that contains a quarantined/held child.
- Leave the normal deterministic/prompt behavior unchanged.

**Non-Goals:**

- Re-verifying the run database against input hashes (SEC-006).
- Pinning CI actions and installing from the lockfile (SEC-009).
- A new quarantine capability or a new evidence tier.
- Rewriting the parser or the review policy.

## Decisions

### D1. Deny-overrides are broadened, not weakened

The quarantine rules still run first and still win. The new patterns cover the
common publisher variants and filenames with a year glued to the word; a
prohibited label still cannot be released. The held/ambiguous path and the
`Correction to:` behavior are unchanged.

### D2. The guard registers only a whole body

The guard is defense in depth, not the primary manifest. Registering every short
span (a table cell `0`, a heading) made ordinary prompts fail. The fix requires
a minimum body length, keeps the body in memory only, and leaves the visible
manifest and the page-level quarantine records as the real boundary.

### D3. The too-long extract uses the visible parts

`too-long summarize` previously passed every parsed table and figure to the
prompt. It now reuses the visible-span filter, so a caption from a quarantined
page is never sent and never written into the dossier metadata.

### D4. Ingestion rejects symlinks

A paper bundle can contain a symlink to a local file. The safe behavior is to
skip the link with a warning, not to follow it, hash it, or send its content to
a provider. The paper directory itself must not be a symlink.

### D5. `release-held` normalizes the target

A held record with a `span_id` is a span release even when the user passes
`--held`; releasing the page would expose more text than the user selected. The
event and the manifest version record the span ID.

### D6. Small robustness fixes

The UI token comparison encodes both sides as UTF-8 before
`secrets.compare_digest`; the budget guard requires `math.isfinite` and a
non-negative value. Both are local checks with no new behavior on the happy
path.

### D7. A page span may not contain a quarantined child

The page span is the parent of every section span on a page. If a child is
quarantined or held, the page span would still carry its body to the reviewer.
The classifier excludes the page span when it literally contains the child text,
records an `ExcludedFile` entry for audit, and keeps the page and its other
section spans visible. A release that removes the child from the held set also
restores the page span.

### D8. Residual items are documented

SEC-006 (the release command trusts the run database for the input root and does
not re-verify input hashes) and SEC-009 (CI installs without the lockfile and
uses actions by tag) are low-risk but real. They need a separate design decision
and are recorded as limitations, not silently fixed.

## Risks / Trade-offs

| Risk | Mitigation |
| --- | --- |
| A broader denylist quarantines a legitimate article label. | The patterns target publisher correction/retraction conventions; the held and article fixtures still pass. |
| The guard misses a short leak. | The visible manifest and the page-level records remain the primary boundary; the guard is defense in depth. |
| A page span exclusion loses useful page text. | The page stays visible; only the parent page span is excluded; section spans remain. |
| A symlink is a legitimate bundle layout. | The skip is recorded as a warning; the user can copy the file into the bundle. |
| A release now exposes less text. | That is the intended span-scoped behavior; a page release still uses `--held` on a page record. |

## Migration Plan

Additive. No schema, dossier, or policy change. The quarantine records and
manifest versions record the new exclusions; existing runs are unaffected until
they are re-reviewed.

## Open Questions

None. SEC-006 and SEC-009 are explicitly deferred.
