# Spec Delta

## MODIFIED Requirements

### Requirement: Review produces one dossier per paper

`aivony review <folder> --out <run-dir>` SHALL run the slice pipeline for each
paper and write `<run-dir>/<paper_id>/dossier.md` and `dossier.json`. It MUST
accept `--manifest`, `--allow-in-repo`, `--mock`, `--json`, and an optional
`--name <text>` that stores the run's human label. The name MUST be trimmed and
an empty value MUST mean "no name"; the run ID and output directory MUST NOT
change because of it.

#### Scenario: One paper

- **WHEN** the folder has one paper
- **THEN** one dossier pair is written under the run directory

#### Scenario: Several papers

- **WHEN** the folder has several papers
- **THEN** each paper gets its own dossier pair and a failure in one does not block the others

#### Scenario: Single paper folder

- **WHEN** the folder has `paper.pdf` at its root
- **THEN** it is treated as a one-paper collection and the dossier uses the folder name as the paper ID

#### Scenario: Real paper folder

- **WHEN** a folder contains a PDF, a CSV, and a correction file
- **THEN** the review writes a dossier that passes the linter

#### Scenario: Mock review

- **WHEN** `--mock` is passed and the fixture prompts have recorded responses
- **THEN** the review writes the committed expected dossier without network access

#### Scenario: Named review

- **WHEN** `--name "baseline"` is passed
- **THEN** the output JSON names the run `baseline` while the run ID and output
  directory keep their generated values

## ADDED Requirements

### Requirement: Review reports per-paper and total elapsed time

The default `aivony review` text output SHALL print each paper's elapsed time
and the whole run's elapsed time, and `--json` MUST include `elapsed_ms` on each
paper and at the top level. A run that cannot derive a value MUST print
`unavailable` and emit `null`, never zero.

#### Scenario: Text output

- **WHEN** a run finishes with measured timestamps
- **THEN** each paper line includes its duration and a `run time:` line shows the
  total

#### Scenario: Unavailable duration

- **WHEN** a paper has no end timestamp
- **THEN** its line and JSON entry report the duration as unavailable/null
