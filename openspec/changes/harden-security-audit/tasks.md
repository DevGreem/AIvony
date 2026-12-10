# Tasks

## 1. Quarantine integrity

- [x] 1.1 Broaden the filename and header denylist for
  `Author/Publisher/Editorial Correction`, `Correction Notice`,
  `Retraction Note`, `authors/editors have retracted`, `retracted
  article/paper/study`, and filenames with a year glued to the word; add cases
  to `tests/test_classify.py` (commit `b2ca05d`).
- [x] 1.2 Require a whole body of at least 80 characters before registering a
  quarantine fragment with the gateway guard; cover a short cell and a long
  body in `tests/test_quarantine.py`.
- [x] 1.3 Filter tables and figures in `too-long summarize` by the visible
  spans; cover a caption from a non-visible page in
  `tests/test_resilience.py`.
- [x] 1.4 Exclude a visible page span when it contains a quarantined or held
  child span, record the exclusion, and restore it when the child is released;
  cover the prohibited, held, release, and guard-regression cases
  (commit `96b44e8`).

## 2. Ingestion and release

- [x] 2.1 Skip symlinked paper directories and files during ingestion, record a
  warning, and do not hash or read the target; cover a file symlink and a
  directory symlink in `tests/test_ingest.py`.
- [x] 2.2 Normalize `release-held --held` on a record with `span_id` to a span
  release; cover the span release and keep the page release case
  (`tests/test_quarantine.py`).

## 3. UI and budget

- [x] 3.1 Compare UI tokens as UTF-8 bytes in the cookie, header, and query
  paths; a non-ASCII token returns 403, not 500; cover all three in
  `tests/test_ui_security.py`.
- [x] 3.2 Reject a non-finite `budget_usd` (`nan`, `inf`, `-inf`) before any
  model call; cover the preflight exit in `tests/test_resilience.py`.

## 4. Residual findings

- [ ] 4.1 SEC-006: verify input hashes and the original output directory in
  `release-held`, and apply the git-root guard to `--run`. This needs a design
  decision and a separate change; leave it documented in the README.
- [ ] 4.2 SEC-009: install from `uv.lock` in CI and pin the actions by SHA.
  This needs a CI change; leave it documented.

## 5. Verification

- [x] 5.1 `uv run pytest -q`, `uv run ruff check .`, `uv run pyright`, and
  `uv run openspec validate --all --strict` pass on the hardened branch.
- [x] 5.2 A mock review still publishes the same dossier; a quarantined page
  with a table cell no longer blocks a legitimate request; paper 01 has no
  visible container for a quarantined body (`leaks: []`).
- [x] 5.3 No key, competition data, or full paper body was added to the
  repository by the fixes or their tests.
