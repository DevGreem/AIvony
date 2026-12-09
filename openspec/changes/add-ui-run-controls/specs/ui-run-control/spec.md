# Spec Delta

## Purpose

Lets the user stop a running review, keeps the live run page readable while it
updates (no scroll reset), and keeps long text inside the viewport.

## ADDED Requirements

### Requirement: The user can stop a running review

`ReviewService.start` SHALL accept an optional cooperative cancel token and
check it before each paper and before each model call. The run page SHALL show a
**Stop run** button while the run is in progress. Setting the token MUST prevent
any new model call and MUST end the run as a partial run; an in-flight call MAY
finish.

#### Scenario: Stop before the first call

- **WHEN** the user clicks Stop run before the first model call
- **THEN** no model call starts and the run ends as stopped by the user

#### Scenario: Stop during a call

- **WHEN** the user clicks Stop run while a model call is in flight
- **THEN** that call may finish and no later call starts

#### Scenario: Button state

- **WHEN** the user clicks Stop run
- **THEN** the button is disabled and the page says it is stopping after the
  current model call

### Requirement: A stopped run is an honest partial run

A stopped run SHALL keep the dossiers already published, mark every unprocessed
paper `not_reviewed`, publish the partial index and collection artifacts, record
`stop_reason = "stopped_by_user"`, release the run lock, and return exit code 3.
It MUST NOT report a processed paper as complete and MUST NOT leave the lock held.

#### Scenario: Processed papers

- **WHEN** the run stops after two papers
- **THEN** their dossiers remain and the remaining papers are `not_reviewed`

#### Scenario: Cleanup

- **WHEN** the run stops
- **THEN** the run lock is released and the database and debug log are closed

#### Scenario: Exit code

- **WHEN** a stopped run returns
- **THEN** the exit code is 3 and the stop reason is `stopped_by_user`

### Requirement: Live updates preserve the page and the scroll position

The run page SHALL build its frame once and append only new live reasoning
events. It MUST NOT clear or rebuild the whole page on each poll, MUST NOT
duplicate an event, and MUST render the final view once when the run ends. The
live container MUST be a bounded vertical scroll area.

#### Scenario: New event

- **WHEN** a new live event arrives
- **THEN** it is appended to the live container and the existing elements remain

#### Scenario: No reset

- **WHEN** the page polls with no new event
- **THEN** the page does not reset its scroll position

#### Scenario: Final view

- **WHEN** the run ends
- **THEN** the final view is rendered once and the live container is hidden

### Requirement: Long text stays inside the viewport

Reasoning, live events, code, errors, and paths SHALL wrap inside the viewport
with `white-space: pre-wrap`, `overflow-wrap: anywhere`, and `max-width: 100%`.
Markdown tables MUST keep their own horizontal scroll instead of widening the
page.

#### Scenario: Long reasoning line

- **WHEN** a reasoning line is longer than the viewport
- **THEN** it wraps and the page does not gain a horizontal scrollbar

#### Scenario: Table

- **WHEN** a dossier table is wider than the viewport
- **THEN** the table scrolls inside its container and the page stays within the
  viewport

### Requirement: The UI remains service-only

The stop control SHALL use a `CancelToken` from `aivony.types`; the UI package
MUST NOT import the service, store, parser, reviewer, or validator module.

#### Scenario: Import boundary

- **WHEN** the UI package is imported
- **THEN** no service or pipeline module is imported

#### Scenario: Missing token

- **WHEN** the service is called without a cancel token
- **THEN** the run works exactly as before
