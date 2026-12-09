# AIvony

**Evidence-traced review of scientific papers:** every finding points to the
exact paper, page, table, file, and line behind it.

> Status: core review slice (M0–M1). The offline mock path needs no provider
> key. Only the mock dossier is committed as an expected artifact.

## Install

Requires Python 3.12–3.14 and [uv](https://docs.astral.sh/uv/).

```bash
git clone <repository-url> aivony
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
used for real providers, copy the example first; its three roles all use the
`openrouter` provider, so a real run only needs `AIVONY_OPENROUTER_KEY`:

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
- `plan` inventories the folder and estimates calls and tokens without calling a
  model. Cost is reported as unavailable (`pricing deferred`).
- `review` publishes one dossier pair per paper under `<out_root>/<paper_id>/`.
  `--out` is optional: without it the run directory is
  `<out_root>/<folder>-<YYYYmmdd-HHMMSS>-<hex>` (for example
  `~/.aivony/out/mini_paper-20261208-153012-a1b2/`). `out_root` comes from the
  configuration, then `AIVONY_OUT`, then `~/.aivony/out`.

> The output directory must be **new or empty**; this slice has no `--resume`.
> Remove a previous run directory before repeating the command. A path inside
> the git root is refused unless `--allow-in-repo` is passed, including the
> default when `out_root` points inside the repo: pass an `--out` outside it or
> use `--allow-in-repo`. The service also refuses to reuse a run ID whose
> database already exists under the data root.

The committed result of the mock run is
[`examples/expected_out/mini_paper/dossier.md`](examples/expected_out/mini_paper/dossier.md)
and its canonical
[`dossier.json`](examples/expected_out/mini_paper/dossier.json). The mock
responses live in `tests/fixtures/mock_responses.json`; `AIVONY_MOCK_RESPONSES`
can point `--mock` at another recording.

## Real provider

Copy the example configuration and edit it:

```bash
mkdir -p ~/.aivony
cp config.example.toml ~/.aivony/config.toml
# or: export AIVONY_CONFIG=/path/to/config.toml
```

The TOML file contains no secrets. Each provider names the environment variable
that holds its key through `api_key_env`. The committed example defines an
`openrouter` provider plus an optional, unused `openai` entry; all three roles
point to `openrouter`, so only `AIVONY_OPENROUTER_KEY` is required:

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

`doctor` verifies that every required role resolves, that the provider supports
JSON output and enough context, and runs at most one cheap probe. Use
`--no-probe` to skip it. `review` repeats the key and capability checks before
the first model call; a missing key or unsupported JSON output exits with code
2 before any token is spent.

The provider must expose an OpenAI-compatible `POST /chat/completions` endpoint
(the client builds it from `base_url`). Roles are `classifier`, `extractor`, and
`reviewer`; a role may name its own provider and model, otherwise
`default_provider` applies.

## Environment variables

Names only; see [`.env.example`](.env.example).

| Variable | Purpose |
| --- | --- |
| `AIVONY_CONFIG` | Path to the TOML configuration file (default `~/.aivony/config.toml`) |
| `AIVONY_DATA_ROOT` | Run databases when the config does not set `data_root` (default `~/.aivony`) |
| `AIVONY_OUT` | Output root when the config does not set `out_root` (default `~/.aivony/out`); `review` uses it as the default parent for its run directory |
| `AIVONY_MANIFEST` | Optional `sources.csv` manifest path |
| `AIVONY_MOCK_RESPONSES` | Recorded responses used by `--mock` |
| `AIVONY_<PROVIDER>_KEY` | Key named by a provider's `api_key_env` |

## Output tree

```text
<data-root>/runs/<run_id>/run.sqlite     # run manifest, spans, claims, calls, events
<run-dir>/
  <paper_id>/
    dossier.md
    dossier.json                          # canonical artifact
    validation.json                       # only when the linter rejects the dossier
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

The reviewer model proposes verdicts, evidence confidence, and a recommendation;
it does not have the last word. After the review and before lint,
`review.synthesize` applies the versioned Review Policy deterministically:

- a `Verified` verdict with no evidence, with only a vision transcription, or
  without a matrix row for its claim type, evidence tier, and basis becomes
  `Cannot be assessed` with the matching reason code; resolvable evidence
  references are kept for audit;
- each verdict's `evidence_confidence` is mapped from the cited tiers, and its
  rationale is rewritten only when the value changes;
- when a main claim changes, the recommendation is recomputed with
  `policy.recommendation_for` and `policy.recommendation_confidence`, the summary
  is replaced with a deterministic policy summary, and each downgraded claim gets
  a `missing_information` reporting gap. A new gap alone can also move an
  all-verified paper from `Accept` to `Minor revision`;
- every `missing_information` gap produces one question for the authors, with
  `basis_refs` to the gap, claim, and evidence spans. Existing questions that
  already reference the gap are reused, and a second pass adds nothing.

The linter then validates the synthesized record. Synthesis never adds evidence,
changes a claim type, touches checks, or repairs non-policy failures such as an
unknown placeholder. Every change is recorded in `metadata.synthesis` (policy
version, prior and new verdict and confidence per claim, whether the summary was
regenerated, whether the recommendation was recomputed, and the gap ids whose
author questions were added), so the audit is in the dossier itself. A second
pass makes no changes, and the committed mock dossier is unchanged because its
claims already satisfy the matrix and it has no gaps.

## Exit codes

| Code | Meaning |
| --- | --- |
| `0` | Every paper produced a lint-clean dossier |
| `2` | Configuration, key, preflight, or output-directory error |
| `3` | At least one paper failed the pipeline or has no dossier |
| `4` | A dossier failed validation |

## Limitations of this slice

- No UI, web app, or `inspect` command.
- No inspector/resolver loop and no vision: figures are cited by caption only;
  figure-body claims become `Cannot be assessed` with `vision_disabled`.
- No collection summary, index, or run log artifact.
- Data and code execution is disabled (`execution_policy = "disabled"`); the
  dossier records `execution_disabled` or `not_run`, never a fabricated check.
- Each paper is reviewed independently; a run directory is not resumable.
- The mock path needs no key. Reviewing a paper from the local collection, kept
  outside the repository, requires a configured provider and its key; without
  it the run reports the missing variable and does not fabricate a dossier.
- The slice targets **one visible PDF per paper**. A paper with more than one
  visible PDF (for example an article plus PDF supplements) is not supported
  yet: `parse_quality` records a page number per paper, not per file.
- The gateway's `quarantine_texts` guard is defense in depth and is not armed by
  the pipeline in this slice. The effective exclusion guarantee is the visible
  span manifest plus the linter.
- Rendered quotes are capped at 25 words; bounding boxes stay in JSON only.
  Instruction-like spans and warnings are reported in the dossier metadata and
  in the `## Safety flags` section.

## Design

See [`docs/design/aivony.md`](docs/design/aivony.md) for the architecture,
policy, data model, and milestone plan. Competition rules and data format live
in [`docs/competition/`](docs/competition/).

## License

MIT. Dependency licenses and data credits are in
[`CREDITS.md`](CREDITS.md).
