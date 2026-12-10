# AIvony

**Evidence-traced review of scientific papers:** every finding points to the
exact paper, page, table, file, and line behind it.

> Status: core review pipeline and optional browser UI. The offline mock path
> needs no provider key. A full six-paper collection run has been measured; see
> [Measured collection run](#measured-collection-run). Start with the
> [documented failure](docs/FAILURE.md) and the
> [run details](docs/RUN_DETAILS.md).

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

The full policy and design are in
[docs/design/aivony.md](docs/design/aivony.md).

## Install

Requires Python 3.12–3.14 and [uv](https://docs.astral.sh/uv/).

```bash
git clone https://github.com/DevGreem/AIvony.git
cd AIvony
uv sync --extra dev
```

Both entry points expose the same commands:

```bash
uv run aivony --help
uv run python -m aivony --help
```

The optional browser UI needs the `ui` extra; see
[Browser UI](#browser-ui-optional).

## Quickstart (offline, no key)

The mock path needs no configuration file. To exercise the same configuration
used for real providers, copy the example first; its three required roles all
use the `openrouter` provider, so a real run needs `AIVONY_OPENROUTER_KEY`:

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

## Measured collection run

The full six-paper collection was measured with the local `opencode` provider
and the run name `Final Execution`. Five papers published a validation-clean
dossier; one paper exceeded the model context and published an honest
`too_long` record. No paper was silently dropped.

| Field | Value |
| --- | --- |
| Run | `data-20261210-024243-e5b9` (`Final Execution`) |
| Papers | 6 input: 5 published, 1 `too_long`, 0 not reviewed |
| Wall time | **27m 51s** (1,670.7 s) |
| Model calls | **19** |
| Tokens | **305,808 prompt** (35,456 cached) + **111,167 output**; 95,402 reasoning |
| Cost | **unavailable in `run_log.json`**; author-reported under **$2** |
| Provider | `opencode` (`opencode-vision` and `opencode-blind`, paid) |
| Models | `deepseek-v4.1-flash` for classifier, extractor, inspector, and vision; `deepseek-v4-pro` for reviewer and summarizer |
| Validation | 5/5 published dossiers `ok`; the `too_long` paper kept `validation_status=ok` |
| Recommendations | 5 × **Major revision** (confidence 39–69%), 1 × `too_long` |

The archived pre-change paper-01 measurement and the per-role breakdown are in
[`docs/RUN_DETAILS.md`](docs/RUN_DETAILS.md).

## Browser UI (optional)

The browser UI is an optional extra:

```bash
uv sync --extra ui
```

Start it with:

```bash
uv run aivony ui --port 0
```

The command opens the default browser and prints a one-time URL such as
`http://127.0.0.1:<port>/__aivony/auth?token=...`. If the browser does not open,
click that URL.

## Submission documents

| Document | Contents |
| --- | --- |
| [`docs/FAILURE.md`](docs/FAILURE.md) | The documented failure and its root cause |
| [`docs/RUN_DETAILS.md`](docs/RUN_DETAILS.md) | Models, provider, time, cost, and run details |

## License

MIT. Dependency licenses and data credits are in
[`CREDITS.md`](CREDITS.md).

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
| `AIVONY_ANTHROPIC_KEY` | Key for the example `anthropic` provider; needed only when a role uses it |
