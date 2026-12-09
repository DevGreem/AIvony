# Tasks

## 1. Package and command

- [ ] 1.1 Add the optional `ui` extra with a pinned `nicegui` and the `ui` package skeleton; verify the core install is unchanged and `pip install -e ".[ui]"` succeeds.
- [ ] 1.2 Add `aivony ui --port 0 --no-open --host` with the missing-extra exit 2 and URL printing; verify every other CLI command still works without the extra.

## 2. Local server security

- [ ] 2.1 Bind to `127.0.0.1`, choose a free port, and print the URL; verify no public bind by default.
- [ ] 2.2 Add the per-session token and `Host` validation for state-changing requests; verify a request without the token is rejected.
- [ ] 2.3 Add a browser smoke test for the local URL that runs only when the extra is installed; verify the offline suite passes without it.

## 3. View models and fake service

- [ ] 3.1 Implement `ui/state.py` from `RunResult`, `PaperResult`, and the published artifacts; verify it imports no store or pipeline module.
- [ ] 3.2 Implement a fake service for tests; verify a complete run, a partial run, and a failed paper render correctly.

## 4. Screens

- [ ] 4.1 Implement runs, new run (folder, mock/real, out, manifest, debug), and progress; verify a start-to-result flow with the fake service.
- [ ] 4.2 Implement the dossier viewer with escaped Markdown and a collapsible JSON view; verify a script tag is not executed.
- [ ] 4.3 Implement the index/failure view and read-only settings; verify missing index/summary/cost/checks show “not available” and not a fabricated value.
- [ ] 4.4 Show the same success, partial, and failed states as the CLI, including the validation path; verify each state.

## 5. Safety, docs, and verification

- [ ] 5.1 Verify no key, full paper text, or traceback appears in the UI or logs; verify a missing-key screen.
- [ ] 5.2 Update `README.md` and `CREDITS.md` with the local UI, optional extra, and local-only security note; verify the documented command.
- [ ] 5.3 Run `uv run pytest -q`, `uv run ruff check .`, `uv run pyright`, and `uv run openspec validate add-browser-ui --strict`; verify all pass.
- [ ] 5.4 Run the browser smoke test with the extra installed; verify the URL loads and the run list renders.

## Workflow follow-up

- Archive the change and sync the `browser-ui` and `cli` main specs.
