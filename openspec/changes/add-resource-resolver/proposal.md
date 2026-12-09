# Proposal

## Why

The Review Policy's strongest tier is `independent_data`: a public dataset, cohort, or code record cited by the paper. The current system cannot fetch any cited resource, so that tier is unused and claims that depend on the paper's public data remain unassessable. The competition explicitly allows using public datasets, code, or records the paper cites.

The resolver is a cut-first feature in the design. It stays opt-in and bounded so the core review works without it.

## What Changes

- Add an allowlisted resolver for public resources: GitHub, Zenodo, NCBI, Synapse, DataCite, and Crossref. Allowed types are dataset, code, and record; journal articles, commentaries, corrections, retractions, and re-analyses are forbidden.
- Extract URLs, DOIs, and accessions only from visible paper text and the classifier's resource scope. Fetch depth one; never chase a cited paper or a second link.
- Resolve DOI metadata through Crossref/DataCite, fetch bounded content, and cache it under the data root. No authentication, no API keys, no writes to the source.
- Build a resource catalog card per resource: accessions, table names, headers, sample sizes, license, access status, and a short deterministic description. The reviewer sees the catalog, not the raw content.
- Add the `fetch_resource` inspector tool for an in-scope resource. A fetched dataset can support the `independent_data` tier only when it is genuinely independent and the locator resolves.
- Record every fetch with URL, type, license, size, access status, hash, and failure class. A failed, controlled, or forbidden resource never becomes evidence.
- Add `--resolve` / `--no-resolve`; resolution is **off by default**. With it off, `independent_data` is unavailable and the dossier says so.

## Capabilities

### New Capabilities

- `resource-resolver`: allowlisting, identifier extraction, DOI/accession resolution, bounded fetch, the resource catalog, and the independent-data contract.

### Modified Capabilities

- `claim-review`: the review request may include a resource catalog and a claim may cite an independent-data resource.
- `cli`: `review` accepts `--resolve`/`--no-resolve` and reports the toggle.

## Impact

- `src/aivony/resolve/allowlist.py`, `src/aivony/resolve/resolver.py`, `src/aivony/resolve/catalog.py`, `src/aivony/resolve/__init__.py`.
- `src/aivony/inspect/tools.py` (the `fetch_resource` tool), `src/aivony/service/review_service.py`, `src/aivony/service/preflight.py`, `src/aivony/cli/main.py`.
- `src/aivony/store/migrations.py` (`fetches`, `resources`), `src/aivony/store/repository.py`, `src/aivony/render/markdown.py`, `tests/`, `README.md`, `CREDITS.md`.
- Network access only when enabled; no new Python package is required for the allowlisted HTTP fetch.

## Sequencing

- Priority: P2; optional and cut-first.
- Depends on: none for the catalog; `add-sandboxed-code-execution` for the `fetch_resource` tool if that path is used.
- Blocks: none.
