# Design

## Context

`check_no_raw_numeric_literals` scans model-authored prose after removing
placeholders. The only exemptions are `policy.is_allowed_numeric_literal`
(years, table/figure/section references, citation brackets, and one- or
two-digit counts). The observed run put `12%` and `1.12` in the confidence
rationale to explain why the cited paper table maps to `high` confidence, even
though both tokens are verbatim in the claim and the evidence. The paper failed
even though every number was traceable to a stored span.

## Goals / Non-Goals

**Goals:**

- Accept a numeric literal that the rationale copies from its cited claim,
  evidence ref, or cited span.
- Accept a recommendation rationale that copies a number from a claim, span, or
  derived value named in `basis_refs`.
- Keep rejecting a number that is absent from those sources.
- Keep the rule conservative when no source resolves.

**Non-Goals:**

- Reinterpreting numeric equivalence (for example `12%` versus `12 percent`);
  only the exact token counts as cited.
- Scanning the whole collection or unrelated claims of the same paper: a
  rationale may only quote the sources it actually cites.
- Exempting the summary, reporting gaps, questions, or a recommendation without
  resolvable refs. Those fields stay on the conservative allowlist behavior.
- Changing rendered output or the dossier schema.

## Decisions

### D1. Compare exact numeric tokens

The rule extracts tokens from the cited source text with the same
`_NUMERIC_LITERAL_RE` and checks set membership. Exact token equality keeps the
boundary safe: a rationale `12` is not accepted because a span contains `120`,
and a paraphrased `12%` is not accepted because a span says `12 percent`.
Normalizing units or values would let a model retype a different number.

### D2. Source text comes from the record and the resolver

For `evidence_confidence_rationale` the sources are:

- `claim.text` and the text of the claim's stored span (`claim.span_id`);
- every `EvidenceRef.text`, which the `evidence_text_mismatch` rule already
  requires to be contained in its stored span;
- the text of stored spans named by `verdict.basis_refs`;
- the computed output of derived values named by `verdict.basis_refs`.

The evidence-ref text and the stored span are both included because a ref may
quote a short prefix while the rationale repeats a number from the full table,
figure, or sheet cell.

For `recommendation.rationale` the sources are the claim texts, stored spans,
and derived outputs named by `basis_refs`. Gap references are skipped on
purpose: a gap is model prose, not a source, so it must not launder a number
into the rationale.

### D3. No cited source keeps the current behavior

`_ProseField.source_texts` defaults to an empty tuple. The summary, reporting
gaps, questions, and a recommendation whose refs do not resolve therefore keep
the old allowlist-only check. A rationale with no claim or evidence cannot claim
that a number is cited.

### D4. The rule remains read-only

The change only reads the record and the resolver. It does not repair, rewrite,
or re-render any field, so the committed mock dossier and expected outputs stay
byte-identical.

## Risks / Trade-offs

| Risk | Mitigation |
| --- | --- |
| A model puts an invented number in the claim text and repeats it in the rationale. | `claim_text_mismatch` already requires claim text to be contained in its stored span, so the number still needs real source text. |
| An evidence ref carries a number the stored span does not. | `evidence_text_mismatch` already rejects that ref, so the field fails for a stronger reason. |
| A rationale repeats a number from an unrelated claim. | Sources are limited to the verdict's own claim and refs, or the recommendation's `basis_refs`; the rest of the paper is not searched. |
| The exemption hides a model regression. | Invented numbers and the no-source fields still produce `numeric_literals` findings. |
| The summary still rejects its own numbers. | Intentional: without a specific claim or evidence ref the rule cannot establish provenance. |
