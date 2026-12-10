# Spec Delta

## ADDED Requirements

### Requirement: The browser UI command

`aivony ui [--port 0] [--no-open] [--host 127.0.0.1]` SHALL start the local browser UI when the `ui` extra is installed. It MUST print the URL, MUST bind to localhost by default, and MUST exit 2 with an install hint when the extra is missing. It MUST NOT change any other command.

#### Scenario: Extra installed

- **WHEN** the extra is installed and the user runs `aivony ui --port 0 --no-open`
- **THEN** the server starts and prints a localhost URL

#### Scenario: Extra missing

- **WHEN** the extra is not installed
- **THEN** the command exits 2 with the install hint

#### Scenario: No open

- **WHEN** `--no-open` is passed
- **THEN** the server starts and the browser is not opened

#### Scenario: Other commands

- **WHEN** the UI extra is missing
- **THEN** `doctor`, `plan`, `review`, and the other commands still work
