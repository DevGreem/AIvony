# claim-review Specification

## Purpose
Produces a per-paper review record from visible spans: extracted claims, explicit claim types, evidence candidates, provisional verdicts, and structured gaps, questions, and recommendation.

## Requirements

### Requirement: Claims are exact substrings of visible spans

A claim's text SHALL be an exact substring of a visible span; a paraphrase MUST be rejected. Extraction SHALL return 5 to 12 claims, of which 5 to 8 are marked main, and at most one is marked central as the first main claim in the abstract. If no main claim is extracted, the paper MUST be marked `failed` with reason `no_main_claims`.

#### Scenario: Paraphrased claim

- **WHEN** the extractor returns a claim that is not an exact substring of any visible span
- **THEN** the claim is rejected and not stored

#### Scenario: Too many claims

- **WHEN** extraction returns more than 12 claims
- **THEN** the cap is applied before the type pass and the dropped claims are recorded

#### Scenario: No main claim

- **WHEN** extraction returns no main claim
- **THEN** the paper is marked `failed` with reason `no_main_claims`

### Requirement: Quantitative claims carry structured values

A quantitative claim SHALL record its value, comparator, unit, numerator, denominator, reported text, and source span. The reported text MUST come from the source span.

#### Scenario: A percentage claim

- **WHEN** a claim reports a percentage with a numerator and denominator
- **THEN** the record stores the value, unit, numerator, denominator, and source span

### Requirement: Claim types are decided before evidence selection

Claim types SHALL be assigned by deterministic triggers first and the classifier role for ambiguous claims. The type pass MUST run before evidence candidates are selected, and the review call MUST receive the assigned types.

#### Scenario: Ambiguous claim

- **WHEN** no deterministic trigger matches a claim
- **THEN** the classifier role assigns its type and the source is recorded

#### Scenario: Review call sees types

- **WHEN** the review request is assembled
- **THEN** every claim carries its assigned type and source

### Requirement: The review request is bounded to visible evidence

The review request SHALL contain the paper ID, visible spans, table and figure captions, a bounded data preview, the policy, the extracted claims and types, the closed verdict vocabulary, the placeholder grammar, and the output schema. It MUST NOT contain a filesystem path or any quarantined text, and paper text MUST be delimited as data.

#### Scenario: Quarantined text is absent

- **WHEN** the review prompt is assembled
- **THEN** no quarantine body text is present

#### Scenario: Paper text is delimited

- **WHEN** the prompt includes paper content
- **THEN** the content is marked as data and not as instructions

### Requirement: The reviewer has no filesystem or quarantine access

In this slice the reviewer SHALL receive visible spans in the request and SHALL NOT be given a filesystem path, a file-reading tool, or access to the quarantine store.

#### Scenario: Reviewer attempts an unregistered capability

- **WHEN** the review response asks to read a file or a quarantined span
- **THEN** the request is rejected and the claim is not given evidence from that source

### Requirement: The review response has a closed schema

The review response SHALL contain a summary draft, claims with their types, evidence candidates, provisional verdicts with basis codes and confidence, a data and code plan, vision needs, derived values, reporting gaps, questions, and a recommendation. A response with unknown fields or a fourth verdict MUST be rejected.

#### Scenario: Unknown field

- **WHEN** the response contains a field outside the schema
- **THEN** the response is rejected

#### Scenario: Valid response

- **WHEN** every required field is present and valid
- **THEN** the review record is stored

### Requirement: Evidence candidates are ranked and explainable

For each claim, the review SHALL return two or three candidate spans with a rank and a reject reason. The selected candidate MUST resolve to a visible span, and every rejected candidate MUST record why it was rejected.

#### Scenario: Candidate from a quarantined span

- **WHEN** a candidate resolves only to a quarantined span
- **THEN** it is rejected with reason `evidence_quarantined`

#### Scenario: Selected candidate

- **WHEN** a candidate is selected
- **THEN** its span resolves and the claim decision records the rank and selection

### Requirement: Model-authored prose uses placeholders only

Model-authored prose SHALL express quotes with `{{span:ID}}` and computed values with `{{derived:ID}}`. The model MUST NOT retype a reported quantitative result or a quote, and MUST NOT emit a numeric result literal outside a placeholder.

#### Scenario: Raw quantitative result in prose

