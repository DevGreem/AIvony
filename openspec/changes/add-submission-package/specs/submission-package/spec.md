# Spec Delta

## Purpose

Makes the repository self-sufficient for a judge: the required project documents, a real documented failure, honest run details, a scored quality rubric, a writeup draft, a video script, and a submission checklist.

## ADDED Requirements

### Requirement: The repository documents one real failure

The repository SHALL include `docs/FAILURE.md` describing one failure observed in a real run. It MUST name the paper ID, claim, and locator, explain what the system did, show the decision-path evidence, state the root cause, and give the fix or workaround. It MUST use short quotes only and MUST NOT reproduce a full paper or a restricted file.

#### Scenario: Failure is real

- **WHEN** the failure report is compared with the run artifacts
- **THEN** the claim, locator, and decision path match a recorded run

#### Scenario: Root cause is specific

- **WHEN** the report explains the failure
- **THEN** it names the stage, the policy or model decision, and the corrective action

#### Scenario: No data leak

- **WHEN** the report is inspected
- **THEN** it contains no full paper text and no competition data file

### Requirement: Run details report models, time, and cost

The repository SHALL include `docs/RUN_DETAILS.md` with the models and versions, API providers, role assignments, hardware, the exact command, and the measured time and cost per paper and per collection. It MUST report free-tier and paid-equivalent cost separately and MUST mark unavailable values instead of inventing them.

#### Scenario: Model inventory

- **WHEN** the run details are read
- **THEN** every role names its provider and model version

#### Scenario: Per-paper cost

- **WHEN** the run used several papers
- **THEN** the document reports per-paper and collection totals with their source

#### Scenario: Unpriced model

- **WHEN** a model has no price entry
- **THEN** the document says unavailable, not zero

### Requirement: The quality rubric is explicit and scored

The repository SHALL include `docs/QUALITY_RUBRIC.md` with seven criteria (summary, claims, evidence, data/code, gaps, questions, recommendation), a 1–5 scale, and a 4.0 average threshold. `docs/QUALITY_SCORE.md` MUST record the paper-01 score and the prompt iterations that changed it.

#### Scenario: Seven criteria

- **WHEN** the rubric is read
- **THEN** each criterion has a 1–5 descriptor and the threshold is stated

#### Scenario: Scored paper

- **WHEN** a paper is scored
- **THEN** the per-criterion values and the average are recorded with the run ID

#### Scenario: Prompt iteration

- **WHEN** the prompt changes
- **THEN** the score file records the change and the new score

### Requirement: The writeup covers the required disclosures

The repository SHALL include `docs/WRITEUP.md` with the project description, the models and versions, the API providers, the estimated time and cost, the documented failure link, the repository link, the video link, the data-use statement, and the limitations. It MUST NOT include a key, a password, or a restricted data file.

#### Scenario: Required sections

- **WHEN** the writeup is read
- **THEN** it contains every disclosure the competition asks for

#### Scenario: Link check

- **WHEN** a link is present
- **THEN** it resolves or is clearly marked as a placeholder before submission

#### Scenario: No secret

- **WHEN** the writeup is inspected
- **THEN** it contains no credential

### Requirement: The video script covers the demo path

The repository SHALL include `docs/VIDEO_SCRIPT.md` with a short script and shot list that shows the problem, one dossier, the quarantine boundary, the linter, and the run details. The final video link MUST be recorded in `docs/WRITEUP.md` and the README.

#### Scenario: Demo path

- **WHEN** the script is followed
- **THEN** the video shows a real dossier and the evidence/locator path

#### Scenario: Link

- **WHEN** the video is uploaded
- **THEN** the link appears in the writeup and the README

### Requirement: The README is the judge entry point

The README SHALL state the current status, installation, the offline and real-provider quickstarts, the required environment variables, the output tree, the measured run, the limitations, and links to the design, failure, run details, writeup, and video. It MUST NOT contain a key or competition data.

#### Scenario: Clean clone

- **WHEN** a judge follows the offline quickstart
- **THEN** the mock dossier and collection artifacts are produced without a key

#### Scenario: Real provider

- **WHEN** a judge configures a key
- **THEN** the README names the variable and the supported endpoint shape

#### Scenario: Links

- **WHEN** the README is read
- **THEN** every required document is linked

### Requirement: A submission checklist verifies the package

The repository SHALL include a submission checklist that verifies: the repository is public; no key or competition data is tracked; the setup commands work from a clean clone; the failure, run details, writeup, and video links exist; the models/providers/cost disclosures are present; and the final commit is the one linked in the writeup.

#### Scenario: Checklist run

- **WHEN** the checklist is executed before submission
- **THEN** every item has a pass/fail result and a remediation

#### Scenario: Hygiene

- **WHEN** the repository is checked
- **THEN** no key, competition data, or oversized non-fixture file is tracked

#### Scenario: Link resolution

- **WHEN** the checklist checks the links
- **THEN** a broken link is reported before submission
