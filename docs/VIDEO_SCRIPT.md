# Video script and shot list

Target length: **3–5 minutes**. Format: 1080p screen recording with voice-over.
The demo runs entirely offline against the synthetic fixture, so the recording
is reproducible without a provider key. The real paper-01 dossier and the
failure artifacts are shown only as documents; do not show local config files,
environment variables, or keys.

## Before recording

- Use a clean clone of the public repository.
- Terminal font at least 16 pt; light or dark theme, but keep contrast high.
- Hide the shell prompt's user and host if they reveal personal information.
- Record in a single pass if possible; cut dead time between commands.
- Keep the cursor visible and the output on screen long enough to read.
- Do not open `~/.aivony/config.toml`, `.env`, or any file with a key.
- Zoom the dossier section so the claim table and evidence bullets are legible.

Setup:

```bash
git clone https://github.com/DevGreem/AIvony.git aivony-demo
cd aivony-demo
uv sync --extra dev
export OUT=/tmp/opencode/aivony-video-demo
rm -rf "$OUT"          # this is a temporary demo directory, not a repository path
```

`rm -rf` is shown only for the disposable demo directory. Do not show it against
a home or repository path.

## Shot list

### 0:00–0:20 — Problem and pitch

**On screen:** the repository README, then the dossier table in
`examples/expected_out/mini_paper/dossier.md`.

**Narration:**

> Scientific reviews are only useful if you can check them. AIvony reviews a
> paper, checks its claims against visible evidence, and writes a dossier where
> every finding points to a page, table, or file. When the evidence is missing,
> it says so instead of inventing it.

### 0:20–0:45 — What the system does

**On screen:** scroll the README sections "Quickstart", "Output tree", and
"Collection artifacts"; then the design diagram or the file tree.

**Narration:**

> The system ingests a paper folder, quarantines corrections and replications,
> parses text, tables, and supplements into page-anchored locators, extracts and
> types the main claims, runs one structured review, applies deterministic data
> checks and a versioned policy, and lints the result. A failed dossier is never
> published as a clean review. The run also writes an index, a collection
> summary, and a run log.

### 0:45–1:10 — Offline demo: doctor and plan

**On screen:** run the commands; show `ready` from `doctor --mock`, then the
paper/call/token table from `plan`.

```bash
uv run aivony doctor --mock
uv run aivony plan examples/mini_paper
```

**Narration:**

> The offline path needs no key. `doctor` checks the interpreter, packages,
> output writability, and recorded responses. `plan` inventories the folder and
> estimates calls and tokens without calling a model. Cost is reported only when
> every role has a price; otherwise it is unavailable, never zero.

### 1:10–1:40 — Offline demo: review

**On screen:** run the mock review, then list the output directory.

```bash
uv run aivony review examples/mini_paper --mock --out "$OUT"
ls -1 "$OUT"
ls -1 "$OUT/mini_paper"
```

**Expected on screen:** exit 0, one synthetic paper, `status ok`, `validation
ok`, and the run-level `index.md`, `collection_summary.md`, and `run_log.json`.
The paper directory has `dossier.md` and `dossier.json`; no `validation.json`
because the dossier is lint-clean.

**Narration:**

> This is the same pipeline a real provider uses, with recorded responses. The
> run publishes one dossier pair per paper and three collection artifacts. The
> mock run is a regression check, not evidence about a real paper.

### 1:40–2:20 — Anatomy of a dossier and the evidence path

**On screen:** open `examples/expected_out/mini_paper/dossier.md` or
`"$OUT/mini_paper/dossier.md"` and scroll slowly:

1. `## Summary`
2. `## Main claims` — point at `C1` and `C2`
3. `## Evidence check` — point at the `C1` locator and the `C2`
   `inference_standard_not_met` verdict
4. `## Data and code check` — point at `execution_disabled`
5. `## Reporting gaps`, `## Questions for the authors`, `## Recommendation`
6. `## Excluded files` and `## Parse quality`

**Narration:**

> Every claim has an ID, a type, a verdict, a reason, and a basis. The
> descriptive claim `C1` is verified by a visible abstract span. The causal
> and predictive claims `C2` and `C3` are `Cannot be assessed`: the paper reports
> an association, but it does not provide a randomized comparison or an
> out-of-sample evaluation. The data section says execution is disabled instead
> of pretending a number was checked. The recommendation carries the reviewer's
> exact confidence percentage and the level derived from it, for example
> `55% (medium)`; claim-level confidence stays in the JSON as an internal
> evidence audit and is not shown in the table. The excluded-files table shows
> the correction that never reached the reviewer.

### 2:20–2:35 — Deterministic data checks

**On screen:** open the README's "Deterministic data checks" section. Point at
the five templates and at the `execution_disabled` line in the mock dossier.

