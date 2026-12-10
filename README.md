# AIvony

**Evidence-traced review of scientific papers:** every finding points to the
exact paper, page, table, file, and line behind it.

> Status: core review pipeline through the collection-artifact, quarantine, and
> resilience slices. The offline mock path needs no provider key. A real
> paper-01 run has been measured, but the final five-paper collection run is
> **pending** and was blocked during packaging because `AIVONY_API_KEY` was
> absent. The quality score is a **pre-change baseline** (2.57 / 5.0), not a
> final score. The video link is `TODO`.
>
> Start with the [measured run](#measured-run-pre-change), the
> [documented failure](docs/FAILURE.md), the [run details](docs/RUN_DETAILS.md),
> and the [submission checklist](docs/SUBMISSION.md).

## How AIvony reviews a paper

AIvony produces one review dossier per paper. Every finding points to the exact
paper, page, table, figure, or file and line behind it, so a reader can check
the source instead of trusting a generated summary.

The system combines language models with fixed rules. The models read, extract,
and propose; the rules decide what may be published. That separation matters
because a model can write a convincing review and still be wrong.

### Review stages

1. **Select the allowed material.** Before any model sees the paper, the system
   decides which files, pages, and spans are visible. Corrections, retractions,
   commentaries, peer reviews, and similar material are excluded. Ambiguous
   pages are held for an explicit human release, not admitted silently. This
   stage is deterministic.

2. **Read the paper and its data.** The system extracts page-anchored text,
   tables, figures, and data files. It also detects and lists the code that
   accompanies the paper; it does not execute it at this stage.

3. **Extract the main claims.** An extractor model returns the paper's main
   claims, each tied to the exact span it came from, with main/central flags and
   near-duplicate claims collapsed.

4. **Type each claim.** Deterministic triggers assign a type first; a classifier
   model resolves the remaining ambiguous claims as descriptive, predictive,
   causal, comparative, and so on. The type matters because the evidence
   standard is not the same for every claim.

5. **Find evidence and propose a verdict.** The reviewer model looks for evidence
   in the visible text, tables, figures, and data. For each claim it proposes
   `Verified`, `Contradicted`, or `Cannot be assessed`, with the reason, the
   citations, and a recommendation with a confidence percentage.

6. **Check before publishing.** The system does not take the model's word for it.
   Fixed rules verify that the evidence has the required tier and basis, that
   every citation resolves, that quoted numbers appear in their cited spans, and
   that the recommendation is coherent. A policy synthesis pass can downgrade a
   verdict; the linter can reject the whole dossier. A rejected paper is
   published as a failed system record, not as a review.

### Optional supports

- **Vision.** When enabled, the reviewer names the figures it needs and the
  vision role transcribes only those regions (at most three calls per paper).
  A transcription corroborates; it never proves a claim on its own.
- **Inspector.** With explicit consent (`--allow-exec`), the inspector runs
  visible code in a bounded sandbox. Docker is preferred and runs with the
  network disabled; the process tier is not a security boundary. Without the
  role, tool support, or consent, the run uses the deterministic checks and
  records the fallback.
- **Summarizer.** With two or more dossiers, the summarizer may write the
  collection summary. If it is not configured or fails, the service publishes
  deterministic prose and records the fallback; the run does not fail.

Provider, model, context, and budget are configurable per role, so simple tasks
can use a cheaper model and difficult ones a model with more context or
reasoning.

### How it checks claims

The reviewer works on the visible text, tables, figures, and data. With
`--resolve`, it may also consult public resources that the paper itself cites
(datasets, code repositories, or records) from an allowlist of hosts. It never
searches the web, never follows links inside a fetched resource, and never
downloads papers, corrections, or reviews. Deterministic data checks recompute
five kinds of tabular claims without a model call or network access. When code
execution is enabled, the inspector's results pass through the same policy and
linter as any other evidence.

### How it writes the report

Each paper produces `dossier.json`, the canonical auditable record, and
`dossier.md`, the readable view rendered from it. A paper is published only
after it passes the linter; a rejected paper becomes a failed system record plus
`validation.json`. At the end of the run the system writes `index.md`,
`collection_summary.md`, and `run_log.json`. Values that were not measured are
reported as `unavailable`, never as zero.

For the detailed rules, see [Policy synthesis](#policy-synthesis),
[Deterministic data checks](#deterministic-data-checks), and the
[design](docs/design/aivony.md).

## Install

Requires Python 3.12–3.14 and [uv](https://docs.astral.sh/uv/).

```bash
git clone https://github.com/DevGreem/AIvony.git aivony
cd aivony
uv sync --extra dev
```

Both entry points expose the same commands:

```bash
uv run aivony --help
uv run python -m aivony --help
```

## Quickstart (offline, no key)

The mock path needs no configuration file. To exercise the same configuration
used for real providers, copy the example first; its three required roles all
use the `openrouter` provider, so a real run without `--vision` only needs
`AIVONY_OPENROUTER_KEY`. The optional `vision` role points to the
Anthropic-compatible example provider and needs `AIVONY_ANTHROPIC_KEY` only
when vision is enabled:

```bash
mkdir -p ~/.aivony
cp config.example.toml ~/.aivony/config.toml
uv run aivony doctor --mock
uv run aivony plan examples/mini_paper
uv run aivony review examples/mini_paper --mock
```

- `doctor --mock` checks the interpreter, runtime packages, output writability,
  and the recorded responses. It requires no provider key and makes no network
  call.
- `plan` inventories the folder, counts pages per PDF, and estimates calls and
  tokens without calling a model. Cost is estimated from
  [`pricing.json`](pricing.json) when every required role resolves to a priced
  model; otherwise the report names the unpriced roles and marks cost
  unavailable.
- `review` publishes one dossier pair per paper under `<out_root>/<paper_id>/`.
  After the paper loop it also writes `index.md`, `collection_summary.md`, and
  `run_log.json` at the run root, including for partial runs.
  `--out` is optional: without it the run directory is
  `<out_root>/<folder>-<YYYYmmdd-HHMMSS>-<hex>` (for example
  `~/.aivony/out/mini_paper-20261208-153012-a1b2/`). `out_root` comes from the
  configuration, then `AIVONY_OUT`, then `~/.aivony/out`.

> A **new** run needs an output directory that is new or empty. To continue an
> interrupted, partial, or budget-stopped run, pass `--resume <run-dir>`; the
> service reopens the existing database, takes the lock, skips papers already
> published lint-clean, retries failed papers, and continues missing ones.
> A path inside the git root is refused unless `--allow-in-repo` is passed,
> including the default when `out_root` points inside the repo: pass an `--out`
> outside it or use `--allow-in-repo`. Without `--resume`, the service also
> refuses to reuse a run ID whose database already exists under the data root.

The committed result of the mock run is
[`examples/expected_out/mini_paper/dossier.md`](examples/expected_out/mini_paper/dossier.md)
and its canonical
[`dossier.json`](examples/expected_out/mini_paper/dossier.json), together with
the run-level
[`index.md`](examples/expected_out/index.md),
[`collection_summary.md`](examples/expected_out/collection_summary.md), and
[`run_log.json`](examples/expected_out/run_log.json). The mock
responses live in `tests/fixtures/mock_responses.json`; `AIVONY_MOCK_RESPONSES`
can point `--mock` at another recording.

## Run name and timing

A run always has a generated ID, but `aivony review` accepts an optional human
label:

```bash
uv run aivony review examples/mini_paper --mock --name "baseline no vision"
uv run aivony review examples/mini_paper --mock --name "session 3" --json
```

`--name` is a label, never the run ID: the output directory, the database key,
and `--resume` keep using the generated ID. The value is trimmed; an empty or
whitespace-only value means "no name"; more than 80 characters or a line break
or another control character stops the run before the first model call. The
text is stored as typed (no slug, transliteration, or case folding), and two
runs may share a name. The label appears in the run manifest, `run_log.json`,
the index heading (`# Paper index: <name> (<run_id>)`), the history list and
UI, and the CLI header as `name (run_id)`. A run without a name shows its ID;
no consumer prints an empty string.

Each paper line in the default text output ends with its elapsed time, and a
final `run time:` line reports the whole run:

```text
paper mini_paper: ok, validation ok, 12.3 s
run time: 1m 02s
```

Durations are `842 ms` below one second, `12.3 s` below one minute, and
`1m 02s` from one minute. A paper or run that did not record both timestamps
shows `time unavailable` or `unavailable`, never a fabricated `0`. `--json`
carries `name` (string or null), `elapsed_ms` on each paper, and the top-level
`elapsed_ms`; an unavailable duration is `null`.

`--resume` keeps the name recorded when the run first started. A `--name`
passed together with `--resume` does not rename the run and is ignored. A
resumed run's `run time` is measured from the first start to the final finish,
so it includes the time the run was interrupted (the gap is not subtracted).

## Code execution (opt-in)

The pipeline never runs a paper's code by default. Two flags make the choice
explicit and it is recorded in the run manifest, the dossier, and the CLI
`--json` output:

```bash
# default and explicit refusal: no subprocess runs
uv run aivony review examples/mini_paper --mock --no-exec

# explicit consent: the optional inspector may run visible code files
uv run aivony review examples/mini_paper --allow-exec
```

`--allow-exec` and `--no-exec` are mutually exclusive. The effective value is
`allowed`, `refused`, or `disabled` (neither flag). Execution also needs an
`inspector` role whose provider declares `supports_tools = true`; the example
configuration shows a commented role. Without that role, without tool support,
or under `--mock`, the run falls back to the deterministic checks and the
dossier records the fallback reason instead of starting a half-working loop.

The sandbox is bounded:

- one fresh temporary directory per execution, holding only the visible code
  file that was requested;
- a timeout (30 s per execution; the whole inspector loop is capped at 120 s);
- a 100 MB cap on artifacts plus captured output, and a bounded redacted output
  summary with SHA-256 hashes; full stdout/stderr is never stored;
- an environment allowlist of `PATH`, `LANG`, and the sandbox `TMPDIR`. `HOME`
  and every `AIVONY_*` key are absent, and key-like strings in output are
  redacted;
- network off. Docker is preferred when the binary is present: the container
  runs with `--network=none`, `--cpus=1`, `--memory=512m`, `--pids-limit=128`,
  and a time limit. Without Docker the process tier runs and the dossier states
  that **process isolation is not a security boundary**.

The inspector exposes a closed tool set: `read_data_slice` over visible,
bounded previews; `fetch_resource` only when the resolver is enabled (it returns
a prepared catalog slice and makes no network call during the tool call); and
`run_code` only with consent. Each paper is capped at 12 tool calls, 120 seconds,
100 MB, and two checks. A successful execution becomes a normal `CheckResult`
with a `file_line` locator, `author_data` tier, and `internal_consistency`
basis, so it passes through the same `apply_checks`, linter, and dossier rules
as a data check. A failed execution is recorded with one stable class (`timeout`,
`exit_nonzero`, `size_cap`, `network_denied`, `missing_input`, `unsupported`,
`sandbox_error`); a claim that depends on it becomes `Cannot be assessed` and
is never `Contradicted` because the script failed.

**Execution results in the UI.** A paper that recorded at least one bounded
execution gets a local `<run-dir>/<paper_id>/executions.json` beside its
dossier; the UI opens that file read-only, and a paper that ran no code gets no
file. The browser UI exposes it through **Ver resultados de ejecución**: the
button appears on each paper of the run page and on the **Data and code check**
card of the dossier page, and opens a modal titled
`Resultados de ejecución — <paper_id>`. Entries are collapsed to the executed
file name and its result (`succeeded` or `failed`, exit code or failure class,
and duration); when the audit trail has no path, the command is used as the
name. Expanding an entry shows the visible source that ran, escaped and
syntax-highlighted for `.py` or `.r`, then `Output (up to 20 lines)` when the
sandbox recorded output. The dialog never re-runs code, writes a file, or edits
the dossier. If the artifact is absent, malformed, or empty, the dialog shows
an explicit note and invents no result; an empty list is not a pass or a
failure. Runs published before the artifact existed still load and report it as
not available.

The artifact is bounded: at most 100 entries; 20 lines and 4,000 characters of
redacted output per entry; and 20,000 characters of code per entry, with
per-entry truncation flags and a top-level flag when entries were dropped.
Full stdout/stderr, prompts, keys, provider payloads, and quarantine bodies are
never written. The file stays in the local run directory and contains code and
text from the paper, so treat it like the rest of the run output.

## Vision (opt-in)

Vision is **off by default**. `--vision` enables a demand-driven figure stage;
`--no-vision` records an explicit refusal. The effective choice is written to
the run manifest, `dossier.metadata.vision_enabled`, the CLI text, and the CLI
`--json` output.

```bash
# default: no image is sent; figure-body claims keep vision_disabled
uv run aivony review examples/mini_paper --mock

# opt in: only the regions named by the reviewer's vision_needs are rendered
uv run aivony review examples/mini_paper --vision

# explicit refusal
uv run aivony review examples/mini_paper --no-vision
```

When vision is on, the reviewer lists the figures a claim needs. The stage
consumes exactly that list, deduplicates by figure locator, and makes **at most
three calls per paper** (`caps.vision_calls_per_paper`). It renders only the
figure region at a bounded DPI (150 by default), never the whole page, and
writes the PNG under `<run-dir>/artifacts/<paper_id>/`. Each call records the
image SHA-256, bounding box, page, file, and provider-returned model version.

The result is stored as an `image_transcription` span with tier
`transcription` and `source_kind=vision_transcription`. It **corroborates, it
does not prove**: a `Verified` still needs a non-vision reference that satisfies
the policy matrix, and a vision-only `Verified` is rejected with
`vision_transcription_only`. If a transcription disagrees with stronger
evidence, the stronger evidence governs and a reporting gap records the
disagreement.

Privacy and cost:

- the image and the full transcription stay in the local run directory/store;
  the dossier publishes only a short quote and a locator;
- the prompt hash covers the image hash, not its bytes, so text-only prompts
  keep their previous hash;
- image tokens are recorded on the `vision` call row and attributed to that
  role in the run log;
- a failed or malformed response stores no span and leaves the claim
  `Cannot be assessed` with `vision_disabled`; it never invents a value.

The `vision` role needs a provider with `supports_vision = true`,
`supports_json = true`, and a context of at least 4096. Preflight stops with
exit code 2 before the first image when the role is missing or incapable.
`doctor` reports the role as optional information and never blocks on it. Under
`--mock` there is no key: a missing role or an unrecorded response makes the
stage fall back honestly (`vision_disabled`, `model_unavailable`, or
`not_run`), and the run still succeeds.

## Resource resolver (opt-in)

The resolver is **off by default**. Without `--resolve` the review makes no
network request, the reviewer prompt is byte-for-byte the text-only prompt, and
`independent_data` is unavailable. `--no-resolve` records an explicit refusal.
The effective choice is written to the run manifest (`runs.resolve_enabled`) and
the CLI text and `--json` output.

```bash
# default: no network; independent_data is unavailable
uv run aivony review examples/mini_paper --mock

# preview the in-scope identifiers without fetching anything
uv run aivony plan examples/mini_paper --resolve

# fetch only allowlisted, in-scope public resources
uv run aivony review examples/mini_paper --resolve
```

The resolver follows competition rules 5a and 5b: it may read a public dataset,
code repository, or record **that the visible paper cites**; it never searches
the web, never follows a citation found inside a fetched resource, and never
fetches a paper, commentary, peer review, correction, retraction, replication,
or published re-analysis.

**Identifiers** come only from visible spans in the paper or supplement scope
(URLs, DOIs, and GEO/SRA/ArrayExpress/PRIDE/Synapse/EGA/dbGaP accessions).
README files, quarantined spans, instruction-like text, out-of-scope files, and
anything outside the classifier's visible scope are ignored.

**Allowlist.** Only `https` and these hosts are read: `api.crossref.org`,
`api.datacite.org`, `api.github.com`, `github.com`, `raw.githubusercontent.com`,
`gist.githubusercontent.com`, `zenodo.org`/`www.zenodo.org`, the NCBI hosts,
`www.ebi.ac.uk`, and `www.synapse.org`/`synapse.org`. Allowed resource types are
`dataset`, `code`, and `record`; everything else is a deny-override
(`forbidden_type`) even on an allowlisted host.

**Fetch limits.** One request per in-scope identifier, at most six resources per
paper, a 10-second timeout, a 2 MiB body cap, one redirect to another
allowlisted HTTPS URL, a content-type check, and no authentication. A PDF is
refused as a forbidden article. Responses are hashed (SHA-256) and cached under
`<data_root>/cache/resources/<sha256>`; a second request for the same URL reads
the cache. The resolver never writes to the source and never follows links
inside a fetched body. A `--mock` run never opens a network client: identifiers
are listed but stay unresolved, so the catalog is empty.

**Failure classes** are recorded in `fetches.failure_class` and the debug/run
events: `host_not_allowed`, `forbidden_type`, `access_controlled`, `size_cap`,
`timeout`, `http_error`, `content_type`, `unknown_identifier`, and `parse_error`.
A failed, controlled, forbidden, or out-of-scope fetch never becomes evidence.

**Catalog, not content.** For each resource the resolver builds a deterministic
card with its name, accessions, table names, column headers, sample sizes,
license, access status, content hash, and a short description; unknown fields
are marked unknown. The reviewer sees the catalog inside the paper-data fence,
never the raw body. A bounded catalog slice is available through the
`fetch_resource` inspector tool only while `--resolve` is on; it returns the
catalog line plus at most five preview lines and never the whole resource.

`independent_data` requires a resource that is public, accessible, in scope,
genuinely independent of the paper's authors, and cited with a resolvable
locator. `independence_unknown`, `access_controlled`, `forbidden_type`, and
`no_evidence` all block the upgrade. The linter re-checks every catalog card
against the `resources` table, so a fabricated or controlled card cannot pass.

**Data use.** Fetched content is stored locally only for the review, is not
redistributed, and is not published in the dossier. The `fetches` and
`resources` tables record the audit trail (URL, resolved DOI, type, license,
size, access status, HTTP status, hash, failure class, timestamp and card), with
no credentials and no full paper text. Credit for each external source belongs
to its authors and provider; see [`CREDITS.md`](CREDITS.md).

## Measured run (pre-change)

One real paper-01 run was measured with the `opencode` provider before the
deterministic checks and collection artifacts on the current branch. It is a
real measurement, but it is **not** the final five-paper collection run:

| Field | Value |
| --- | --- |
| Run | `01_Meigs_2008_Type_2_Diabetes-20261209-044901-c162` |
| Commit | `613ec9122977b24aa97e941ceea53908d6144559` |
| Pipeline / policy / prompt | `0.1.0` / `1` / `1` |
| Wall time | **247.4 s** |
| Calls | 2 (1 extractor, 1 reviewer) |
| Prompt + output tokens | **43,207 + 21,360 = 64,567** (17,980 reasoning) |
| Claims | 8: 7 `Verified`, 1 `Cannot be assessed`, 0 `Contradicted` |
| Validation | `ok` |
| Evidence | 23 references, all `paper_table` |
| Cost | **unavailable in the archived run** — [`pricing.json`](pricing.json) had no `opencode` row when it ran; OpenCode Console rows were added on 2026-12-09 |

The collection is still a plan, not a run: 5 papers, 15 calls, 89,331 input
tokens; the archived plan reports cost as unavailable, but a new plan can price
the OpenCode Console rows. The plan underestimates paper-01 input tokens by
3.09× and total tokens by 4.61×; the final run must replace the estimate. The
run details, including per-role tokens and the cost rationale, are in
[`docs/RUN_DETAILS.md`](docs/RUN_DETAILS.md). The real failure from the same
period is documented in [`docs/FAILURE.md`](docs/FAILURE.md), and the pre-change
quality score is in [`docs/QUALITY_SCORE.md`](docs/QUALITY_SCORE.md).

> The committed [`config.example.toml`](config.example.toml) is an OpenRouter
> example (`openrouter/auto`). The measured run used a local `opencode`
> configuration with `deepseek-v4.1-flash` (classifier, extractor) and
> `deepseek-v4-pro` (reviewer); see [`docs/RUN_DETAILS.md`](docs/RUN_DETAILS.md).

## Browser UI (optional)

The local browser UI is an optional extra. It starts a local NiceGUI server,
binds to `127.0.0.1`, and prints a one-time URL:

```bash
uv sync --extra ui
uv run aivony ui --port 0 --no-open
```

Open the printed `http://127.0.0.1:<port>/__aivony/auth?token=...` URL. The
token is exchanged for an HttpOnly, `SameSite=Strict` cookie; later requests and
the WebSocket handshake are checked against that cookie and the `Host` header.
Without `--no-open`, the default browser opens automatically. `--host` exists
for explicit overrides, but a non-loopback bind is unsafe.

The screens cover the current lifecycle: the runs started from this UI session,
the runs already published under `out_root` (including after the UI restarts),
a new run (optional run name, folder, real mode with off-by-default mock and
response cache, optional output directory and manifest, debug, allow-in-repo,
plus code execution, vision, and resource resolution switches), the
running/result view with each paper's status, duration, and validation, and a
read-only dossier viewer.
Dossier Markdown is escaped before rendering; the raw `dossier.json` is
collapsible and read-only. Each paper has a primary **Open Dossier** button
instead of a decorative link, plus **Ver resultados de ejecución**: the second
opens a read-only dialog whose entries stay collapsed to the code file and
result until expanded, then show the code and at most 20 output lines. A paper
with no artifact or no executions shows an explicit not-available note. The UI
calls `ReviewService` only; it never reads the SQLite store or imports the
pipeline.

The runs page lists two groups: **Runs in this session** and **Previous runs**.
The history reader scans only immediate children of `out_root`, accepts a
directory when it has `run_log.json` or a paper dossier, and skips hidden
directories such as `.staging`. It validates that every loaded path resolves
inside `out_root`, rebuilds the view from `run_log.json`, and falls back to the
dossier files (and `validation.json`) for older runs that predate the run log.
An older run with no run log keeps the honest `published` state but the badge
reads **published (legacy, no run log)**. It never opens SQLite, so a UI restart
shows the same published runs. A run with a name shows the name and keeps the
run ID as a secondary identifier; a run without one shows the ID. The run page
shows the total and per-paper duration, and the history card shows a duration
when the run log allows deriving it, otherwise `unavailable`.

Dossier, collection index, and collection summary text remains selectable,
including inside the native desktop window: the `.aivony-selectable` rule sets
`user-select: text !important` on the Markdown and its descendants, and the
native window passes `text_select=True` to pywebview. A 14-column index or
summary table scrolls horizontally inside its card through the
`.aivony-scroll` rule (`overflow-x: auto`), so it never overflows the layout.
The **AIvony** title in the header links back to `/` (Runs) with the same
white, bold, no-underline style, so the title is always a way home.
The dossier page also has a **Copy dossier** button that copies the full
Markdown to the clipboard and reports `copied` or a copy error.

The collection index, collection summary, `run_log.json`, checks, and measured
cost are read from the published files when present; a missing value stays “not
available”. Per-paper progress is coarse by design: the result appears when
`start()` returns. A separate index/failure screen is deferred.

### Stopping a run

While a run is in progress, the run page has a **Stop run** button. It requests
a cooperative stop: the service checks a cancel token before each paper and
before each model call, so a call already in flight may finish and no new call
starts. The button disables itself and the page says it is stopping after the
current model call; the partial result is rendered when `start()` returns.

A stopped run is a partial run. Dossiers already published stay on disk, every
unprocessed paper is `not_reviewed`, and the index and collection summary are
published from the papers that finished. The service records
`stop_reason = "stopped_by_user"` and returns exit code `3`. The UI does not
kill the worker thread, and a stop is not a paper failure.

### Model reasoning

Some providers return the model's reasoning text next to the answer, as
`reasoning_content` first or `reasoning` second. Capture is optional and
provider-dependent: a provider or model that does not return it leaves the UI at
“not available”, and no text is invented. There is no token-by-token streaming:
reasoning appears per completed model call while the run is in progress, and
with the rest of the per-paper results when a finished run is refreshed.

The dossier page shows it in a collapsed **Model reasoning (not evidence)**
panel with the role, model, reasoning tokens, a truncation marker, and the text
in an escaped code block that can be selected and copied. The run page shows the
summarizer's text in a **Collection summary reasoning** panel with the same
treatment.

While a run is in progress, the run page shows a **Live model reasoning (not
evidence)** panel with the latest calls: paper or collection, role, model,
reasoning tokens, and the escaped text. It updates at the UI polling rate; it is
not token-by-token streaming, because each event carries a completed model call.
The page is built once and each poll appends only new events, so the page and
the user's scroll position are not reset. Long text (reasoning, code, errors,
and paths) wraps inside the viewport through the `.aivony-wrap` rule, and
Markdown tables keep their own horizontal scroll inside the table container
instead of widening the page. The panel is ephemeral: when the run finishes it
is replaced by the final dossier and collection reasoning panels, and the
`.reasoning/` artifacts remain the source of truth.

Reasoning is stored only when the text is non-empty:
`.reasoning/papers/<paper_id>.json` per paper and `.reasoning/collection.json`
for the collection summary, under the run directory. The directory is hidden
(`.reasoning/papers`) so a paper named `reasoning` or `collection` cannot
collide with the artifacts, and the UI shows “not available” if they do not
exist. Resume keeps the files. Each call is capped at 64,000 characters and
marked `[reasoning truncated]`; an artifact is capped at 1,000,000 characters,
after which no more calls are added and the artifact is marked truncated.
Writes are atomic and best-effort, so a write failure does not fail the run.

Reasoning is the model's narration, not evidence. It does not enter the dossier,
the dossier JSON, the run log, validation, verdicts, confidence, or the
recommendation, and the UI reads it only from the published run directory. The
text is always escaped and rendered as plain text.

### Settings

The header links to `/settings`, which edits the effective configuration used by
the CLI. The screen shows the resolved path (`AIVONY_CONFIG`, then
`~/.aivony/config.toml`) and offers two views over the same document:

- **Form** (default): a structured editor with root paths and toggles
  (`default_provider`, `data_root`, `out_root`, `manifest_path`,
  `vision_enabled`, `resolve_enabled` only when the document already has that
  key, and `too_long_threshold`), provider cards with **Add provider** /
  **Remove** (id, base URL, `api_key_env`, API format, tier, context and output
  limits, capability switches, and optional rate limits), **Required roles**
  (`classifier`, `extractor`, `reviewer`) and **Optional roles**
  (`summarizer`, `inspector`, `vision`) with one provider combobox and optional
  model field each, every cap as an editable upper bound, and optional numeric
  budget fields. An empty optional number is omitted from the saved document.
  `execution_policy` is not in the form: it stays in Advanced TOML, only feeds
  the plan display, and does not grant consent. The real consent is the New
  run switch (`--allow-exec` / `--no-exec`).
- **Advanced TOML**: the full document as text for fields the form does not
  expose. Saving there reloads the form; saving the form reloads the TOML view.

Switching a provider's **API format** to `anthropic` shows a note that tools
and strict JSON schema are not supported and that vision needs
`supports_vision`; the form saves `api_format` so the next run uses the
Messages API.

The form validates as you edit. A live panel runs the same loader and validator
as the CLI over the current widgets (debounced by 300 ms) and lists every
problem without writing; warnings never block editing, and **Save** still
refuses an invalid document. Changing a provider id, adding a provider, or
removing one refreshes the options of every role and the default-provider
combobox immediately. A role that still references a provider that no longer
exists keeps its assignment instead of being cleared silently: the row shows
`provider 'X' no longer exists; choose another`, the live panel reports the
unknown provider, and Save rejects it until the role is reassigned. Removing a
provider never deletes the role value behind your back.

Roles are split the same way on purpose. The three required roles drive every
run; the optional ones add a stage only when its flag is on, and the pipeline
falls back honestly when they are absent: `summarizer` (collection summary
prose; deterministic prose without it), `inspector` (tool loop with
`--allow-exec`; needs `supports_tools`), and `vision` (figure transcription
with `--vision`; needs `supports_vision`, JSON output, and enough context).
Every cap stays editable and is a maximum, not a fixed count: the form labels
them `These are maximums; the pipeline may use fewer.`

The toolbar, left to right, is `Save` `Validate` `Export` `Load example`
`Reset`, followed by an `Import a .toml configuration` upload. Provider cards
add their own `Add provider` / `Remove` buttons. The form and the advanced view
show the same saved document and never display a key value: a provider exposes
only its `api_key_env` environment-variable name.

- **Save** validates with the same loader and validator as the CLI, merges the
  edited document over the current file (unknown keys survive), and writes
  atomically. An invalid document changes nothing and reports problem, cause,
  and fix.
- **Validate** runs the same check without writing.
- **Import** reads an uploaded `.toml`, validates it, saves it, and updates both
  views.
- **Export** downloads the canonical TOML as `config.toml`. It does not read the
  environment, so it cannot leak a key.
- **Reset** asks for confirmation, copies the current file to
  `config.toml.bak-<UTC timestamp>`, and restores the shipped example.
- **Load example** fills the form and the advanced editor with
  `config.example.toml` without writing.

The parent directory is created with mode `0700`; the file and any backup use
`0600`. `aivony ui` reloads the configuration for each new run, so a save,
import, or reset takes effect on the next run without restarting the server.
The Settings page is served under the same localhost token and `Host` checks as
every other page. When the configuration backend is not injected, the page
shows “settings backend not available” and the other screens keep working.

### New run defaults

**Mock** and **Use response cache** are off by default, so a normal run calls
the configured provider; turn Mock on for the offline recorded-response path.
The response cache can be disabled explicitly here, just like
`review --no-cache`. Three further switches are also off by default and are
forwarded to `ReviewService`:

- **Allow code execution (sandbox; process tier is not a security boundary)**
  sends `execution_consent="allowed"`; leaving it off keeps `disabled`. The
  warning is visible under the switch.
- **Enable vision (requires a vision-capable provider)** sends
  `vision_enabled=True`. Enabling it checks the saved configuration and shows an
  immediate warning when there is no usable `vision` role/provider (provider
  with `supports_vision`, JSON output, and `max_context >= 4096`): “Vision is
  enabled but no vision role/provider is configured; configure it in Settings
  or disable vision.” The switch is not blocked; the real preflight still
  decides.
- **Resolve cited resources (network; allowlisted)** sends `resolve_enabled=True`.

The **If a paper exceeds the model context** select forwards `too_long_policy`
to the same factory as the CLI. It offers only **Stop (default)** and
**Deterministic summary**; the interactive `ask` policy is deliberately absent
because the browser has no terminal to answer its stdin prompt (the service
would block while the page looked stuck). Stop publishes the honest too-long
record and the run exits with code 3; deterministic summary uses the no-model
fallback. The run page renders the paper with its `too_long` status and, when
the dossier records them, the `sections_not_assessed` list.

The choices are stored in `RunOptions` and passed through the CLI service
factory, so the browser form and the CLI construct the same service.

The core install and every CLI command work without the extra; `aivony ui`
exits with code 2 and an install hint when NiceGUI is missing. To try the
offline path, start the UI as above, use folder `examples/mini_paper`, and turn
**Mock** on.

### Native desktop window (optional)

The `desktop` extra opens that same local server in a native
[pywebview](https://pywebview.flowrl.com/) window. It is a shell, not a second
UI: the window loads the existing tokenized `127.0.0.1` URL, so it reuses the
same screens, view models, token, and `Host` validation as `aivony ui`.

```bash
uv sync --extra ui --extra desktop
uv run aivony desktop --port 0
```

`--port 0` chooses a free port and prints the one-time local URL. The system
browser is never opened; the native window is the default presentation.
`--no-open` is the server-only diagnostic mode: it starts the local server and
prints its URL without creating a window. It still requires the `desktop`
extra and a usable platform webview, so a headless or unsupported machine gets
the documented exit 2 fallback instead of a half-working shell.

The native window also needs the platform webview: WebView2 on Windows,
WebKit on macOS, and GTK 3 plus WebKitGTK 4.x on Linux. On Linux the extra
installs pywebview itself but deliberately not PyGObject; the interpreter must
be able to import `gi` and load the WebKit2 typelib (for example the distro
`python3-gi` and `gir1.2-webkit2-4.1` packages, or pywebview's own `gtk`
extra). When pywebview, PyGObject, WebKit2, or WebView2 is unavailable,
`aivony desktop` prints the local URL and exits 2 with a hint to run
`aivony ui`. The browser UI keeps working, and no provider key is passed to
the window.

The desktop shell is optional and not graded. The core install and `aivony ui`
never import pywebview; only `aivony desktop` does.

## Real provider

Copy the example configuration and edit it:

```bash
mkdir -p ~/.aivony
cp config.example.toml ~/.aivony/config.toml
# or: export AIVONY_CONFIG=/path/to/config.toml
```

The TOML file contains no secrets. Each provider names the environment variable
that holds its key through `api_key_env`. The committed example defines an
`openrouter` provider, an optional, unused `openai` entry, and an
Anthropic-compatible `anthropic` provider used only by the optional `vision`
role; the three required roles point to `openrouter`, so a run without
`--vision` only needs `AIVONY_OPENROUTER_KEY`:

```toml
default_provider = "openrouter"
data_root = "~/.aivony"
out_root = "~/.aivony/out"

[[providers]]
id = "openrouter"
base_url = "https://openrouter.ai/api/v1"
api_key_env = "AIVONY_OPENROUTER_KEY"
tier = "free"
supports_json = true
max_context = 128000
max_output_tokens = 8192

[roles.classifier]
provider_id = "openrouter"
model = "openrouter/auto"

[roles.extractor]
provider_id = "openrouter"
model = "openrouter/auto"

[roles.reviewer]
provider_id = "openrouter"
model = "openrouter/auto"
```

```bash
export AIVONY_OPENROUTER_KEY=...   # never commit or paste the key
uv run aivony doctor
uv run aivony review examples/mini_paper --out ~/.aivony/out/real
```

`out_root` is the default parent for `review` when `--out` is omitted; `--out`
still pins an exact run directory. `AIVONY_OUT` is the fallback when the config
does not set `out_root`. The run prints the final resolved path
(`reviewing <folder> -> <run-dir>`), including when the default is used, so the
same path appears in the output line, the JSON `out_dir`, and the published
dossiers.

Structured roles always require `supports_json = true` (JSON-object mode).
A provider can additionally opt in to strict structured output:

```toml
supports_json_schema = true
```

With that flag, the gateway sends the generated Pydantic JSON schema as
`response_format = {"type": "json_schema", "json_schema": {"name": ..., "schema": ...,
"strict": true}}`. When the flag is false or omitted, structured calls keep
`{"type": "json_object"}` and the schema remains in the prompt, exactly as
before. Enable it only after confirming the endpoint accepts strict
`json_schema`; some OpenAI-compatible routers accept `json_object` but reject
the strict form.

If a provider rejects the strict format for that reason (for example HTTP 400
with an unsupported `response_format`/`json_schema` message), the gateway
retries the request once in `json_object` mode and records both attempts in the
call record and debug log: provider, role, failure class, and HTTP status. An
unrelated 400 does not trigger the fallback. Pydantic validation remains the
final gate in both modes, so a schema-valid JSON object with a missing field
still fails as an invalid response.

`doctor` verifies that every required role resolves, that the provider supports
JSON output and enough context, and reports per role whether structured output
will be strict `json_schema` or `json_object`. Use `--no-probe` to skip the
probe. `review` repeats the key and capability checks before the first model
call; a missing key or unsupported JSON output exits with code 2 before any
token is spent.

By default a provider must expose an OpenAI-compatible
`POST /chat/completions` endpoint (the client builds it from `base_url`). Set
`api_format = "anthropic"` to use the Messages API instead; see
[Anthropic-compatible providers](#anthropic-compatible-providers). Roles are
`classifier`, `extractor`, and `reviewer`, plus the optional `vision` role used
only with `--vision`; a role may name its own provider and model, otherwise
`default_provider` applies.

### Anthropic-compatible providers

`api_format` selects the wire format per provider. It defaults to `"openai"`,
so every existing TOML keeps working. With `api_format = "anthropic"` the
client posts to `{base_url}/messages` with the `x-api-key` and
`anthropic-version: 2023-06-01` headers. `base_url` must include the version
segment; the client ignores a trailing slash and appends `/messages`.

```toml
[[providers]]
id = "anthropic"
base_url = "https://api.anthropic.com/v1"
api_key_env = "AIVONY_ANTHROPIC_KEY"
api_format = "anthropic"
tier = "paid"
supports_json = true
supports_json_schema = false
supports_vision = true
supports_tools = false
max_context = 200000
max_output_tokens = 8192

[roles.vision]
provider_id = "anthropic"
# Replace with the model ID the provider publishes today.
model = "claude-sonnet-4-5"
```

```bash
export AIVONY_ANTHROPIC_KEY=...   # never commit or paste the key
export AIVONY_OPENROUTER_KEY=... # the required roles stay on openrouter
uv run aivony review examples/mini_paper --vision \
  --out ~/.aivony/out/vision
```

The context and output values in the block are conservative caps, not a
promise: adjust them to the limits the provider publishes for the model you
choose. The example assigns only `roles.vision` to the Anthropic-compatible
endpoint, so the three required roles stay on `openrouter` and the command
above needs both keys. If you move the required roles as well, export only the
keys those providers use. Set `max_output_tokens` explicitly for `api_format =
"anthropic"`: when neither the request nor the provider sets a cap, the
transport falls back to 4096 tokens, which can truncate a long dossier and
surface as invalid JSON (the error then names the truncation at `max_tokens`).
`doctor` reports the optional vision role without blocking, and `review
--vision` checks `supports_vision`, `supports_json`, and
`max_context >= 4096` before the first image.

**What "Anthropic-compatible" means.** Any endpoint that implements the same
Messages API contract (`POST {base_url}/messages`, `x-api-key`,
`anthropic-version`) is accepted in principle. The example uses the official
Anthropic endpoint; this repository does not verify third-party
implementations, so do not assume an untested proxy works. The model ID is
supplied by the provider and changes over time: copy the current ID into the
role instead of treating the example as permanent.

**Supported and unsupported.** Text, prompt-driven JSON, and base64 image input
are supported. The Messages API has no `response_format`, so structured roles
still need `supports_json = true`: the prompts embed the schema and ask for
JSON, and the returned text is parsed and validated locally. Tools and strict
JSON schema are not supported on this wire format in this version: a provider
with `api_format = "anthropic"` and `supports_tools = true` or
`supports_json_schema = true` fails capability validation with an actionable
message, and a tool request never reaches the network. Keep both `false`.

**Keys and cost.** `api_key_env` is mandatory and environment-only; the key is
never written to the TOML, the run database, a log, a call record, or an error.
`pricing.json` has no verified Claude row in this version, so those attempts
report cost `unavailable` (`cost_* = null`), never an invented `0`. Add a row
only with the provider's public price and its source URL.

## Prices and cost

Cost is data, not code. The committed [`pricing.json`](pricing.json) holds one
row per provider, model, tier, and effective date:

```json
{
  "provider_id": "openrouter",
  "model": "qwen/qwen4-35b-a3b",
  "tier": "paid",
  "effective_from": "2026-12-08",
  "input_usd_per_mtok": 0.024,
  "cached_usd_per_mtok": 0.0012,
  "output_usd_per_mtok": 0.144,
  "reasoning_usd_per_mtok": 0.144,
  "image_usd_per_mtok": 0.024,
  "source_url": "https://openrouter.ai/qwen/qwen4-35b-a3b",
  "retrieved_at": "2026-12-09"
}
```

The lookup uses the configured model first, then the model version returned by
the provider, then an exact alias (for example a dated snapshot to its base
model). It picks the latest row not after the run date. A generic router such as
`openrouter/auto` is deliberately absent: its real model is only known after the
call, so the attempt is priced from the returned model when possible and marked
unavailable otherwise. No code contains a fallback price.

Each attempt records two independent numbers:

- `cost_free_usd` is what the configured provider tier pays. A free tier
  records a measured `0.0` even when the table has no free row; a paid tier
  needs its paid row, otherwise the value is `null`.
- `cost_paid_usd` is the paid-equivalent price of the same usage. It is never
  added to the free value.
- `null` means unavailable, never zero. A measured `0.0` is reserved for a free
  tier, a cache hit, or usage that consumed no billable tokens.
- A cached response records zero provider cost and sets `cache_hit` in the call
  record. The real client caches one JSON entry per provider, model, prompt
  hash, schema version, and temperature under
  `<data_root>/cache/responses/`; a hit makes no provider request. The mock
  client never uses the cache.

`plan` estimates paid-equivalent cost from the same table. It assumes three
calls per paper, splits the parsed-token estimate across the required roles,
adds 800 output tokens per call, and assumes zero cached, reasoning, and image
tokens. The `cost_note` states the assumption. If any required role has no paid
price, the per-paper and collection estimates are `null` and the note names the
roles; `doctor` reports the same roles as a warning and still exits successfully.
A row whose `effective_from` is older than `freshness_days` (180 by default) is
reported as stale but still used, so the plan never silently presents old data
as current.

Paper records store the sum of `cost_paid_usd` in `papers.cost_usd`. If one call
in the paper is unpriced, the paper total is `null` (partial) instead of a
misleading sum; the per-call rows keep the known free and paid values. The run
database is the machine-readable surface; `index.md` and `run_log.json` are
projections of the same rows.

To price a different model, add a row with its public per-million prices, source
URL, and retrieval date, then point the role at that model. The example
configuration uses `openrouter/auto`, which intentionally has no row; replace it
with a concrete priced model (for example `qwen/qwen4-35b-a3b`) to get an
estimate. `AIVONY_PRICING` points the loader at another table, which is useful
for an offline or institutional price list; a missing or malformed table never
blocks a run, but every cost is then reported unavailable.

The committed rows were checked on 2026-12-09 against the official DeepSeek,
Gemini, Anthropic, and OpenAI pricing pages, against OpenCode Console
(`https://opencode.ai/console/models`), and against OpenRouter's public model
list (`https://openrouter.ai/api/v1/models`). The table uses the `deepseek`,
`gemini`, `anthropic`, `openai`, and `opencode` provider IDs; a provider's `id`
in the configuration must match its `provider_id` here. Prices change without
notice: treat `pricing.json` as data to refresh, not as a billing guarantee.
The example `anthropic` provider has no verified row: its calls report cost
`unavailable` until a row with the provider's public price and source URL is
added.

## Environment variables

Names only; see [`.env.example`](.env.example).

| Variable | Purpose |
| --- | --- |
| `AIVONY_CONFIG` | Path to the TOML configuration file (default `~/.aivony/config.toml`) |
| `AIVONY_DATA_ROOT` | Run databases when the config does not set `data_root` (default `~/.aivony`) |
| `AIVONY_OUT` | Output root when the config does not set `out_root` (default `~/.aivony/out`); `review` uses it as the default parent for its run directory |
| `AIVONY_MANIFEST` | Optional `sources.csv` manifest path |
| `AIVONY_MOCK_RESPONSES` | Recorded responses used by `--mock` |
| `AIVONY_PRICING` | Price table path when it is not the committed `pricing.json` |
| `AIVONY_<PROVIDER>_KEY` | Key named by a provider's `api_key_env` |
| `AIVONY_ANTHROPIC_KEY` | Key for the example `anthropic` provider; needed only when a role uses it (the example `vision` role) |

## Output tree

```text
<data-root>/runs/<run_id>/run.sqlite     # run manifest, spans, claims, calls, events
<data-root>/cache/responses/*.json       # content-addressed provider responses
<data-root>/rate_limits/*.json           # persisted daily request/token counters
<run-dir>/
  <paper_id>/
    dossier.md
    dossier.json                          # canonical artifact
    validation.json                       # only when the linter rejects the dossier
    executions.json                       # optional; only when the paper recorded executions
  index.md                                # one row per input paper
  collection_summary.md                   # conflicts, shared data, further evidence
  run_log.json                            # store projection of models, tokens, cost
  debug.json                              # only with --debug; indented for reading
  debug.jsonl                             # only with --debug; one event per line
```

`<run-dir>` is the `--out` directory when given; otherwise it is
`<out_root>/<folder>-<YYYYmmdd-HHMMSS>-<hex>`. `out_root` comes from the config,
then `AIVONY_OUT`, then `~/.aivony/out`. Publication is per paper
and atomic: a failed paper is written as a `failed` system record with no
verdicts while the other papers are still published. The linter validates the
raw record with placeholders intact before publication; repair only expands
those placeholders for the published JSON and Markdown. A rejected dossier is
replaced by that failed record plus `validation.json`.

`executions.json` is an optional sibling of the dossier pair: it is published
atomically with them only when the paper recorded at least one code execution,
and it stays absent otherwise. It is local, contains bounded code and redacted
output from the paper, and does not alter the dossier content, verdicts, policy,
run log, or exit codes. Runs published before it existed still load and report
execution results as not available.

### Collection artifacts

The three run-level artifacts are written after every per-paper publication
pass, including partial runs:

- `index.md` lists **every** input paper, including failed and not-reviewed
  ones. Each row has the paper ID, title when known, status, failure reason,
  recommendation and confidence, the three verdict counts, execution status,
  excluded-file count, validation status, elapsed time, and cost. The heading
  uses the run name when present (`# Paper index: <name> (<run_id>)`) and the
  run ID otherwise. A value the run did not measure says `unavailable`; it is
  never shown as a measured zero.
  Markdown and UI views show the reviewer's exact confidence percentage with
  the level derived from it, for example `55% (medium)`; `dossier.json` keeps
  both `confidence_percent` and the derived `low`/`medium`/`high` enum. The
  percentage is a confidence score, not a calibrated probability.
- `collection_summary.md` covers cross-paper conflicts, shared data inputs, and
  further evidence needed. Conflicts and shared data are derived from the stored
  dossiers, input hashes, and the manifest, not from free model prose. Every
  assertion names its papers, claims, and locators, or is explicitly marked as
  inference with a reason. Fewer than two successful dossiers makes the summary
  `not_assessed`; it never invents cross-paper findings.
- `run_log.json` is generated from SQLite (`runs`, `papers`, and `model_calls`).
  It carries the optional run name, the schema, pipeline, policy, and prompt
  versions; provider and role assignments; one record per model attempt with
  role, provider, configured and returned model, prompt hash, token categories,
  finish reason, failure class, latency, retry count, and free/paid cost; one
  record per paper (including its `elapsed_ms` when measured); and the run
  totals. It contains no API key and no prompt text.

The collection summary makes at most one optional `summarizer` call per run.
If the role is not configured, does not resolve, or the call fails, the
service publishes deterministic prose and records
`summary.summarizer.status = "deterministic_fallback"` with the reason in
`run_log.json` and in the summary header. The run does not fail because the
summarizer is unavailable. The run-log schema is committed at
[`schemas/run_log.schema.json`](schemas/run_log.schema.json) and checked for
drift.

### Quarantine and held releases

Prohibited material (corrections, errata, retractions, commentaries, peer
reviews, replications, and published re-analyses) is quarantined and never
enters the visible manifest. An ambiguous page or span is **held** instead:
it stays out of the manifest until a person records an explicit release
decision. Held records keep a deterministic ID (`H1`, `H2`, ...) and, for a
held span, the span ID:

```bash
# See the held IDs and hashes recorded in the run events.
uv run aivony release-held --run ~/.aivony/out/mini_paper-20260102-030405-ab12 --held H1 \
  --actor reviewer --reason "checked the ambiguous correction header manually"

# A held span can be released directly.
uv run aivony release-held --run <run-dir> --span S7 --json
```

A release re-parses the paper from the input root recorded by the run,
re-classifies the source with the release override, and refuses any label the
deny overrides still prohibit. A held record is an ambiguity, not a permission:
a correction, retraction, or commentary is never released. On success the run
stores a new immutable `manifest_versions` row (the previous version stays
reconstructible), re-reviews **only** the affected paper, and atomically
replaces its dossier. The dossier metadata records the release actor, the held
or span ID, and the old and new manifest hashes. A failed or invalid re-review
keeps the previous dossier and active manifest. The command exits `0` on
success, `2` for an unknown or refused release, `3` when the re-review fails,
and `4` when the new dossier fails validation; `--json` writes one document.
Runs created before manifest versions existed are legacy and must be reviewed
again before a release.

The gateway's `quarantine_texts` guard is armed during every run: the pipeline
keeps the exact quarantined page or span bodies in memory and attaches them to
every extractor, classifier, and reviewer request. The gateway refuses a
request that contains one before any network call and records only the failure
class and prompt hash. The bodies are never written to an event, the database,
the debug log, or a dossier.

### Resilience: context, cache, resume, and budgets

A paper can be too large for the reviewer provider's context even when the PDF
is small. Before the reviewer call, the service estimates the assembled request
plus an output reserve against `provider.max_context` and
`too_long_threshold` (90% by default). When the request exceeds that threshold,
`--on-too-long` selects the behavior:

- `ask` (the default only on an interactive stdin) prompts once per paper;
  without a TTY the effective default is `stop`.
- `stop` publishes a valid `too_long` system record. It lists
  `sections_not_assessed` and carries no claims, verdicts, or recommendation for
  the sections it did not read; the other papers continue and the run exits `3`.
- `summarize` sends only a deterministic extract (abstract, headings, table
  captions, and figure captions) to the reviewer. The record still has
  `status=too_long`, keeps the missing sections explicit, and caps the
  recommendation confidence percentage at 69 (`medium`). It also exits `3`.

The effective too-long policy is recorded in the run manifest and in the CLI
output.

Every successful real-provider response is cached under
`<data_root>/cache/responses/`. Entries are atomic JSON files keyed by provider,
model, prompt hash, schema version, and temperature; they never contain the
prompt or a key. A corrupt entry is treated as a miss and replaced. Cache hits
are recorded with `cache_hit=true`, zero provider cost, and no network request.

A run can bypass that cache explicitly. `review --no-cache` builds the real
client with the cache disabled, and the UI New run form offers a **Use response
cache** switch, off by default, that disables the cache when turned off. A
bypassed run does not create, read, or write `<data_root>/cache/responses/`:
every request reaches the provider. The rate limiter, the budget, and the
deadline still apply. `--resume --no-cache` keeps the resume semantics: papers
already published as `ok` are skipped, and the pending papers are re-evaluated
without reading the cache.

The CLI prints `cache hits: N` after every run, and the run page shows the same
count (or "no cache hits"; a previous run loaded from history shows
`unknown` because its published files do not record the count). A hit replays a
recorded response, makes no model call, and spends no tokens, so a run can
finish in under a second and still be correct. Use `--no-cache` when a fresh
provider call is needed.

`--resume <run-dir>` reuses the existing `run.sqlite` and output directory. It
validates the run ID, takes the lock, skips papers whose stored
`validation_status` is `ok` and whose dossier still exists, retries failed
papers, and continues missing ones. It publishes each paper at most once, and
regenerates `index.md`, `collection_summary.md`, and `run_log.json` at the end.
The run keeps the name recorded at its first start; a `--name` passed with
`--resume` is ignored and never renames the run. Without `--resume`, a
non-empty output directory or an existing run database is still refused.

`--max-requests`, `--budget-usd`, and `[budget].deadline_seconds` stop the run
before starting work that would exceed them. A stop writes the completed
results, records `stopped_by_budget` or `stopped_by_deadline` in the run store
and result, prints the resume command to **stderr** (stdout stays one JSON
document with `--json`), and exits `3`. A paid call whose price is unknown is
not assumed to cost zero: with a configured budget the run stops and reports the
uncertainty instead of starting it.

Provider limits are optional per `[[providers]]` entry: `rpm`, `tpm`, and `rpd`.
The gateway uses a token bucket for RPM/TPM, persists the daily RPD counter under
`<data_root>/rate_limits/`, honors `Retry-After`, adds jitter, and caps retries.
Without configured limits the gateway makes the same calls as before. `plan`
warns when its estimate does not fit the remaining quota, and `doctor` reports
an exhausted quota before a run spends anything.

```bash
# Too large for the configured reviewer: publish an honest partial record.
uv run aivony review examples/mini_paper --on-too-long stop --out "$OUT"

# Force a fresh provider call: no cache read, no cache write.
uv run aivony review examples/mini_paper --no-cache --out "$OUT"

# Stop after one request, then continue the same run later.
uv run aivony review examples/mini_paper --out "$OUT" --max-requests 1
uv run aivony review examples/mini_paper --resume "$OUT"
```

### Debug

When a dossier is rejected (exit code `4`), add `--debug` to keep the pipeline
events, the raw model response, and the pre-lint dossier in the run directory:

```bash
OUT="$HOME/.aivony/out/debug-$(date +%s)"
uv run aivony review examples/mini_paper --out "$OUT" --debug
cat "$OUT/debug.json"
```

`debug.json` holds the whole event list, indented for reading
(`{"events": [...]}`). `debug.jsonl` carries the same events as one JSON object
per line for scripts and `jq`. Each event has `ts`, `event`, `paper_id`, and
`data`. For a rejected dossier the useful events are `review_response` (the
reviewer JSON), `dossier_review` (the reviewed record before synthesis),
`synthesis` (the policy changes, or `{"changed": false}`), `dossier_pre_lint`
(the record after synthesis, with placeholders intact, before lint and repair),
and `validation` (the linter report, also written to
`<paper_id>/validation.json`). `--debug` prints both paths to stderr. The logs
are local, may contain paper and model text, and are not committed.

## Policy synthesis

The reviewer model proposes verdicts, per-claim evidence confidence, and a
recommendation with an integer confidence percentage (0–100); it does not have
the last word. After the review and before lint, `review.synthesize` applies the
versioned Review Policy deterministically:

- a `Verified` verdict with no evidence, with only a vision transcription, or
  without a matrix row for its claim type, evidence tier, and basis becomes
  `Cannot be assessed` with the matching reason code; resolvable evidence
  references are kept for audit;
- each verdict's `evidence_confidence` is mapped from the cited tiers, and its
  rationale is rewritten only when the value changes. The per-claim level stays
  in `dossier.json`; it is not rendered in `dossier.md`;
- when a main claim's verdict **value** changes, the recommendation decision is
  recomputed with `policy.recommendation_for`; the reviewer's confidence
  percentage is preserved and capped at the maximum of the implied level
  (`low` at most 39, `medium` at most 69, `high` at most 100), and the cap is
  recorded in `metadata.synthesis.recommendation_confidence`. The summary is
  replaced with a deterministic policy summary, and each downgraded claim gets
  a `missing_information` reporting gap. A new gap alone can also move an
  all-verified paper from `Accept` to `Minor revision`, and it caps the
  percentage the same way;
- a change only to a claim's `evidence_confidence` is recorded with
  `reason="confidence_recomputed"`; it does not recompute the recommendation or
  regenerate the summary;
- every `missing_information` gap produces one question for the authors, with
  `basis_refs` to the gap, claim, and evidence spans. Existing questions that
  already reference the gap are reused, and a second pass adds nothing.

The linter then validates the synthesized record. Synthesis never adds evidence,
changes a claim type, touches checks, or repairs non-policy failures such as an
unknown placeholder. Every change is recorded in `metadata.synthesis` (policy
version, prior and new verdict and confidence per claim, whether a change was
only a recomputed confidence, whether the summary was regenerated, whether the
recommendation was recomputed, the recommendation confidence cap when one was
applied, and the gap ids whose author questions were added), so the audit is in
the dossier itself. A second
pass makes no changes, and the committed mock dossier is unchanged because its
claims already satisfy the matrix and it has no gaps. The linter checks the
recommendation percentage, its derived level, and its rationale; it does not
reject a percentage because it differs from the deterministic recommendation
rubric, since the decision is validated separately.

## Deterministic data checks

After the reviewer call and before synthesis, the pipeline inspects the paper's
visible data with a closed set of five deterministic templates. The stage makes
no model call, runs no code, and uses no network or new dependency:

- `row_count` compares a claimed number of rows, records, or observations with
  a sheet's exact row count;
- `column_sum` sums one numeric column over a complete bounded preview;
- `rate_n_over_n` recomputes a rate or percentage from a binary column and, when
  the claim records an `n/N` fraction, requires that same numerator and
  denominator;
- `group_comparison` recomputes a named group's mean (or the difference between
  two named groups) from a categorical and a numeric column;
- `reported_delta` recomputes the mean per-row change between two numeric
  columns.

Each result records its template, input file and sheet, columns, computed and
reported values, status, evidence tier, source kind, basis code, and a
`sheet_cell` locator with the stored text hash. Matching is conservative: a
claim is checked only when a single structural candidate can satisfy it or a
named column disambiguates it. Several plausible candidates become
`no_template` with the candidates recorded in `inputs`; a claim with a truncated
preview can be *supported* by a match but never contradicted by one. The default
tolerance is 1% and applies only to values that were plausibly rounded
(decimals or percentages); integer counts are exact.

At most two checks run per paper (`caps.data_checks_per_paper`); further
executable candidates are recorded as `not_run` with reason `cap_reached`.
Statuses are honest: `ok`, `not_run`, `failed`, `no_template`, and
`execution_disabled`. A matching `ok` check adds evidence and may upgrade a
`Cannot be assessed` claim only when its tier and basis satisfy the Review
Policy matrix. A mismatch becomes `Contradicted` only for `author_data`,
`processed_data`, or `independent_data`; weaker tiers stay data-integrity
findings. A claim that depends on a check that did not run becomes
`Cannot be assessed` with the check status as the reason, and the recommendation
confidence percentage is capped at 69 (`medium`) whenever a policy pass
recalculates the recommendation (a main value change, a new gap, a check result,
or `too_long`). The check stage itself runs no script; a code-dependent claim
without an opt-in execution keeps `execution_disabled`.

Results are stored in the `check_results` table (keyed by
`run_id, paper_id, check_id`) and rendered in the dossier's data and code
section. The linter rejects an `ok` result without a resolvable stored evidence
reference, a non-ok result that carries a locator or evidence, an unknown
template, and any result whose locator points at quarantine.

`--no-checks` disables the stage. Candidate claims are still recorded as
`not_run` with reason `user_disabled`, their verdicts are not upgraded, and the
data and code section keeps the plan with an explicit note. Checks are on by
default:

```bash
uv run aivony review examples/mini_paper --mock --no-checks
```

## Exit codes

| Code | Meaning |
| --- | --- |
| `0` | Every paper produced a lint-clean dossier |
| `2` | Configuration, key, preflight, resume, or output-directory error |
| `3` | A paper failed, is too long, or the run stopped on budget, deadline, or user request |
| `4` | A dossier failed validation |

## Limitations of this slice

- No `inspect` command. The optional browser UI (`aivony ui`) is local-only and
  read-mostly; the optional `aivony desktop` command wraps that same UI in a
  native window instead of implementing a second one. A separate index/failure
  screen is not implemented yet; settings are implemented (see Settings above).
- No web search or recursive citation chasing: the resolver is opt-in, reads
  only in-scope identifiers from visible text, follows at most one allowlisted
  redirect, and never fetches a resource inside another resource. Figures are
  cited by caption only unless the run passes `--vision`; figure-body claims
  otherwise become `Cannot be assessed` with `vision_disabled`.
- The collection summary is `not_assessed` when fewer than two papers produce a
  dossier. The `summarizer` role is optional; without it the summary uses
  deterministic prose and the run continues.
- Code execution is opt-in and off by default (`execution_policy = "disabled"`).
  Deterministic checks run on visible CSV/workbook data without executing
  anything; without `--allow-exec`, no sandbox or subprocess runs a paper's
  script, and a claim that can only be checked by running one records
  `execution_disabled`, never a fabricated check.
- Each paper is reviewed independently. A partial run can be continued with
  `--resume <run-dir>`; the run database is the only checkpoint.
- The mock path needs no key. Reviewing a paper from the local collection, kept
  outside the repository, requires a configured provider and its key; without
  it the run reports the missing variable and does not fabricate a dossier.
- Anthropic-compatible providers are supported for text, prompt-driven JSON,
  and vision only. Tools and strict JSON schema are rejected at preflight, and
  cost is `unavailable` until `pricing.json` has a verified row for the model.
- A paper may ship several visible PDFs (the article plus PDF supplements).
  Each PDF keeps its own 1-based page numbering and relative path; parse
  quality, page citations, and table/figure IDs are keyed per file, so a
  supplement page 1 and the article page 1 do not collide. Locators always
  name the file, so a citation can point into a supplement table.
- Rendered quotes are capped at 25 words; bounding boxes stay in JSON only.
  Instruction-like spans and warnings are reported in the dossier metadata and
  in the `## Safety flags` section.
- The final five-paper collection run is **pending / blocked**: `AIVONY_API_KEY`
  was absent during packaging. There is no measured collection time or cost yet.
- The archived measured cost is **unavailable**, not zero: it was recorded
  before [`pricing.json`](pricing.json) had `opencode` rows. The table now has
  OpenCode Console prices, so a new run is priced.
- `plan` underestimates paper-01 input tokens by 3.09× and total tokens by
  4.61×; do not treat the five-paper estimate as a measured budget.
- The quality score is a **pre-change** baseline (2.57 / 5.0). The final score
  and the two prompt iterations are pending.
- The hardware used for the measured run is not recorded (`unknown`).
- Older real output directories do not contain `run_log.json`; newer runs do.
  The final collection run must publish it.

## Submission documents

| Document | Contents |
| --- | --- |
| [`docs/FAILURE.md`](docs/FAILURE.md) | The real `df06` overclaim, its locators, the linter rejection, the root cause, and the residual risk |
| [`docs/RUN_DETAILS.md`](docs/RUN_DETAILS.md) | Provider, models, roles, commands, paper-01 metrics, collection plan, cost caveat |
| [`docs/QUALITY_RUBRIC.md`](docs/QUALITY_RUBRIC.md) | Seven criteria, 1–5 descriptors, 4.0 threshold, scoring method |
| [`docs/QUALITY_SCORE.md`](docs/QUALITY_SCORE.md) | Pre-change 2.57 score, per-criterion justification, pending iterations |
| [`docs/WRITEUP.md`](docs/WRITEUP.md) | Kaggle Writeup draft with every required disclosure |
| [`docs/VIDEO_SCRIPT.md`](docs/VIDEO_SCRIPT.md) | 3–5 minute script and shot list |
| [`docs/SUBMISSION.md`](docs/SUBMISSION.md) | Pass/fail/pending checklist and the pending real calibration command |
| [`scripts/check_submission.py`](scripts/check_submission.py) | Link, key, tracked-data, and mock-quickstart checks |

## Video

The video is not recorded yet. The script and shot list are in
[`docs/VIDEO_SCRIPT.md`](docs/VIDEO_SCRIPT.md); the link below is a placeholder
until it is uploaded and set to "anyone with the link":

- **Video:** `TODO`

Before submission, record the offline demo, show the dossier, the evidence and
locators, quarantine, the linter/policy, the collection artifacts, run details,
and the documented failure. Then replace this placeholder and the one in
[`docs/WRITEUP.md`](docs/WRITEUP.md), and run
`uv run python scripts/check_submission.py --strict`.

## Design

See [`docs/design/aivony.md`](docs/design/aivony.md) for the architecture,
policy, data model, and milestone plan. Competition rules and data format live
in [`docs/competition/`](docs/competition/).

## License

MIT. Dependency licenses and data credits are in
[`CREDITS.md`](CREDITS.md).
