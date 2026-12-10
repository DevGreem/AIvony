# Submission checklist

Run this before submitting the Kaggle Writeup. Each item is `PASS`, `FAIL`,
`PENDING`, or `BLOCKED`; a pending item is not a pass. Commands assume the
repository root and a shell where the user has exported their own key only if a
real-provider step is being checked.

| # | Requirement | Status | Evidence / command | Remediation if it fails |
| ---: | --- | --- | --- | --- |
| 1 | Repository is public and reachable | **PENDING** | `git remote -v` shows `https://github.com/DevGreem/AIvony.git`; confirm public visibility in the browser while logged out | Make the repository public or update the link in [`WRITEUP.md`](WRITEUP.md) |
| 2 | No key, password, or credential is tracked | **PASS** | `uv run python scripts/check_submission.py`; `uv run python scripts/check_repo_hygiene.py` | Remove the file from the index, rotate the credential if it was pushed, and keep only variable names |
| 3 | No competition data is tracked | **PASS** | `uv run python scripts/check_repo_hygiene.py`; `git ls-files` with the PDF/workbook filters | `git rm --cached` the file; keep the data under the ignored local root |
| 4 | Clean-clone setup works | **PASS** | `git clone <local-repo> /tmp/opencode/aivony-clean && cd /tmp/opencode/aivony-clean && uv sync --extra dev` | Fix the install docs or the lockfile |
| 5 | Offline quickstart works without a key | **PASS** | `uv run aivony doctor --mock`; `uv run aivony review examples/mini_paper --mock --out "$OUT"` | Fix the mock fixture, config, or CLI |
| 6 | Real-provider quickstart is documented | **PASS** | [`README.md`](../README.md) names `AIVONY_<PROVIDER>_KEY`, `doctor`, `plan`, `review`, and the OpenAI-compatible endpoint shape | Add the missing variable or command |
| 7 | Real collection run completed | **BLOCKED** | `AIVONY_API_KEY` absent during packaging; no final five-paper run exists | Restore the key and run the pending command below |
| 8 | Documented failure is real and traceable | **PASS** | [`FAILURE.md`](FAILURE.md): run `df06`, claims `C1`/`C6`, locators `S16`/`S18`/`S4`, `validation.json` lines 6/14, `debug.jsonl` line 11 | Recheck the cited artifacts; do not invent a new failure |
| 9 | Run details report models, time, and cost | **PASS** | [`RUN_DETAILS.md`](RUN_DETAILS.md): provider, models, roles, per-role tokens, paper-01 metrics, collection plan, cost unavailable | Replace the pre-change numbers with the final run when it exists |
| 10 | Quality rubric is explicit | **PASS** | [`QUALITY_RUBRIC.md`](QUALITY_RUBRIC.md): seven criteria, 1–5 descriptors, 4.0 threshold, scoring method | Add the missing descriptor or criterion |
| 11 | Quality score is recorded and labelled | **PASS** | [`QUALITY_SCORE.md`](QUALITY_SCORE.md): 2.57 pre-change, per-criterion table, no prompt iterations | Re-score after the final run; keep the pre-change baseline |
| 12 | Writeup covers the required disclosures | **PASS** | [`WRITEUP.md`](WRITEUP.md): problem, approach, models, providers, time/cost, failure, data use, limitations, repo link | Add the missing disclosure |
| 13 | Credits list dependencies, providers, and competition data | **PASS** | [`CREDITS.md`](../CREDITS.md): runtime/dev/UI dependencies, `opencode` measured models, OpenRouter example, competition-data credit, price-data caveat | Add the missing dependency, provider, or data credit |
| 14 | Video recorded, uploaded, and linked | **PENDING** | `TODO` video cell in [`WRITEUP.md`](WRITEUP.md) and the README video section; shot list in [`VIDEO_SCRIPT.md`](VIDEO_SCRIPT.md) | Record, upload, set link sharing, and replace both links |
| 15 | Every relative documentation link resolves | **PASS** | `uv run python scripts/check_submission.py` | Fix the path or remove the link |
| 16 | No `TODO` remains before the deadline | **PENDING** | `uv run python scripts/check_submission.py --strict` currently reports the video placeholders | Replace the video links and re-run |
| 17 | Tests, lint, types, OpenSpec, hygiene pass | **PASS** | Commands in the "Verification" block below | Fix the failure before submitting |
| 18 | Final commit hash is recorded in the writeup | **PENDING** | Add the hash to [`WRITEUP.md`](WRITEUP.md) and this checklist after the last commit | Commit the docs, then record the hash |
| 19 | Kaggle Writeup and Project links submitted | **PENDING** | External action on the Kaggle competition page | Paste the public repository and video links, then submit |

## Verification

Run these from the repository root. A failure is a hard fail for the package.

```bash
uv sync --extra dev
uv run pytest -q
uv run ruff check .
uv run pyright
uv run openspec validate add-submission-package --strict
uv run python scripts/check_repo_hygiene.py
uv run python scripts/check_submission.py

OUT=$(mktemp -d /tmp/opencode/aivony-submission-check-XXXX)
uv run aivony review examples/mini_paper --mock --out "$OUT"
find "$OUT" -maxdepth 2 -type f | sort
```

Expected: tests green; ruff clean; pyright zero errors; OpenSpec valid; hygiene
passed; submission check passed; mock review exit 0 with `dossier.md`,
`dossier.json`, `index.md`, `collection_summary.md`, and `run_log.json`.

## Pending real calibration

This is the exact sequence the author must run in their own shell when the key
is available. Do not commit the key or the output.

```bash
export AIVONY_API_KEY=...                 # user's shell only
uv run aivony doctor --no-probe
uv run aivony plan .ai/data
uv run aivony review .ai/data \
  --out "$HOME/.aivony/out/starter-calibration-<fresh-timestamp>"
```

Then:

1. Record per-paper status, parse quality, linter findings, calls, tokens, wall
   time, and cost.
2. Publish and inspect `run_log.json`.
3. Score every dossier with [`QUALITY_RUBRIC.md`](QUALITY_RUBRIC.md); replace the
   pre-change score and keep it as the baseline.
4. Run the two prompt iterations, bump the version, and re-score.
5. Update [`RUN_DETAILS.md`](RUN_DETAILS.md), [`QUALITY_SCORE.md`](QUALITY_SCORE.md),
   [`WRITEUP.md`](WRITEUP.md), and this checklist.
6. Record the final commit hash and video link.

## What is intentionally not claimed

- The final collection run, its per-paper time, and its cost do not exist yet.
- The archived measured cost is `unavailable`; it is not zero. OpenCode Console
  prices were added after the run, so a new run is priced.
- The pre-change quality score is 2.57, below the 4.0 threshold.
- No prompt iterations have been performed.
- The video is not recorded.
- The measured hardware is `unknown`.
- Code execution, vision, and the resolver/inspector are not in this slice.

These are limitations, not hidden failures. See
[`RUN_DETAILS.md`](RUN_DETAILS.md), [`QUALITY_SCORE.md`](QUALITY_SCORE.md), and
[`WRITEUP.md`](WRITEUP.md#limitations).
