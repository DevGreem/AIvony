# Spec Delta

## Purpose

Lets a user view, edit, validate, save, import, export, and reset the local
configuration from the browser UI, without editing TOML by hand or storing a
secret, while keeping the UI a service-only shell.

## ADDED Requirements

### Requirement: The Settings screen is editable

The browser UI SHALL provide a Settings screen that edits the effective
configuration document. The screen MUST show the resolved configuration path,
an editable TOML view, and a read-only summary of the effective providers,
roles, caps, budget, roots, and toggles. It MUST keep every other screen
unchanged.

#### Scenario: Open Settings

- **WHEN** the user opens the Settings screen
- **THEN** the screen shows the resolved path and the current document

#### Scenario: Edit and save

- **WHEN** the user edits the document and saves a valid configuration
- **THEN** the file is written and the summary shows the new values

#### Scenario: Invalid edit

- **WHEN** the document is invalid TOML or fails validation
- **THEN** the screen shows problem, cause, and fix and the file is unchanged

### Requirement: The Settings screen provides a structured form

The Settings screen SHALL provide a structured form as the primary editor and
the TOML view as an advanced editor over the same document. The form MUST cover
the root fields, providers (add/remove), roles (provider and model), caps,
budget, and toggles. A form save MUST validate and write the same atomic file,
preserve unknown keys, and be visible in both views.

#### Scenario: Add a provider

- **WHEN** the user adds a provider card, fills its id, base URL, and
  `api_key_env`, and saves
- **THEN** the document contains a new `[[providers]]` entry

#### Scenario: Remove a provider

- **WHEN** the user removes a provider card and saves
- **THEN** the provider entry is gone and any role still referencing it is
  reported as an invalid configuration

#### Scenario: Role combobox

- **WHEN** the user selects a provider for a role and saves
- **THEN** `roles.<role>.provider_id` is that provider ID

#### Scenario: Caps and budget

- **WHEN** the user changes a numeric cap or budget field and saves
- **THEN** the new value is written to `[caps]` or `[budget]`

#### Scenario: Invalid form value

- **WHEN** a cap is zero or a required provider field is empty
- **THEN** the save fails with problem, cause, and fix and the file is unchanged

#### Scenario: Advanced view

- **WHEN** the user switches to the TOML view
- **THEN** it shows the same document and a save there is reflected in the form

### Requirement: The configuration path is fixed and private

The screen SHALL read and write only the path resolved by the CLI precedence:
an explicit argument when one is provided, then `AIVONY_CONFIG`, then
`~/.aivony/config.toml`. It MUST NOT accept an arbitrary filesystem path from
the browser. The parent directory MUST be created with mode `0700` and the file
and any backup with mode `0600`.

#### Scenario: Environment path

- **WHEN** `AIVONY_CONFIG` names a file
- **THEN** the screen reads and writes that file

#### Scenario: Default path

- **WHEN** no path is configured
- **THEN** the screen uses `~/.aivony/config.toml`

#### Scenario: Private file

- **WHEN** the screen writes the configuration
- **THEN** the file mode is `0600` and the parent is `0700`

### Requirement: Writes are validated and atomic

Save and import SHALL parse and validate the document with the same loader and
validator the CLI uses before writing. A write MUST use a temporary sibling and
an atomic replace, and a failed parse or write MUST leave the previous file
unchanged. Import MUST validate the uploaded content before it can replace the
file.

#### Scenario: Valid save

- **WHEN** the document is valid
- **THEN** the new file replaces the old one atomically

#### Scenario: Invalid save

- **WHEN** the document is invalid
- **THEN** the old file is unchanged and the error is shown

#### Scenario: Import

- **WHEN** the user imports a TOML file
- **THEN** it is validated and, only if valid, saved

### Requirement: Export and reset are explicit

Export SHALL produce a canonical TOML document of the effective configuration
and MUST NOT read the environment. Reset SHALL require confirmation, copy the
current file to a timestamped sibling backup, and restore the shipped
`config.example.toml`; when the example is absent it MUST write the default
configuration. A non-destructive "Load example" action MAY fill the editor
without writing.

#### Scenario: Export

- **WHEN** the user exports
- **THEN** the downloaded document is canonical TOML and contains no key value

#### Scenario: Reset

- **WHEN** the user confirms reset
- **THEN** the previous file is backed up and the shipped example becomes active

#### Scenario: Reset fallback

- **WHEN** the shipped example is missing
- **THEN** reset writes the default configuration

### Requirement: No secret is exposed

The Settings screen, its exports, its errors, and its tests MUST NOT display,
log, persist, or download a key value. Providers expose only their
`api_key_env` variable name. The screen MUST use problem/cause/fix errors
without a traceback or paper body.

#### Scenario: Provider card

- **WHEN** a provider is shown
- **THEN** only the environment-variable name is visible, not its value

#### Scenario: Export

- **WHEN** the configuration is exported
- **THEN** no key value appears in the document

### Requirement: The next run uses the saved configuration

`aivony ui` SHALL load the effective configuration for each new run instead of
closing over the configuration loaded at server start. After a save, import, or
reset, the next run MUST use the new values without restarting the server.

#### Scenario: Save then run

- **WHEN** the user saves a new provider or cap and starts a run
- **THEN** the service is constructed with the saved configuration

#### Scenario: No restart

- **WHEN** the settings change
- **THEN** the server keeps serving and the next run uses the new file

### Requirement: The UI remains service-only

The Settings screen SHALL receive the configuration backend through an injected
`ConfigStore` protocol. The UI package MUST NOT import the store, parser,
reviewer, validator, or service module.

#### Scenario: Import boundary

- **WHEN** the UI package is imported
- **THEN** no service, store, parser, reviewer, or validator module is imported

#### Scenario: Missing backend

- **WHEN** the UI runs without a configuration backend
- **THEN** the Settings screen shows an unavailable state and the other screens
  keep working
