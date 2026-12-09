# Tasks

## 1. Allowlist and extraction

- [ ] 1.1 Implement `resolve/allowlist.py` with hosts, schemes, resource types, forbidden types, size/time caps, and no-auth; verify each deny-override in unit tests.
- [ ] 1.2 Implement URL/DOI/accession extraction restricted to visible spans and the resource scope; verify README, quarantine, and out-of-scope identifiers are ignored.
- [ ] 1.3 Add the `--resolve`/`--no-resolve` toggle and manifest/CLI reporting; verify the default-off path makes no request.

## 2. Resolution and fetch

- [ ] 2.1 Implement DOI metadata resolution through Crossref/DataCite and a deterministic resource type; verify article/correction/retraction denial and a dataset/code record.
- [ ] 2.2 Implement the bounded fetch with timeout, size cap, content-type check, one allowlisted redirect, hash, and cache; verify size cap, cache hit, unknown host, and controlled access.
- [ ] 2.3 Add the `fetches` and `resources` tables and repository methods; verify round-trip, failure classes, and no secrets.

## 3. Catalog and review integration

- [ ] 3.1 Implement `resolve/catalog.py` cards with accessions, tables, headers, sample sizes, license, access status, and unknown fields; verify a dataset, a code record, and an incomplete card.
- [ ] 3.2 Include the catalog in the review request only when resolution is on; verify the prompt contains cards but no raw resource body.
- [ ] 3.3 Add the `fetch_resource` tool for in-scope resources with the inspector cap; verify an out-of-scope or quarantined request is refused.

## 4. Independent-data policy

- [ ] 4.1 Add the independence check from metadata and mark `independence_unknown`; verify an independent dataset, the authors' own repository, and an unknown case.
- [ ] 4.2 Allow `independent_data` only for an accessible, independent, in-scope resource with a locator; verify the linter accepts a valid case and rejects a fabricated or controlled one.
- [ ] 4.3 Render the resource status and evidence in the dossier; verify a controlled resource yields `evidence_access_controlled` and a missing one yields `no_evidence`.

## 5. Documentation and tests

- [ ] 5.1 Update `README.md` and `CREDITS.md` with the resolver toggle, allowlist, data-use note, and failure classes; verify the documented commands.
- [ ] 5.2 Add offline fixtures/stubs for Crossref/DataCite and a local allowlisted fetch; verify no test needs the public internet.
- [ ] 5.3 Run `uv run pytest -q`, `uv run ruff check .`, `uv run pyright`, and `uv run openspec validate add-resource-resolver --strict`; verify all pass.

## Workflow follow-up

- Archive the change and sync the `resource-resolver`, `claim-review`, and `cli` main specs.
