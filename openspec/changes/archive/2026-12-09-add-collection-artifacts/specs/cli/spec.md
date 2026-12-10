# Spec Delta

## MODIFIED Requirements

### Requirement: Review produces one dossier per paper

`aivony review <folder> --out <run-dir>` SHALL run the pipeline for each paper and write `<run-dir>/<paper_id>/dossier.md` and `dossier.json`. It MUST accept `--manifest`, `--allow-in-repo`, `--mock`, and `--json`. After the per-paper pass it MUST also publish `<run-dir>/index.md`, `<run-dir>/collection_summary.md`, and `<run-dir>/run_log.json`, and the text and JSON output MUST name those artifacts.

#### Scenario: One paper

- **WHEN** the folder has one paper
- **THEN** one dossier pair is written under the run directory and the collection artifacts are published with a not-assessed cross-paper summary

#### Scenario: Several papers

- **WHEN** the folder has several papers
- **THEN** each paper gets its own dossier pair and the collection artifacts cover the whole run

#### Scenario: Single paper folder

- **WHEN** the folder has `paper.pdf` at its root
- **THEN** it is treated as a one-paper collection and the dossier uses the folder name as the paper ID

#### Scenario: Real paper folder

- **WHEN** a folder contains a PDF, a CSV, and a correction file
- **THEN** the review writes a dossier that passes the linter and a collection summary that passes its own validation

#### Scenario: Mock review

- **WHEN** `--mock` is passed and the fixture prompts have recorded responses
- **THEN** the review writes the committed expected dossier and collection artifacts without network access

#### Scenario: Partial collection

- **WHEN** one paper fails while another is published
- **THEN** the index and run log list both papers and the command still exits with the documented partial-run code
