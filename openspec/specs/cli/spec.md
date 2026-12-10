# cli Specification

## Purpose
Gives judges and the author a preflight-and-run path that proves configuration and budget fit before spending tokens, and a clear exit status for complete, partial, and invalid runs.

## Requirements

### Requirement: The CLI is reachable in two ways

The command SHALL be available as `aivony` after installation and as `python -m aivony`. Both MUST expose the same commands.

#### Scenario: Module invocation

- **WHEN** the user runs `python -m aivony --help`
- **THEN** the command list is printed

#### Scenario: Console script

- **WHEN** the user runs `aivony --help`
- **THEN** the same command list is printed

### Requirement: Plan reports the run without spending tokens

`aivony plan <folder> [--manifest <path>] [--json]` SHALL inventory papers, missing files, quarantined files, detected code, execution availability, and estimated calls and tokens. It MUST make no model call. Cost SHALL be marked unavailable in this slice because pricing is deferred. `--json` MUST write machine-readable output to stdout.

#### Scenario: Clean folder

- **WHEN** the user plans a folder with one paper
- **THEN** the report lists the paper, its files, exclusions, and the estimate

#### Scenario: Manifest is supplied

- **WHEN** `--manifest` points to a readable manifest
- **THEN** the plan uses it for the inventory and quarantine report

#### Scenario: Cost is unavailable

- **WHEN** `aivony plan` reports the estimate
- **THEN** it marks cost unavailable and states that pricing is deferred

#### Scenario: Plan makes no call

- **WHEN** `aivony plan` runs
- **THEN** no model call is recorded

### Requirement: Doctor checks the environment before spend

`aivony doctor` SHALL check the Python version, required packages, provider key presence, JSON capability, and output writability. It MUST make at most one cheap capability probe unless `--no-probe` or `--mock` is passed.

#### Scenario: Everything is ready

- **WHEN** the environment is complete and a key is present
- **THEN** doctor reports ready and exits 0

#### Scenario: Missing key

- **WHEN** a required key is absent
- **THEN** doctor reports the variable name and exits 2

#### Scenario: No probe

- **WHEN** `--no-probe` is passed
- **THEN** doctor performs no model call

#### Scenario: Mock mode

- **WHEN** `--mock` is passed
- **THEN** doctor checks the recorded responses and requires no provider key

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

### Requirement: Exit codes distinguish complete, partial, and invalid runs

The CLI SHALL exit 0 when every paper produced a lint-clean dossier, 2 for configuration or key errors, 3 when any paper is failed or missing a dossier, and 4 when validation fails.

#### Scenario: Complete run

- **WHEN** every paper passes lint
- **THEN** the command exits 0

#### Scenario: One paper fails

- **WHEN** one paper fails while another is published
- **THEN** the command exits 3

#### Scenario: Validation failure

- **WHEN** a dossier fails lint
- **THEN** the command exits 4

### Requirement: Output channels are separated and redacted

Progress SHALL go to stderr and machine-readable output to stdout. Error messages MUST include the problem, cause, and fix, MUST NOT print a traceback unless `--debug` is passed, and MUST NOT print keys or full paper text.

#### Scenario: JSON output

- **WHEN** `--json` is passed
- **THEN** stdout contains only the JSON document and progress appears on stderr

#### Scenario: Configuration error

- **WHEN** a provider is misconfigured
- **THEN** the message states the problem, cause, and fix without a traceback

### Requirement: Spend is blocked until preflight passes

`aivony review` SHALL verify the required role keys and capabilities before the first model call. A missing key or unsupported JSON output MUST stop the run with exit code 2 before any token is spent.

#### Scenario: Unsupported JSON output

- **WHEN** the reviewer provider does not support JSON output
- **THEN** review stops before the first call and exits 2

#### Scenario: Valid preflight

- **WHEN** every required role has a key and the needed capabilities
- **THEN** review proceeds to the first paper

