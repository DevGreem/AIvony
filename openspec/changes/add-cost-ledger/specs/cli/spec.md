# Spec Delta

## MODIFIED Requirements

### Requirement: Plan reports the run without spending tokens

`aivony plan <folder> [--manifest <path>] [--json]` SHALL inventory papers, missing files, quarantined files, detected code, execution availability, and estimated calls and tokens. It MUST make no model call. When the configured roles resolve to priced models, it SHALL estimate the free-tier and paid-equivalent cost per paper and for the collection; otherwise it MUST name the unpriced roles and mark the affected estimate unavailable. `--json` MUST write machine-readable output to stdout.

#### Scenario: Clean folder

- **WHEN** the user plans a folder with one paper
- **THEN** the report lists the paper, its files, exclusions, and the estimate

#### Scenario: Manifest is supplied

- **WHEN** `--manifest` points to a readable manifest
- **THEN** the plan uses it for the inventory and quarantine report

#### Scenario: Cost is available

- **WHEN** every configured role resolves to a model with a price entry
- **THEN** the plan reports a per-paper and collection cost estimate with its assumptions

#### Scenario: Cost is unavailable

- **WHEN** one or more configured roles cannot be priced
- **THEN** the plan names them and marks the affected estimate unavailable

#### Scenario: Plan makes no call

- **WHEN** `aivony plan` runs
- **THEN** no model call is recorded
