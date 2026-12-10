# desktop-ui Specification

## Purpose
Opens the local browser UI in an optional native window, adding a desktop feel without duplicating screens or review logic.

## Requirements

### Requirement: The native shell wraps the browser UI

The native window SHALL load the existing browser UI from its local URL and MUST reuse the same app, screens, and view models. It MUST NOT duplicate a screen, a view model, or a business rule, and MUST NOT read the SQLite store or import the pipeline.

#### Scenario: Reuse

- **WHEN** the native window opens
- **THEN** it displays the same screens as `aivony ui`

#### Scenario: No duplicate logic

- **WHEN** the native package is inspected
- **THEN** it contains no screen implementation or pipeline import

#### Scenario: Browser UI absent

- **WHEN** the browser UI extra is not installed
- **THEN** `aivony desktop` reports the missing prerequisite and exits 2

### Requirement: The desktop command opens a native window

`aivony desktop [--port 0] [--no-open]` SHALL start the local browser UI server and open it in a pywebview window when the `desktop` extra and a platform webview are available. It MUST print the local URL and MUST bind to localhost.

#### Scenario: Native window available

- **WHEN** the desktop extra and a platform webview are available
- **THEN** the window opens with the local UI

#### Scenario: No open

- **WHEN** `--no-open` is passed
- **THEN** the server starts and the window is not opened

#### Scenario: Random port

- **WHEN** `--port 0` is passed
- **THEN** a free port is chosen and printed

### Requirement: The native shell falls back to the browser

When pywebview, WebView2, or WebKit is missing, `aivony desktop` SHALL print the local URL and exit 2 with a hint to run `aivony ui`. It MUST NOT fail silently or start a second, degraded UI.

#### Scenario: WebView missing

- **WHEN** the platform webview is unavailable
- **THEN** the command prints the URL and the `aivony ui` hint and exits 2

#### Scenario: Desktop extra missing

- **WHEN** the `desktop` extra is not installed
- **THEN** the command exits 2 with the install hint and the browser UI still works

#### Scenario: No remote URL

- **WHEN** the native window is opened
- **THEN** it loads only the localhost URL, never a remote address

### Requirement: The native shell inherits the local security boundary

The native window SHALL use the browser UI's localhost binding, per-session token, and `Host` validation. It MUST NOT expose the server on a public interface, pass a key to the page, or bypass the browser UI's error format.

#### Scenario: Local bind

- **WHEN** the native window starts
- **THEN** the server is reachable only from localhost

#### Scenario: Token

- **WHEN** a state-changing request comes from the page
- **THEN** it carries the browser UI session token

#### Scenario: No secret

- **WHEN** the window displays an error
- **THEN** it shows no key and no traceback

### Requirement: The native shell is optional and testable

The desktop extra SHALL be optional; the core install, the CLI, and the browser UI MUST work without it. The native shell SHALL be testable with a fake webview object and MUST NOT require a real display in CI.

#### Scenario: Core install

- **WHEN** a user installs without the `desktop` extra
- **THEN** the CLI and the browser UI still work

#### Scenario: Fake webview

- **WHEN** the native tests run with a fake webview
- **THEN** the command starts the server and calls the fake window

#### Scenario: No display

- **WHEN** CI has no display
- **THEN** the native tests pass or skip without failing the core suite
