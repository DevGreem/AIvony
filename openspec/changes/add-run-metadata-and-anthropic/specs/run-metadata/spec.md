# Spec Delta

## ADDED Requirements

### Requirement: A run name is an optional user-chosen label

`aivony review` SHALL accept an optional `--name <text>` and store it as the
run's human label. The name MUST be a label, never the run ID, a path, or a
lookup key. It MUST be persisted in the manifest, the database, the run log, the
history entry, and the run result, and emitted as `name` in `--json` (string or
null).

#### Scenario: Named run

- **WHEN** the user runs `aivony review <folder> --name "baseline no vision"`
- **THEN** the manifest, database, run log, history entry, and JSON output carry
  `baseline no vision`

#### Scenario: Duplicate names

- **WHEN** two runs are started with the same name
- **THEN** each keeps its own generated run ID and output directory

### Requirement: The run name is validated and stored verbatim

The name SHALL be trimmed; an empty or whitespace-only value MUST be stored as
absent. A value longer than 80 Unicode characters or containing a line break or
a C0 control character MUST be rejected before the run starts. The remaining
text MUST be stored as the user wrote it, without slugging, transliteration, or
case folding.

#### Scenario: Whitespace

- **WHEN** `--name "  baseline  "` is passed
- **THEN** the stored name is `baseline`

#### Scenario: Empty name

- **WHEN** `--name` is omitted or given only whitespace
- **THEN** no name is stored and every consumer treats it as absent

#### Scenario: Invalid name

- **WHEN** the name exceeds 80 characters or contains a line break
- **THEN** the run stops before the first model call with an actionable message

### Requirement: A run name never changes identity or paths

The run ID SHALL remain the directory name, the database key, and the only
lookup key. The name MUST NOT allocate a directory, resolve a run, or resume one.
When no name exists, every consumer MUST show the run ID, never an empty string.

#### Scenario: Display fallback

- **WHEN** a run has no name
- **THEN** the CLI, the UI, and the run log show its run ID

### Requirement: Per-paper elapsed time is derived from stored timestamps

A paper's duration SHALL be the non-negative difference between its persisted
ISO-8601 `started_at` and `ended_at`. It MUST be `None` when either timestamp is
missing, incomplete, or unparseable.

#### Scenario: Finished paper

- **WHEN** a paper has both timestamps
- **THEN** its duration is the non-negative difference

#### Scenario: Missing end time

- **WHEN** a paper has no `ended_at`
- **THEN** every consumer shows the duration as unavailable

### Requirement: The CLI and JSON report per-paper and total elapsed time

The default `aivony review` output SHALL print a duration on each paper line and
a `run time:` line for the whole run. `--json` SHALL include `elapsed_ms` on each
paper and at the top level. The run log SHALL keep `RunLogPaper.elapsed_ms`, and
the UI run page SHALL show the total and per-paper durations. An unavailable
value MUST be printed as `unavailable` and emitted as `null`, never zero.

#### Scenario: Text output

- **WHEN** a run finishes with measured timestamps
- **THEN** each paper line includes its duration and a `run time:` line shows the
  total

#### Scenario: Unavailable duration

- **WHEN** a paper has no end timestamp
- **THEN** its line and JSON entry report the duration as unavailable/null

### Requirement: Elapsed time is rendered in a human format

A measured duration SHALL be rendered as milliseconds below one second, as
seconds with one decimal below one minute, and as minutes plus zero-padded
seconds at or above one minute.

#### Scenario: Sub-second

- **WHEN** the duration is 842 milliseconds
- **THEN** the text shows `842 ms`

#### Scenario: Seconds and minutes

- **WHEN** the duration is 12.3 seconds or 62 seconds
- **THEN** the text shows `12.3 s` or `1m 02s` respectively

### Requirement: Legacy runs keep working

An existing run database SHALL migrate by adding a nullable name column without
rewriting rows. A run log without `name` or timing fields MUST parse with absent
values, and a dossier-only run MUST remain listable and openable.

#### Scenario: Old database

- **WHEN** a version-6 run database is opened
- **THEN** it migrates to version 7 and its run reads with no name

#### Scenario: Old run log

- **WHEN** a published run log has no `name` or `elapsed_ms`
- **THEN** history lists the run ID and shows the duration as `unavailable`
