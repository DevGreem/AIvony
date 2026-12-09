# Credits and licenses

AIvony is MIT-licensed (see [`LICENSE`](LICENSE)). This file lists the direct
dependencies, their licenses, and their role in the pipeline, plus data and
model-provider credits. Transitive dependencies are pinned in `uv.lock`; their
licenses are compatible with the direct dependencies below.

## Runtime dependencies

| Package | License | Role |
| --- | --- | --- |
| `pypdfium2` | Apache-2.0 (bundles PDFium, BSD-3-Clause) | PDF page text and character boxes |
| `pdfplumber` | MIT | Table and caption extraction |
| `openpyxl` | MIT | `.xlsx` workbooks |
| `xlrd` | BSD-3-Clause | `.xls` workbooks |
| `rdata` | MIT | R data files (`.rda`, `.rdata`) |
| `pydantic` | MIT | Frozen domain and response models |
| `typer` | MIT | CLI application surface |
| `rich` | MIT | CLI progress and tables |
| `openai` | Apache-2.0 | OpenAI-compatible model gateway client |
| `httpx` | BSD-3-Clause | HTTP transport used by the gateway |

Direct transitive libraries include `pdfminer.six` (MIT), Pillow (MIT-CMU /
HPND), `charset-normalizer` (MIT), `numpy` (BSD-3-Clause), `pandas`
(BSD-3-Clause), `xarray` (Apache-2.0), and `cryptography` (Apache-2.0 /
BSD-3-Clause). `pandas`, `numpy`, and `xarray` come in through `rdata`. Check
`uv.lock` for the exact resolved set.

## Development dependencies

| Package | License | Role |
| --- | --- | --- |
| `pytest` | MIT | Offline test suite |
| `ruff` | MIT | Linting and formatting |
| `pyright` | MIT | Static type checking (CLI) |
| `reportlab` | BSD-3-Clause | Deterministic synthetic fixture generator |
| `xlwt` | BSD-3-Clause | Legacy `.xls` test fixtures |

## Optional browser UI

| Package | License | Role |
| --- | --- | --- |
| `nicegui` | MIT | Local browser UI, installed only with the optional `ui` extra |

NiceGUI pulls in FastAPI/Starlette, Uvicorn, Markdown2, and python-socketio;
their licenses are compatible and the resolved versions are in `uv.lock`. The
core install does not include NiceGUI.

## Optional desktop shell

| Package | License | Role |
| --- | --- | --- |
| `pywebview` | BSD-3-Clause | Optional native window over the local browser UI |
| `bottle` | MIT | pywebview's internal HTTP server dependency |
| `proxy_tools` | MIT | pywebview helper dependency |
| `typing_extensions` | PSF-2.0 | pywebview typing dependency |
| `pythonnet` | MIT | Windows WebView2/.NET bridge, installed only on Windows |
| `PyObjC` (`pyobjc-core`, `pyobjc-framework-*`) | MIT | macOS Cocoa/WebKit bridge, installed only on macOS |

`pywebview` is pinned in the optional `desktop` extra and resolved in
`uv.lock`; the core install and the `ui` extra do not include it. The platform
rendering engine is supplied by the operating system and is not redistributed
here: WebView2 on Windows, WebKit/WKWebView on macOS, and GTK 3 plus WebKitGTK
4.x on Linux. On Linux, pywebview also needs PyGObject (`gi`,
LGPL-2.1-or-later) importable by the interpreter; the extra does not install it
because it is a system binding, and `aivony desktop` falls back to the browser
URL when it is missing. WebKitGTK is LGPL-2.1-or-later and is likewise a system
package.

## Optional sandbox runtime

Code execution is **off by default** and adds no Python dependency. When the user
passes `--allow-exec` and Docker is available, the sandbox runs the configured
image with `--network=none`; the default is `python:3.12-slim` from the Docker
Official Images project (Python-2.0 plus the Debian base image licenses). Docker
is detected, never required: without it the process tier uses the interpreter
already installed and the dossier discloses that the tier is not a security
boundary. No image or container runtime is vendored, bundled, or redistributed
by AIvony, and the offline mock path never needs either.

