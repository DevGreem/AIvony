# Design

## Context

`policy-synthesis` already applies the matrix, recomputes confidence, and adds `ReportingGap` records for claims it downgrades. The dossier renderer prints the questions section from `DossierRecord.questions`; the review model often leaves it empty. The linter only requires the section, so an empty question list passes.

This change extends the existing pure synthesis pass. It does not call a model, add evidence, or change a verdict.

## Goals / Non-Goals

**Goals:**

- Every missing-information gap produces a resolvable author question.
- The derivation is deterministic, deduplicated, and idempotent.
- A record that already satisfies the matrix still receives the question.
- The expected mock dossier remains unchanged.

**Non-Goals:**

- Generating questions from documented problems or contradictions.
- Rewriting the question prose with a model.
- Requiring a minimum number of questions in the linter.
- Changing the dossier schema or exit codes.

## Decisions

### D1. Questions come from gaps, not from claims

A `ReportingGap` is already the structured statement of missing information. It carries the claim and evidence refs. Deriving one question per gap gives the reader an actionable request without inventing a new finding or changing a claim verdict.

Alternative considered: require at least one question in the linter. Rejected because the model can return an empty list, and a linter rule would reject an otherwise valid dossier instead of fixing it.

### D2. One question per gap, deduplicated by gap id

The question basis contains the gap id first, then the gap's own refs. If any existing question already has the gap id in its basis, the gap is covered. This makes the second pass a no-op and keeps the question linked to the gap in the dossier.

### D3. Questions are independent of verdict changes

The current synthesis early-returns when no claim changes. That would skip a record whose gap already existed. The early return now requires no changes **and** no new questions; the return copy carries the questions and audit metadata even when verdicts are untouched.

### D4. Deterministic text and no numbers

The question names the gap id and restates the gap text. It does not invent numbers or quotes, so the existing numeric-literal and placeholder rules remain satisfied. The gap text is already model-authored and linter-scanned.

### D5. Audit is additive

`metadata.synthesis.questions_added` lists the gap ids added in the pass. Existing metadata fields are preserved; the expected mock, with no gaps, is not changed.

## Risks / Trade-offs

| Risk | Mitigation |
| --- | --- |
| A generic question is less useful than a model-written one. | It names the gap and restates the missing information; the structured evidence remains next to it. |
| A question duplicates an existing one. | Coverage is checked by gap id in `basis_refs`. |
| A gap text contains numbers. | The gap itself is already scanned; the question does not add raw result numbers. |
| A missing-information gap is not actually a question for the authors. | The gap type is explicitly `missing_information`; documented problems do not produce questions. |

## Migration Plan

Additive. No schema or DB change. The service already calls `synthesize`. Rollback is removing the question block and the `questions` field from the synthesized copy.

## Open Questions

None. Model-authored question polishing belongs to a later prompt/synthesis change.
