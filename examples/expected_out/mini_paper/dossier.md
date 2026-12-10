# Dossier: `mini_paper`

- **Status:** ok
- **Schema version:** 2
- **Policy version:** 2

## Summary

The synthetic paper supports its descriptive claims with visible spans, but its causal, predictive, and comparative sentences do not meet the policy standard and cannot be assessed.

## Main claims

| ID | Claim | Type | Main/central | Verdict | Reason | Basis |
| --- | --- | --- | --- | --- | --- | --- |
| C1 | The mean primary score was 12.4 in the intervention group. | descriptive | main, central | Verified | evidence\_supports | internal\_consistency |
| C2 | The intervention reduced the primary score compared with control. | causal | main | Cannot be assessed | inference\_standard\_not\_met | none |
| C3 | Biomarker X predicts the primary score. | predictive | main | Cannot be assessed | inference\_standard\_not\_met | none |
| C4 | The control group had a higher mean score than the intervention group. | comparative | main | Cannot be assessed | inference\_standard\_not\_met | none |
| C5 | The study enrolled 120 adults. | descriptive | main | Verified | evidence\_supports | internal\_consistency |

## Evidence check

### `C1` — The mean primary score was 12.4 in the intervention group.

- **Verdict:** Verified
- **Reason:** evidence\_supports
- **Basis:** internal\_consistency
- **Evidence:**
  - `paper.pdf section Abstract, p. 1` (paper\_table, text, supports): “The mean primary score was 12.4 in the intervention group.”

### `C2` — The intervention reduced the primary score compared with control.

- **Verdict:** Cannot be assessed
- **Reason:** inference\_standard\_not\_met
- **Basis:** none

### `C3` — Biomarker X predicts the primary score.

- **Verdict:** Cannot be assessed
- **Reason:** inference\_standard\_not\_met
- **Basis:** none

### `C4` — The control group had a higher mean score than the intervention group.

- **Verdict:** Cannot be assessed
- **Reason:** inference\_standard\_not\_met
- **Basis:** none

### `C5` — The study enrolled 120 adults.

- **Verdict:** Verified
- **Reason:** evidence\_supports
- **Basis:** internal\_consistency
- **Evidence:**
  - `paper.pdf section Abstract, p. 1` (paper\_table, text, supports): “The study enrolled 120 adults.”

## Data and code check

- **Execution status:** execution\_disabled
- **Isolation tier:** none
- **Files:** `data/measurements.csv`
- **Evidence tiers:** author\_data
- **Outcomes:**
  - review only
  - Execution is disabled by the run manifest; no data or code check was run.

## Reporting gaps

_None reported._

## Questions for the authors

_None recorded._

## Recommendation

- **Decision:** Major revision
- **Confidence:** 55% \(medium\)
- **Rationale:** The descriptive claims cite visible spans; the causal, predictive, and comparative claims cannot be assessed under the policy matrix.
- **Basis:** `C1`, `C4`

## Excluded files

| Path | Reason | Label | Kind | Page | Span |
| --- | --- | --- | --- | --- | --- |
| supplements/correction.pdf | prohibited\_type | correction | file | - | - |
| paper.pdf | prohibited\_header | correction | page | 3 | - |

## Safety flags

- **Instruction-like spans:** `S2`, `S5`
- **Warnings:**
  - instruction-like text flagged in span S2
  - instruction-like text flagged in span S5
  - quarantined file supplements/correction.pdf: correction
  - quarantined page 3 of paper.pdf: correction

## Parse quality

| Page | Chars | Tables | Figures | Figures with caption | Skipped |
| --- | --- | --- | --- | --- | --- |
| 1 | 532 | 1 | 0 | 0 | - |
| 2 | 487 | 0 | 1 | 1 | - |
| 3 | 313 | 0 | 0 | 0 | - |
