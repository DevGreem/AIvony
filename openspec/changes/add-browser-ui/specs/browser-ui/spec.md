# Spec Delta

## Purpose

Serves a local, read-mostly browser interface over the review service so a user can start runs and inspect their dossiers without the CLI, while keeping the app local to the machine.

## ADDED Requirements

### Requirement: The browser UI is optional and service-only

The browser UI SHALL be installable through an optional extra and SHALL call `ReviewService` for every operation. It MUST NOT read the SQLite store, import the pipeline, or duplicate review logic. The core install and every CLI command MUST work without the extra.

#### Scenario: Core install

- **WHEN** a user installs without the `ui` extra
- **THEN** every CLI command works and `aivony ui` reports the missing extra with an install hint

#### Scenario: UI action

- **WHEN** the user starts a run from the UI
- **THEN** the request goes through `ReviewService` and produces the same artifacts as the CLI

#### Scenario: No store import

- **WHEN** the UI package is inspected
- **THEN** it imports no store or pipeline module

### Requirement: The server is local-only

`aivony ui` SHALL bind to `127.0.0.1` by default, choose a free port when `--port 0` is used, and print the URL. It MUST NOT bind to a public interface by default, MUST use a per-session token for state-changing requests, and MUST validate the `Host` header.

#### Scenario: Default start

- **WHEN** the user runs `aivony ui`
- **THEN** the server binds to `127.0.0.1` and prints a local URL

#### Scenario: Random port

- **WHEN** `--port 0` is passed
- **THEN** a free port is chosen and printed

#### Scenario: No public bind

- **WHEN** the UI starts without an explicit host override
- **THEN** it is not reachable from another machine on the network

#### Scenario: Missing token

- **WHEN** a state-changing request has no valid session token
- **THEN** it is rejected

### Requirement: The UI exposes the run lifecycle

The browser UI SHALL provide screens for runs, a new run (folder, mock/real, output directory, manifest, debug), progress, per-paper result, dossier viewer, index/failure view, and read-only settings. It MUST show the same success, partial, and failed states as the CLI and MUST NOT hide a failed paper.

#### Scenario: Start a run

- **WHEN** the user selects a folder and starts a run
- **THEN** the progress screen shows the run state and the per-paper results when they are available

#### Scenario: Partial run

- **WHEN** a paper fails
- **THEN** the failure is visible and the other dossiers remain readable

#### Scenario: Dossier viewer

- **WHEN** the user opens a dossier
- **THEN** the seven sections and their citations are readable

#### Scenario: Index or summary absent

- **WHEN** the run does not yet have a collection index or summary
- **THEN** the screen says it is not available instead of failing

### Requirement: The UI never exposes secrets

The UI SHALL read keys from the environment through the service and MUST NOT display, log, or persist a key. Error views MUST use the problem/cause/fix format without a traceback or full paper text; a debug view may name the local debug artifact paths.

#### Scenario: Missing key

- **WHEN** a required key is absent
- **THEN** the UI shows the variable name and the fix, not a value

#### Scenario: Error view

- **WHEN** a run fails
- **THEN** the UI shows the problem, cause, and fix without a traceback

#### Scenario: Debug paths

- **WHEN** debug is enabled
- **THEN** the UI names the local debug files and does not embed their full content

### Requirement: Dossier rendering is read-only and escaped

The UI SHALL render published dossier Markdown as read-only and MUST escape or sanitize content before displaying it. It MUST NOT edit a dossier, write a finding, or execute paper-supplied content.

#### Scenario: Dossier display

- **WHEN** a dossier contains HTML-like text
- **THEN** it is displayed as text or safely sanitized, not executed

#### Scenario: No edit

- **WHEN** the user views a dossier
- **THEN** no file is modified

#### Scenario: Malicious content

- **WHEN** a paper or model output contains a script tag
- **THEN** the UI does not execute it

### Requirement: The UI degrades gracefully as features land

The browser UI SHALL treat collection artifacts, checks, cost, vision, and resume as optional data. When a feature is not present in the run, the UI MUST show an explicit “not available” state and MUST NOT fabricate a value.

#### Scenario: Cost unavailable

- **WHEN** the run has no cost data
- **THEN** the UI shows cost unavailable, not zero

#### Scenario: Checks absent

- **WHEN** the data/code section has no executed checks
- **THEN** the UI shows the recorded status and does not invent a result

#### Scenario: Collection summary absent

- **WHEN** the run has no collection summary
- **THEN** the UI shows a not-available message and keeps the dossiers readable

### Requirement: The UI is testable without a browser

The UI logic SHALL be testable with a fake service and a temporary run directory. A browser smoke test MAY run when the extra is installed, but the offline CI MUST pass without it.

#### Scenario: Fake service

- **WHEN** the UI tests start a run with a fake service
- **THEN** the screens render the returned papers and dossier paths

#### Scenario: Missing extra

- **WHEN** the extra is not installed
- **THEN** the offline suite still passes and `aivony ui` exits 2

#### Scenario: Browser smoke

- **WHEN** the extra is installed
- **THEN** the local URL loads and the run list renders
