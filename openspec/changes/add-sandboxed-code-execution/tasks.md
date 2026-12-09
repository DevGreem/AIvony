# Tasks

## 1. Consent and configuration

- [ ] 1.1 Add `--allow-exec`/`--no-exec` and the consent plumbing through `ReviewService`, `RunManifest`, and the CLI text/JSON output; verify default refusal, explicit consent, explicit refusal, and headless use.
- [ ] 1.2 Add the `inspector` role to the example configuration and preflight capability check; verify a tool-capable and a tool-incapable provider.

## 2. Sandbox

- [ ] 2.1 Implement `inspect/sandbox.py` with temp directory, timeout, size cap, environment allowlist, and network-off defaults; verify timeout, size cap, env redaction, and non-zero exit.
- [ ] 2.2 Add Docker detection and `--network=none` execution with the process fallback; verify the isolation tier and disclosure in the result.
- [ ] 2.3 Add the redacted output capture and failure taxonomy; verify no key-like value reaches the log or dossier.

## 3. Inspector loop

- [ ] 3.1 Implement the closed tool schemas and `read_data_slice`, `fetch_resource` (gated), and `run_code` (gated); verify an unknown tool, a path outside the manifest, and a quarantined target.
- [ ] 3.2 Implement the bounded inspector loop with the `inspector` role and the 12-call/120-second/100 MB/two-check caps; verify the caps and idempotence.
- [ ] 3.3 Add the `executions` table and repository methods; verify the migration and an execution record round-trip.

## 4. Checks and dossier

- [ ] 4.1 Convert execution results to `CheckResult` records with a `file_line` locator, tier, source kind, and basis; verify `apply_checks` accepts a valid result and rejects a missing/quarantined locator.
- [ ] 4.2 Render the execution status and isolation tier in the data and code section; verify disabled, failed, and successful cases.
- [ ] 4.3 Add linter rules for execution records and claims; verify a failed execution cannot become `Contradicted` and an uncited output is not evidence.
- [ ] 4.4 Verify the deterministic fallback when the inspector provider lacks tool support.

## 5. Documentation and security review

- [ ] 5.1 Document consent, sandbox tiers, caps, and the process-tier disclaimer in `README.md`; verify the documented commands and flags.
- [ ] 5.2 Add a security test that asserts no `AIVONY_*_KEY` appears in subprocess output, execution records, dossiers, or logs.
- [ ] 5.3 Run `uv run pytest -q`, `uv run ruff check .`, `uv run pyright`, and `uv run openspec validate add-sandboxed-code-execution --strict`; verify all pass.

## Workflow follow-up

- Archive the change and sync the `code-execution`, `cli`, `model-gateway`, and `dossier-output` main specs.
