# Design

## Context

The pipeline has no execution path today: `RunManifest.execution_consent` is hardcoded to `disabled`, `inspect` does not exist, and the reviewer records `execution_disabled` for code claims. `IsolationTier`, `CheckStatus`, `CheckResult`, and the `executions` table are already named in the design and types but the table is not created.

See `proposal.md` for motivation and `docs/design/aivony.md` §5, §12, and §13 for the security contract.

## Goals / Non-Goals

**Goals:**

- Make code execution possible with explicit consent and an auditable record.
- Keep the blast radius bounded: no keys, no network by default, no arbitrary paths.
- Reuse the existing check/evidence contract so a code result is as traceable as a data result.
- Keep the deterministic path working when Docker, a runtime, or tool support is absent.

**Non-Goals:**

- Installing packages, resolving environments, or reproducing a full computational environment.
- Running arbitrary commands outside the paper's visible code files.
- Guaranteeing that the process tier is a security boundary.
- Network fetches; that is `add-resource-resolver`.
- Running code by default or without the user seeing the disclosure.

## Decisions

### D1. Consent is explicit and recorded three ways

`--allow-exec` / `--no-exec` set `execution_consent` in `RunManifest`; the service passes it to the inspector; the dossier's data/code section reports it. The default is `disabled` (equivalent to `--no-exec`). The CLI prints the consent and isolation tier in text and JSON. This makes the judge's decision visible in the artifact, not only in a flag.

Alternative considered: ask interactively on a TTY. Rejected as the default because a judge may run headless CI; the design's interactive consent can be added later without changing the contract.

### D2. Docker is preferred, the process tier is disclosed

The sandbox tries Docker first with a minimal image, a read-only input mount, a writable temp directory, `--network=none`, a CPU/memory/time limit, and a size cap. If Docker is unavailable, it uses a process in a temporary directory with a timeout, an environment allowlist, and a working-directory jail; the dossier and README state that this tier is **not** a security boundary. This matches the design's honest disclosure instead of pretending the process is a container.

The environment allowlist starts from an empty mapping plus `PATH`, `LANG`, and the temporary directory; it never forwards `AIVONY_*_KEY`, `HOME` secrets, or cloud credentials. Network is off by default in both tiers; the process tier's network restriction is best-effort and disclosed.

### D3. The tool loop is closed and capped

`inspect/tools.py` exposes typed tools:

- `read_data_slice(file, sheet, start_row, end_row, columns)` — bounded and visible-only;
- `fetch_resource(resource_id)` — only when the resolver is enabled;
- `run_code(file, args)` — only when consent is granted.

The loop uses the `inspector` role, caps at 12 calls, 120 seconds, 100 MB, and two checks per paper, and records every request/result. It never receives a path outside the paper folder, the quarantine store, or a shell. A request for an unknown tool is a normal tool error; the loop continues.

### D4. A code result is just another check

The inspector returns `CheckResult` records with a `file_line` locator, the file's tier, `source_kind=file`, and a `basis_code`. `apply_checks` is the same function used by deterministic checks: it resolves the locator to a stored span, rejects missing/quarantined evidence, records the prior verdict, and marks confidence stale when a main verdict changes. This prevents a second, weaker evidence path.

### D5. Execution records are append-only and redacted

Add an `executions` table keyed by `execution_id` with the run, paper, command, isolation tier, exit code, duration, input/output hashes, failure class, and a redacted output summary. Full stdout/stderr is not stored by default; a short bounded excerpt may be kept only when it is cited by a check. Keys are never passed in, so there is nothing to redact in the environment; any accidental key-like string in output is redacted by the logger.

### D6. Failure taxonomy is stable

`timeout`, `exit_nonzero`, `size_cap`, `network_denied`, `missing_input`, `unsupported`, and `sandbox_error` are the only failure classes. A failure makes the dependent claim `Cannot be assessed` with that class; it never becomes `Contradicted`. The run continues with the other papers and records `execution_failed` in the event log.

### D7. No tool support means a deterministic fallback

If the inspector provider lacks `supports_tools`, preflight reports it and the service uses the deterministic checks from `add-deterministic-data-checks` or records `execution_disabled`/`no_template`; it never starts a half-working loop. This is checked before any inspector token is spent.

## Risks / Trade-offs

| Risk | Mitigation |
| --- | --- |
| Running untrusted code is remote code execution. | Opt-in, Docker `--network=none`, temp dir, timeout, size cap, no keys, and explicit disclosure that the process tier is not a boundary. |
| A script exfiltrates paper text over the network. | Network off by default in Docker; process tier is disclosed and can be refused by the user. |
| A script exhausts CPU, memory, or disk. | Timeout, size cap, and container limits; the process tier is best-effort. |
| The model calls a tool with a bad path. | Paths are resolved against the visible manifest; anything else is refused. |
| Docker is absent on the judge's machine. | Process fallback with disclosure; the run does not fail solely because Docker is missing. |
| A code result is treated as stronger evidence than it is. | The same tier/matrix/locator rules as data checks; a vision-only or transcription-only result cannot be sole support. |

## Migration Plan

Add the `executions` table and repository methods; bump `user_version`. The consent field already exists, so no data migration is needed. Existing runs with `disabled` remain valid. Rollback removes the inspector wiring and leaves the deterministic path.

## Open Questions

- Which Python/R runtime versions should the Docker image pin? The design names no version; the implementation should use a small documented image and let the process tier use the interpreter already installed. This can be decided during implementation without changing the specs.