**Narration:**

> Data checks are deterministic. Five templates compare a claim with visible
> tabular data: row count, column sum, a rate, a group comparison, and a reported
> delta. At most two run per paper. The stage makes no model call and runs no
> code, so a script-dependent claim stays `execution_disabled` instead of
> receiving a fabricated result. When a check does run, its file, sheet, columns,
> computed value, and locator are recorded.

### 2:35–3:00 — Policy and linter

**On screen:** show the evidence matrix heading in
`docs/design/aivony.md`, then the linter findings quoted in
`docs/FAILURE_TECHNICAL.md` (the `Verified claim C1 ... no matrix row` message).

**Narration:**

> The reviewer proposes; the policy decides. A predictive claim cannot be
> verified on the paper's own table; it needs independent, author, or processed
> data with an out-of-sample basis. The linter checks that matrix, the per-claim
> confidence mapping, the recommendation decision, the recommendation percentage
> and its derived level, every locator, and the summary length. In the
> documented failure, the reviewer recommended acceptance; the linter rejected
> the dossier and the run published a failed record instead. The current
> synthesis pass downgrades that row before lint, preserves the reviewer's
> percentage, and caps it whenever a policy pass recalculates the recommendation.

### 3:00–3:20 — Quarantine

**On screen:** show the `## Excluded files` and `## Safety flags` sections of the
mock dossier, then the "Quarantine and held releases" section of the README.

**Narration:**

> Corrections, errata, retractions, commentaries, and replications are prohibited
> evidence. They are removed at file and page level before the reviewer sees
> them, and the gateway refuses any request that still contains their text. An
> ambiguous page is held for an explicit release decision, not silently allowed.
> The dossier records what was excluded, with a label and a reason.

### 3:20–3:50 — Collection artifacts and run details

**On screen:** show `index.md`, `collection_summary.md`, and a collapsed
`run_log.json` (or `jq` keys). Then open `RUN_DETAILS.md` and point at the
paper-01 table.

```bash
cat "$OUT/index.md"
cat "$OUT/collection_summary.md"
python -m json.tool "$OUT/run_log.json" | head -60
```

**Narration:**

> The index lists every paper, including failures. The collection summary
> derives cross-paper conflicts and shared data from the stored dossiers and
> input hashes; with one mock paper it honestly says `not_assessed`. The run log
> is a projection of SQLite: role, provider, model, tokens, latency, retries, and
> free or paid cost. This is the same surface used for the measured paper-01 run:
> 247 seconds, two calls, about 64,600 tokens, and cost unavailable in the
> archived run because the provider had no price row when it ran. The table now
> has OpenCode Console prices, so a new run is priced. The final five-paper run
> is still pending.

### 3:50–4:20 — Failure and limitations

**On screen:** open `docs/FAILURE_TECHNICAL.md` and `docs/QUALITY_SCORE.md`. Point at the
claim IDs, locators, linter lines, and the pre-change `2.57 / 5.0` score.

**Narration:**

> The documented failure is a real overclaim: the reviewer verified two
> predictive claims on paper-table evidence and recommended acceptance. The
> linter caught it, and the current synthesis pass would downgrade it. The
> quality score is a pre-change baseline of 2.57, below the 4.0 threshold; that
> is disclosed, not hidden. The final collection run, the final score, and two
> prompt iterations are pending because the provider key was absent during
> packaging.

### 4:20–4:45 — Close

**On screen:** README links table, `docs/SUBMISSION.md`, repository URL.

**Narration:**

> The repository ships the code, the synthetic fixture, the expected mock
> output, the failure report, run details, the rubric and score, the writeup
> draft, and this checklist. The video is the last pending link. Every number in
> the measured section comes from a run artifact; every unavailable value says
> unavailable.

## Recording checklist

- [ ] No key, token, `.env`, or local config file appears on screen.
- [ ] No competition paper, data file, or full paper text appears on screen.
- [ ] The mock run exits 0 and produces `dossier.md`, `dossier.json`,
      `index.md`, `collection_summary.md`, and `run_log.json`.
- [ ] The dossier's claim table, evidence bullet, `Cannot be assessed` verdict,
      and excluded-files table are readable.
- [ ] The linter/policy shot shows the matrix and one real rejection message.
- [ ] The run-details shot shows the paper-01 time, tokens, and the word
      "unavailable" for cost.
- [ ] The failure shot shows claim IDs and locators, not paper body text.
- [ ] The close names the public repository and the submission checklist.
- [ ] Upload the video, set link sharing, and replace every `TODO` video link in
      `README.md` and `docs/WRITEUP.md`.
- [ ] Run `uv run python scripts/check_submission.py --strict` after the links
      are replaced.
