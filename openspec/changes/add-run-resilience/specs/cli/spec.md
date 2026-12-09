# Spec Delta

## ADDED Requirements

### Requirement: Review supports resume and a too-long policy

`aivony review` SHALL accept `--resume <run-dir>` and `--on-too-long ask|stop|summarize`. It MUST print the resume command when a run stops on a budget or deadline, and MUST keep the exit-code contract: 0 complete, 2 preflight, 3 partial, 4 validation.

#### Scenario: Resume flag

- **WHEN** the user passes `--resume` with an existing run directory
- **THEN** the run continues from the stored state instead of starting a new run

#### Scenario: Too-long flag

- **WHEN** the user passes `--on-too-long summarize`
- **THEN** an oversized paper uses the deterministic summary path

#### Scenario: Partial exit

- **WHEN** a run stops with unreviewed papers
- **THEN** the command exits 3 and prints the resume command

#### Scenario: Validation failure

- **WHEN** a dossier fails lint
- **THEN** the command still exits 4
