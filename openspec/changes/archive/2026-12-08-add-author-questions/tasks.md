# Tasks

- [x] 1.1 Extend `synthesize` to derive one question per `missing_information` gap, deduplicated by gap id, with gap/claim/span basis refs and `metadata.synthesis.questions_added`; verify the expected mock is unchanged.
- [x] 1.2 Add tests for a gap without a question, an existing question, a second pass, and a gap with no claim change; verify the synthesized record is lint-clean.
- [x] 1.3 Document the behavior in `README.md`.
- [x] 1.4 Run `uv run pytest -q`, `uv run ruff check .`, `uv run pyright`, and `uv run openspec validate add-author-questions --strict`; verify all pass.
- [x] 1.5 Archive the change and sync the `policy-synthesis` main spec.
