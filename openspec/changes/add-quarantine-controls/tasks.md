# Tasks

## 1. Manifest versions and audit

- [ ] 1.1 Add the `manifest_versions` table and repository methods for the active version, hash, visible IDs, held IDs, reason, actor, and timestamp; verify migration and round-trip.
- [ ] 1.2 Record the initial visible manifest as version 1 for new runs; verify the active version and hash match the current event.

## 2. Release service

- [ ] 2.1 Implement `service/release_held.py` with `--held`/`--span`, re-parse, re-classify, deny-override check, new version, and audit event; verify a held page, an unknown ID, and a prohibited label.
- [ ] 2.2 Re-review only the affected paper with atomic dossier replacement and the prior hash; verify another paper is untouched and a failed re-review keeps the old dossier.
- [ ] 2.3 Verify a refused release changes no manifest or dossier and records the reason.

## 3. Quarantine guard

- [ ] 3.1 Populate `LLMRequest.quarantine_texts` from the run quarantine records for every pipeline request; verify a normal prompt passes and an injected quarantined body is rejected before the network call.
- [ ] 3.2 Verify the refusal record contains no body text and the three canaries still pass.

## 4. CLI and output

- [ ] 4.1 Add `aivony release-held` with text and `--json` output and the 0/2/3/4 exit mapping; verify success, unknown, prohibited, and re-review failure.
- [ ] 4.2 Add the release event to the debug log and the index/dossier metadata; verify the old and new manifest hashes are visible.

## 5. Documentation and verification

- [ ] 5.1 Update `README.md` to remove the “guard is not armed” limitation and document the release command; verify the documented example.
- [ ] 5.2 Add tests for release, deny-overrides, manifest immutability, guard rejection, and concurrency; verify the offline suite.
- [ ] 5.3 Run `uv run pytest -q`, `uv run ruff check .`, `uv run pyright`, and `uv run openspec validate add-quarantine-controls --strict`; verify all pass.

## Workflow follow-up

- Archive the change and sync the `quarantine-controls`, `cli`, and `model-gateway` main specs.
