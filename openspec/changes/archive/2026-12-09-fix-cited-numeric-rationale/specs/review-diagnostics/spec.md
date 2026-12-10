# Spec Delta

## ADDED Requirements

### Requirement: Confidence rationale may quote cited results

An `evidence_confidence_rationale` numeric literal MUST NOT be reported by
`numeric_literals` when the exact token appears in the associated claim text,
the claim's stored span, or any evidence ref text or cited span of that verdict.

#### Scenario: Confidence rationale quotes the cited result

- **WHEN** a verdict's rationale contains `12%` and `1.12` and the associated
  claim or an `EvidenceRef` of that verdict contains the same tokens
- **THEN** the linter emits no `numeric_literals` finding for them

#### Scenario: Invented confidence number

- **WHEN** a confidence rationale contains `999` but no cited claim, evidence
  ref, span, or derived value contains that token
- **THEN** `numeric_literals` reports `999`

### Requirement: Recommendation rationale may quote its basis refs

A `recommendation.rationale` numeric literal MUST NOT be reported when the exact
token appears in a claim, stored span, or derived output named by
`recommendation.basis_refs`. Gap references are model prose and MUST NOT be
treated as a source.

#### Scenario: Recommendation rationale quotes a referenced claim

- **WHEN** the rationale contains a numeric token that appears in a claim named
  by `recommendation.basis_refs`
- **THEN** the linter emits no `numeric_literals` finding for it

#### Scenario: Invented recommendation number

- **WHEN** a recommendation rationale contains a token absent from all its
  resolvable basis refs
- **THEN** `numeric_literals` reports the token

### Requirement: Uncited rationale numbers remain findings

The summary, reporting gaps, questions, and a rationale without a resolvable
cited source MUST keep the conservative allowlist-only behavior. The rule MUST
NOT alter any record field or rendered artifact.

#### Scenario: Allowlisted reference

- **WHEN** a rationale mentions `Table 2` or a four-digit year
- **THEN** the existing allowlist passes and no finding is emitted

#### Scenario: Rationale without cited sources

- **WHEN** a recommendation rationale has no resolvable `basis_refs` and repeats
  a reported number
- **THEN** `numeric_literals` keeps reporting the uncited literal
