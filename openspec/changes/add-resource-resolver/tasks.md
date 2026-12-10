# Tasks

## 1. Allowlist and extraction

- [x] 1.1 Implement `resolve/allowlist.py` with hosts, schemes, resource types, forbidden types, size/time caps, and no-auth; verify each deny-override in unit tests.
  - Evidence: `src/aivony/resolve/allowlist.py`; `tests/test_resolver.py::test_allowlist_refuses_unknown_hosts_schemes_and_credentials`, `test_deny_overrides_win_for_every_forbidden_type`, `test_allowed_types_map_deterministically`.
- [x] 1.2 Implement URL/DOI/accession extraction restricted to visible spans and the resource scope; verify README, quarantine, and out-of-scope identifiers are ignored.
  - Evidence: `src/aivony/resolve/resolver.py:extract_identifiers`/`resource_scope`; `tests/test_resolver.py::test_extraction_uses_only_visible_in_scope_spans`, `test_extraction_intersects_an_explicit_scope`, `test_plan_lists_in_scope_identifiers_from_a_visible_supplement`.
- [x] 1.3 Add the `--resolve`/`--no-resolve` toggle and manifest/CLI reporting; verify the default-off path makes no request.
  - Evidence: `src/aivony/cli/main.py` (`review`/`plan`), `RunManifest.resolve_enabled`, `runs.resolve_enabled`; `tests/test_cli.py::test_review_records_the_resolution_toggle`, `test_review_refuses_conflicting_resolution_flags`; `tests/test_resolver.py::test_service_off_makes_no_resolver_and_records_disabled`.

## 2. Resolution and fetch

- [x] 2.1 Implement DOI metadata resolution through Crossref/DataCite and a deterministic resource type; verify article/correction/retraction denial and a dataset/code record.
  - Evidence: `src/aivony/resolve/resolver.py` (`_resolve_doi`, `_crossref_to_metadata`, `_datacite_to_metadata`); `tests/test_resolver.py::test_doi_dataset_is_fetched_and_cached`, `test_journal_article_is_forbidden`, `test_datacite_is_used_when_crossref_has_no_record`.
- [x] 2.2 Implement the bounded fetch with timeout, size cap, content-type check, one allowlisted redirect, hash, and cache; verify size cap, cache hit, unknown host, and controlled access.
  - Evidence: `src/aivony/resolve/resolver.py:Resolver`; `tests/test_resolver.py::test_size_cap_stops_the_fetch_without_partial_content`, `test_one_allowlisted_redirect_is_followed`, `test_second_redirect_is_refused_as_http_error`, `test_unknown_host_is_never_requested`, `test_controlled_response_becomes_a_controlled_card`, `test_doi_dataset_is_fetched_and_cached`.
- [x] 2.3 Add the `fetches` and `resources` tables and repository methods; verify round-trip, failure classes, and no secrets.
  - Evidence: `src/aivony/store/migrations.py` (`SCHEMA_VERSION` 6), `src/aivony/store/repository.py` (`insert_fetch`/`get_fetches`, `insert_resource`/`get_resources`/`get_resource`); `tests/test_resolver.py::test_fetch_and_resource_round_trip`, `test_schema_migrates_an_old_runs_table_with_resolve_disabled`.

## 3. Catalog and review integration

- [x] 3.1 Implement `resolve/catalog.py` cards with accessions, tables, headers, sample sizes, license, access status, and unknown fields; verify a dataset, a code record, and an incomplete card.
  - Evidence: `src/aivony/resolve/catalog.py`; `tests/test_resolver.py::test_catalog_summary_never_contains_cell_values`, `test_github_api_card_is_code`, `test_incomplete_card_marks_unknown_fields`.
- [x] 3.2 Include the catalog in the review request only when resolution is on; verify the prompt contains cards but no raw resource body.
  - Evidence: `src/aivony/review/prompt.py` (`resource_catalog`), `src/aivony/review/reviewer.py` (`resource_spans`); `tests/test_resolver.py::test_review_prompt_includes_the_catalog_but_not_the_body`, `test_reviewer_prompt_is_unchanged_without_a_catalog`.
- [x] 3.3 Add the `fetch_resource` tool for in-scope resources with the inspector cap; verify an out-of-scope or quarantined request is refused.
  - Evidence: `src/aivony/inspect/tools.py` (`_fetch_resource`, `resource_slices`), `src/aivony/inspect/inspector.py`; `tests/test_resolver.py::test_fetch_tool_never_fetches_and_requires_an_in_scope_slice`, `tests/test_inspector.py::test_fetch_resource_is_a_stub_without_a_resolver`.

## 4. Independent-data policy

- [x] 4.1 Add the independence check from metadata and mark `independence_unknown`; verify an independent dataset, the authors' own repository, and an unknown case.
  - Evidence: `src/aivony/resolve/resolver.py:assess_independence`/`extract_paper_author_surnames`; `tests/test_resolver.py::test_independence_requires_both_author_lists_and_no_overlap`, `test_doi_dataset_is_fetched_and_cached`, `test_github_api_card_is_code`.
- [x] 4.2 Allow `independent_data` only for an accessible, independent, in-scope resource with a locator; verify the linter accepts a valid case and rejects a fabricated or controlled one.
  - Evidence: `src/aivony/validate/rules.py:check_resource_evidence`; `tests/test_resolver.py::test_linter_accepts_a_stored_independent_resource`, `test_linter_rejects_a_controlled_resource_at_independent_data`, `test_linter_rejects_a_fabricated_independent_resource`, `test_full_pipeline_resolves_and_uses_an_independent_dataset`.
- [x] 4.3 Render the resource status and evidence in the dossier; verify a controlled resource yields `evidence_access_controlled` and a missing one yields `no_evidence`.
  - Evidence: `src/aivony/render/markdown.py:_resources_section`; `tests/test_resolver.py::test_render_shows_resource_status_without_the_body`; controlled failures use `access_controlled` and the linter blocks an absent card (`no stored resource`).

## 5. Documentation and tests

- [x] 5.1 Update `README.md` and `CREDITS.md` with the resolver toggle, allowlist, data-use note, and failure classes; verify the documented commands.
  - Evidence: `README.md` "Resource resolver (opt-in)", `CREDITS.md` "External resource providers".
- [x] 5.2 Add offline fixtures/stubs for Crossref/DataCite and a local allowlisted fetch; verify no test needs the public internet.
  - Evidence: `tests/test_resolver.py` uses `httpx.MockTransport` for every Crossref/DataCite/content response; no test creates a real HTTP client with `--resolve`.
- [x] 5.3 Run `uv run pytest -q`, `uv run ruff check .`, `uv run pyright`, and `uv run openspec validate add-resource-resolver --strict`; verify all pass.
  - Evidence: 839 passed, 15 skipped; ruff and pyright clean; OpenSpec change valid.

## Workflow follow-up

- [ ] Archive the change and sync the `resource-resolver`, `claim-review`, and `cli` main specs.
