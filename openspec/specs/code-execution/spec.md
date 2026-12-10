# code-execution Specification

## Purpose
Runs a paper's supplied code only when the user explicitly consents, inside a bounded sandbox, and records the execution and every resulting check with enough provenance for a judge to audit it.

## Requirements

### Requirement: Execution is opt-in and recorded

Code execution SHALL be disabled by default. `aivony review` MUST accept `--allow-exec` and `--no-exec`; the effective choice MUST be recorded in the run manifest and the dossier. When execution is disabled, `run_code` MUST NOT be registered and no subprocess may run. The CLI MUST report the consent and the isolation tier.

#### Scenario: Default run

- **WHEN** the user runs `review` without an execution flag
- **THEN** no subprocess runs and code-dependent claims record `execution_disabled`

#### Scenario: Explicit consent

- **WHEN** the user passes `--allow-exec`
- **THEN** the manifest records consent and code checks may run inside the sandbox

#### Scenario: Explicit refusal

- **WHEN** the user passes `--no-exec`
- **THEN** the run records the refusal and no subprocess runs

### Requirement: The sandbox is bounded

Every execution SHALL run in a temporary directory with a timeout, a size cap, and an environment allowlist that excludes API keys and credentials. Network access MUST be off by default. When Docker is available, the run SHALL use a container with `--network=none`; otherwise it SHALL use the process tier and disclose that the tier is not a security boundary.

#### Scenario: Timeout

- **WHEN** a script exceeds the timeout
- **THEN** it is terminated and the result is `failed` with reason `timeout`

#### Scenario: Environment allowlist

- **WHEN** a script inspects its environment
- **THEN** no API key or credential variable is present

#### Scenario: Process fallback

- **WHEN** Docker is not available and execution is enabled
- **THEN** the process tier runs and the dossier states that isolation is not a security boundary

#### Scenario: Size cap

- **WHEN** a script writes more than the size cap
- **THEN** it is stopped and the result records `size_cap`

### Requirement: The tool set is closed

The inspector SHALL receive only `read_data_slice`, `fetch_resource` when the resolver is enabled, and `run_code` when consent is granted. It MUST NOT receive a shell, an arbitrary path, a network client, or the quarantine store. Tool calls and results MUST be capped at 12 calls, 120 seconds, 100 MB, and two checks per paper.

#### Scenario: Unregistered tool

- **WHEN** the model asks for a tool outside the set
- **THEN** the request is rejected and the loop continues

#### Scenario: Tool cap

- **WHEN** the inspector reaches the call or time cap
- **THEN** the loop stops and the partial results are recorded

#### Scenario: Quarantine access

- **WHEN** a tool request names a quarantined file or span
- **THEN** the request is refused and the result records the refusal

### Requirement: Execution results carry provenance

Every execution record SHALL include the isolation tier, exit code, duration, input and output hashes, and failure class. A `CheckResult` produced from an execution MUST carry a locator, tier, source kind, and basis code before it can change a verdict. Output that is not cited MUST NOT be rendered as a scientific finding.

#### Scenario: Successful execution

- **WHEN** a script exits zero and produces a checkable value
- **THEN** the check result records the locator and the execution record records the exit code and duration

#### Scenario: Non-zero exit

- **WHEN** a script exits non-zero
- **THEN** the result is `failed` with the exit code and no verdict is upgraded

#### Scenario: Uncited output

- **WHEN** a script prints a value that no check cites
- **THEN** the value is not used as evidence

### Requirement: Tool support is checked before spend

The inspector role's provider MUST declare `supports_tools` when the inspector loop is going to run. A provider that lacks tool support MUST fail at preflight or fall back to deterministic checks before the first inspector call; it MUST NOT fail halfway through the paper.

#### Scenario: Provider supports tools

- **WHEN** the inspector role resolves to a provider with `supports_tools`
- **THEN** the loop may start

#### Scenario: Provider lacks tools

- **WHEN** the inspector role resolves to a provider without `supports_tools`
- **THEN** preflight reports the limitation and the run uses deterministic checks or stops before spend

### Requirement: Execution failures are visible and honest

Execution failures SHALL be recorded with a stable failure class (`timeout`, `exit_nonzero`, `size_cap`, `network_denied`, `missing_input`, `unsupported`, `sandbox_error`) and SHALL NOT be presented as a scientific conclusion. A claim that depends on a failed execution MUST be `Cannot be assessed` with that failure class.

#### Scenario: Missing input

- **WHEN** a script needs a file that is not visible
- **THEN** the result is `failed` with `missing_input` and the claim is not assessed

#### Scenario: Sandbox error

- **WHEN** the sandbox cannot start
- **THEN** the run records `sandbox_error`, continues other papers, and does not claim a check

#### Scenario: Failure is not a contradiction

- **WHEN** an execution fails
- **THEN** the claim is not marked `Contradicted` solely because the script failed
