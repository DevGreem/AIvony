# Synthetic mini paper

This folder is a synthetic fixture for the AIvony test suite. It is **not a real
scientific paper**, and it contains no competition data. Everything in it is
fabricated to exercise the offline review pipeline.

The fixture covers PDF text and table extraction, figure captions, correction
detection, page quarantine, and prompt-injection handling.

## Files

- `paper.pdf` — three pages: a synthetic article page, a results page with a
  figure, and an embedded correction page.
- `supplements/correction.pdf` — a separate one-page correction supplement.
- `data/measurements.csv` — an eight-row synthetic dataset owned by the
  fixture authors.

## Regeneration

```bash
uv run python scripts/make_fixture.py
```

The generator is deterministic in content and rewrites these files in place.
