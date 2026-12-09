# Design

## Context

The policy already defines `independent_data` as a public dataset, cohort, or code record cited by the paper and fetched through the resolver. The `resolve` package and the `fetches`/`resources` tables do not exist. The review prompt currently receives visible spans, data previews, and a plan; it has no catalog.

See `proposal.md` for motivation and `docs/design/aivony.md` §7, §10, and the “Manifest mapping” section. Rules 5a and 5b in `docs/competition/rules.md` are the source of truth for what may be fetched.

## Goals / Non-Goals

**Goals:**

- Turn a cited, public, independent resource into a traceable evidence source.
- Keep the resolver opt-in, allowlisted, depth-one, and auditable.
- Never use a commentary, correction, retraction, peer review, or re-analysis.
- Keep the reviewer's view to a catalog and bounded slices.

**Non-Goals:**

- Searching the web or discovering resources the paper does not name.
- Fetching a cited paper's own PDF or a second paper.
- Authenticating to controlled access.
- Reproducing an entire external analysis; only a bounded check.
- Making `independent_data` available when the resource is not genuinely independent.

## Decisions

### D1. Identifiers come from the visible manifest

The extractor scans visible spans for URLs, DOIs, and accessions (GEO, SRA, ArrayExpress, Synapse, Zenodo, GitHub, DataCite). It ignores the README and any quarantined span. The classifier's resource scope and the extractor's list are intersected; a resource outside the scope is not fetched even if a URL appears in the text.

### D2. Allowlist plus deny-overrides

The allowlist is a host and scheme list; the deny-overrides are resource types. A DOI is resolved through Crossref/DataCite metadata first; if the metadata says journal article, commentary, correction, retraction, or re-analysis, the resource is forbidden. A GitHub repository is code; a Zenodo record is a dataset or code. Unknown types are `forbidden_type` unless the catalog can prove a dataset/code/record type. This mirrors the quarantine deny-overrides: the classifier may narrow, never widen.

### D3. Depth one and a bounded cache

Each in-scope identifier is resolved once. A fetch has a timeout, a size cap, a content-type check, and a maximum of one redirect to an allowlisted host. The response is hashed and cached under `<data_root>/cache/resources/<sha256>`. A link inside the fetched content is not followed. This prevents citation chasing and rule 5b violations.

### D4. The catalog is deterministic and conservative

`resolve/catalog.py` builds a card from the resource's own metadata and a bounded sample: title, provider, accessions, table names, column headers, sample sizes, license, access status, and a short description. Every field is either present in the resource or marked unknown; the card never guesses. The reviewer sees the card and may request a bounded slice through the `fetch_resource` tool.

### D5. Independence is checked before `Verified`

A resource is `independent_data` only when it is public, accessible, in scope, and not authored by the paper's authors and not a supplement/transcription of the paper. Authorship is compared from DOI/Zenodo metadata when available; if it cannot be established, the card records `independence_unknown` and the resource cannot by itself support a `Verified` verdict. This is conservative, but it avoids treating the authors' own repository as independent evidence. The claim can still be `Cannot be assessed` with `inference_standard_not_met` or use a lower tier.

### D6. Every fetch is auditable

`fetches` stores one row per attempt: URL, resolved DOI, resource type, license, size, access status, HTTP status, hash, failure class, and timestamp. `resources` stores the card. Neither contains an API key or the full paper text. The run log and debug log name the resolver toggle and failures. A failed fetch never becomes an evidence ref.

### D7. Resolution is off by default

The competition does not require network access for every review, and a judge may run offline. `--resolve` enables the stage; the manifest records it. With it off, the prompt omits the catalog and the policy reports `independent_data` as unavailable, so the dossier is honest rather than pretending the tier was checked.

## Risks / Trade-offs

| Risk | Mitigation |
| --- | --- |
| Fetching a commentary or re-analysis violates rule 5b. | Deny-overrides on the resolved type; no search; no recursive links. |
| A resource is the authors' own data and is not independent. | Authorship check; `independence_unknown` blocks `Verified`. |
| Network is slow or unavailable. | Opt-in, timeout, size cap, cache, failure class, and a clear `Cannot be assessed`. |
| A fetched file contains a malicious payload. | No execution; bounded read only; code execution is a separate consent-gated capability. |
| License or redistribution violation. | Fetch for local review only; store the license and do not publish the content. |
| The catalog invents a column or sample size. | Deterministic extraction; unknown fields are marked; the reviewer sees the source hash. |

## Migration Plan

Add the `fetches` and `resources` tables and the cache directory; no existing table changes. Existing runs with resolution off remain valid. Rollback removes the resolver stage and leaves the tables unused.

## Open Questions

- The exact accession patterns for every repository. The first version can support the common ones and record `unknown_identifier` for the rest; this does not change the contract.