### Requirement: Doctor reports the structured-output mode

`aivony doctor` SHALL report, for each required role, whether structured output is strict (`supports_json_schema`) or JSON-object only. The report MUST keep a missing `supports_json` as a failure and MUST treat missing strict support as informational.

#### Scenario: Strict provider

- **WHEN** a required role resolves to a provider with `supports_json_schema = true`
- **THEN** the doctor detail says the mode is strict

#### Scenario: JSON-object provider

- **WHEN** a required role resolves to a provider without strict support
- **THEN** the doctor detail says JSON-object mode and the check remains ok

#### Scenario: No JSON support

- **WHEN** a required role resolves to a provider with `supports_json = false`
- **THEN** the doctor check fails with the existing capability message

### Requirement: Review records the vision toggle

`aivony review` SHALL accept `--vision` and `--no-vision`. It MUST default to no vision, record the effective choice in the run manifest and dossier metadata, and report it in the text and `--json` output.

#### Scenario: Default off

- **WHEN** neither flag is passed
- **THEN** the run records `vision_enabled=false` and no image is sent

#### Scenario: Explicit on

- **WHEN** `--vision` is passed
- **THEN** the run records `vision_enabled=true` and may send requested regions

#### Scenario: Explicit off

- **WHEN** `--no-vision` is passed
- **THEN** the run records `vision_enabled=false` and no image is sent

#### Scenario: JSON output

- **WHEN** `--json` is passed
- **THEN** the result includes the vision toggle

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

### Requirement: Review records execution consent

`aivony review` SHALL accept `--allow-exec` and `--no-exec`. It MUST default to no execution, record the effective consent in the run manifest, report it in the text and `--json` output, and include the isolation tier used for any execution.

#### Scenario: Default refusal

- **WHEN** neither flag is passed
- **THEN** the run records `disabled` and no subprocess runs

#### Scenario: Explicit consent

- **WHEN** `--allow-exec` is passed
- **THEN** the run records `allowed` and may execute inside the sandbox

#### Scenario: Explicit refusal

- **WHEN** `--no-exec` is passed
- **THEN** the run records `refused` and no subprocess runs

#### Scenario: JSON output

- **WHEN** `--json` is passed
- **THEN** the result includes the consent value and the isolation tier

### Requirement: The desktop command is optional

`aivony desktop [--port 0] [--no-open]` SHALL start the browser UI server and open it in a native window when the `desktop` extra and a platform webview are available. Without the extra or webview, it MUST exit 2 with a clear hint, and MUST NOT affect the browser UI or any other command.

#### Scenario: Extra installed

- **WHEN** the `desktop` extra and a webview are installed
- **THEN** the native window opens on the local URL

#### Scenario: Extra missing

- **WHEN** the `desktop` extra is not installed
- **THEN** the command exits 2 with the install hint

#### Scenario: WebView missing

- **WHEN** the extra is installed but the platform webview is missing
- **THEN** the command prints the URL and exits 2 with the `aivony ui` hint

#### Scenario: Browser UI

- **WHEN** the desktop extra is missing
- **THEN** `aivony ui` and the other commands still work

### Requirement: Release-held command

`aivony release-held --run <id> --held <id>|--span <id>` SHALL release one held record, re-review the affected paper, and print the paper, decision, old and new manifest hashes, and dossier path. It MUST support `--json` and MUST use the existing exit codes: 0 success, 2 configuration or run error, 3 the re-review failed, 4 validation failed.

#### Scenario: Successful release

- **WHEN** a held record is released and the paper re-reviews cleanly
- **THEN** the command exits 0 and prints the new manifest and dossier paths

#### Scenario: Refused release

- **WHEN** the record is prohibited or unknown
- **THEN** the command exits 2 and makes no change

#### Scenario: JSON output

- **WHEN** `--json` is passed
- **THEN** stdout contains one JSON document with the decision and hashes
