# Spec Delta

## ADDED Requirements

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