## Parsing stack and PyMuPDF

The runtime parsing stack uses PDFium through `pypdfium2` (Apache-2.0 with a
BSD-3-Clause PDFium core) and `pdfplumber` (MIT). **PyMuPDF is not a v1
dependency**; no AGPL-only parser is required at runtime.

## External resource providers

The optional resolver reads public metadata and content only from the hosts
listed in `src/aivony/resolve/allowlist.py`: Crossref and DataCite (DOI
metadata), GitHub (code repositories), Zenodo (records), NCBI GEO/SRA/dbGaP,
ArrayExpress/PRIDE through EMBL-EBI, and Synapse. Their metadata and content
remain subject to their own licenses and terms. AIvony stores fetched content
locally for review only, records the resource license when the provider exposes
one, and **does not redistribute fetched content** or include resource bodies in
dossiers. No provider is bundled and no credential or API key is used by the
resolver.

## Competition data

The paper collection, supplementary files, and manifests used to test AIvony
come from the AI Robotix hackathon competition data. They were published by
third parties and remain subject to their own licenses. **This repository does
not redistribute competition data**: `.ai/data/` and the legacy
`docs/competition/data/` path are git-ignored, and only the synthetic
`examples/mini_paper/` fixture is committed. Credit for the collection goes to
the competition organizers and the original paper authors.

## Model providers

AIvony calls OpenAI-compatible endpoints. The committed example configuration
references:

- **OpenRouter** (`https://openrouter.ai/api/v1`, free tier in the example) for
  the classifier, extractor, and reviewer roles.
- **OpenAI** (`https://api.openai.com/v1`) as an optional paid-tier provider
  entry in the example; no role uses it by default. The commented
  `[roles.vision]` example uses it with `gpt-4o-mini` for figure-region
  transcription when a run passes `--vision`.

The **measured** paper-01 run did not use the example configuration. It used
`opencode` at `https://opencode.ai/zen/v1` (paid tier) with these roles:

| Role | Model |
| --- | --- |
| `classifier` | `deepseek-v4.1-flash` |
| `extractor` | `deepseek-v4.1-flash` |
| `reviewer` | `deepseek-v4-pro` |

The key is read from `AIVONY_API_KEY`. The measured profile is recorded in
[`docs/RUN_DETAILS.md`](docs/RUN_DETAILS.md); the example file stays OpenRouter
because it is a portable, no-cost starting point. No key is stored in this
repository.

No provider is bundled or required for the offline mock path. Every model,
model version, and provider used in a run is recorded in the run manifest.
Users supply their own keys through environment variables named by
`api_key_env`; no key is stored in this repository.

## Price data

The rows in [`pricing.json`](pricing.json) were retrieved from OpenRouter's
public model list (`https://openrouter.ai/api/v1/models`) and are reproduced
only as provenance metadata: per-million-token prices, source URLs, and
retrieval dates. The rows were re-verified against the live list on 2026-12-09.
Prices belong to their providers, may change at any time, and are not a quote or
a billing guarantee. `openrouter/auto` has no row because its price depends on
the model the router selects.

There is **no `opencode` row** in the committed table. The measured run's
`cost_free_usd` and `cost_paid_usd` are therefore `NULL`, and both this
repository and the writeup report the cost as **unavailable**, never as zero.
To price the measured profile, add public per-million prices for the three
models with a source URL and retrieval date, or keep the honest unavailable
value. The test fixture `tests/fixtures/pricing_fixture.json` contains fictional
prices and is not a source of real data.

## Reused code and data

- The synthetic fixture is generated by `scripts/make_fixture.py` with
  `reportlab`; it contains no real paper text or competition data.
- PDFium is used through `pypdfium2`; table extraction uses `pdfplumber`'s MIT
  licensed implementation.
- Domain vocabulary, policy, and record schemas are original to this project.