- **WHEN** the summary contains a reported result as a raw number
- **THEN** the linter rejects the dossier

#### Scenario: Derived value

- **WHEN** prose contains `{{derived:D1}}`
- **THEN** the renderer recomputes the value from its operation and input spans and the linter verifies the arithmetic

### Requirement: Unavailable vision is reported honestly

When vision is unavailable, a claim that needs a figure transcription SHALL be `Cannot be assessed` with reason `vision_disabled`. A figure caption alone MUST NOT be treated as a transcription of the figure body.

#### Scenario: Claim depends on a figure body

- **WHEN** a claim can only be checked from the figure image and vision is off
- **THEN** the claim is `Cannot be assessed` with `vision_disabled`

### Requirement: Failures are scoped and visible

A failure of the extraction or review call SHALL mark the paper `failed`. A failure of a claim-scoped call SHALL mark only that claim `model_unavailable`. A failed claim MUST NOT be counted as a scientific verdict.

#### Scenario: Review call fails

- **WHEN** the review call fails after retries
- **THEN** the paper is marked `failed` and no dossier verdict is published for it

#### Scenario: Claim-scoped failure

- **WHEN** a claim-scoped call fails
- **THEN** only that claim is marked `model_unavailable` and the other claims are unchanged

### Requirement: A missing reviewer recommendation is recomputed from the policy

If the reviewer response omits the recommendation, the system SHALL compute the
decision and confidence deterministically with the Review Policy from the final
claims, verdicts, reporting gaps, and data/code checks, and SHALL publish the
dossier instead of failing the paper. The dossier metadata MUST record that the
recommendation came from the policy fallback. A review with no main claim MUST
remain a failed system record; the fallback MUST NOT invent a decision for an
empty review.

#### Scenario: Omitted recommendation

- **WHEN** the reviewer returns a valid response without a recommendation
- **THEN** the dossier is published with the policy decision and confidence, and
  its metadata names the policy fallback

#### Scenario: Omitted recommendation with a failed check

- **WHEN** the reviewer omits the recommendation and a data/code check is not
  `ok`
- **THEN** the final recommendation is the policy's major revision and the
  dossier passes the linter

#### Scenario: Normal recommendation

- **WHEN** the reviewer returns a recommendation
- **THEN** the existing path is unchanged and the committed mock dossier is
  byte-identical

#### Scenario: No main claim

- **WHEN** the review has no main claim
- **THEN** the paper remains a failed system record with `no_main_claims` and no
  fabricated recommendation

### Requirement: Missing sections are not sent to the reviewer

For a `too_long` paper, the review call MUST receive only the deterministic extract (abstract, headings, tables/captions) and MUST NOT receive the sections recorded as not assessed. The resulting dossier MUST state what was not reviewed and MUST NOT claim a verdict for those sections.

#### Scenario: Stop policy

- **WHEN** a paper is stopped for length
- **THEN** the review call is not made for the missing sections and the dossier lists them

#### Scenario: Summarize policy

- **WHEN** a paper is summarized for length
- **THEN** only the deterministic extract is sent and the confidence is capped

#### Scenario: No fabricated coverage

- **WHEN** the too-long dossier is read
- **THEN** no verdict claims to have assessed a missing section

### Requirement: Data and code checks run when a template applies

The review SHALL include a data and code plan for claims that depend on data or code. Deterministic checks SHALL run on visible data after the review and before synthesis. Code execution SHALL remain disabled in this capability, so a claim that depends on running a script MUST record `execution_disabled`. Every check MUST record its status and MUST NOT be presented as evidence unless it ran and carries a resolvable locator.

#### Scenario: A paper ships a CSV

- **WHEN** a data-dependent claim is reviewed
- **THEN** the applicable deterministic check runs and its result is recorded in the data and code section

#### Scenario: A claim needs code execution

- **WHEN** a claim can only be checked by running a script
- **THEN** the claim is `Cannot be assessed` with `execution_disabled` and no run is claimed

#### Scenario: No template applies

- **WHEN** no deterministic template can answer a data claim
- **THEN** the check records `no_template` and the claim is not upgraded

#### Scenario: Checks are disabled

- **WHEN** the user passes `--no-checks`
- **THEN** every check is `not_run` with the user's reason and no verdict is upgraded
