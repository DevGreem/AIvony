# Tasks

## 1. Dominio y política (W1 · `build-a`)

- [x] 1.1 Añadir `confidence_percent: int | None` (0–100, opcional) a `Recommendation`
  en `src/aivony/types/claims.py`, después de `confidence`.
- [x] 1.2 Subir el dossier `SCHEMA_VERSION` a `"2"` en `src/aivony/types/dossier.py`.
- [x] 1.3 En `src/aivony/policy.py`: subir `POLICY_VERSION` a `"2"`, añadir
  `CONFIDENCE_PERCENT_BANDS` (0–39 low, 40–69 medium, 70–100 high),
  `confidence_level(percent)`, `confidence_percent_cap(level)`,
  `capped_recommendation_confidence(percent, level)` y
  `CONFIDENCE_FALLBACK_PERCENT` (20/55/85).
- [x] 1.4 Actualizar `render_policy_table()` con la frase del contrato sobre el
  porcentaje; no tocar la matriz.
- [x] 1.5 Regenerar `schemas/dossier.schema.json` con `write_schema` y confirmar que
  `tests/test_schema.py` no detecta drift.
- [x] 1.6 Actualizar `tests/test_policy.py` (umbrales, cap, fallback, `POLICY_VERSION`),
  `tests/test_models.py` (`schema_version == "2"`, round-trip de
  `confidence_percent`) y `tests/test_schema.py`.
- [x] 1.7 Evidencia: `uv run pytest -q tests/test_policy.py tests/test_models.py tests/test_schema.py`.

## 2. Reviewer, prompt y fixture (W2 · `build-b`)

- [x] 2.1 Añadir `ReviewRecommendation` en `src/aivony/review/schema.py`
  (`decision`, `confidence_percent` 0–100, `rationale`, `basis_refs`) y usarlo en
  `ReviewResponse.recommendation`.
- [x] 2.2 Subir `PROMPT_VERSION` a `"2"` y añadir la regla del porcentaje a
  `_REVIEW_SYSTEM` en `src/aivony/review/prompt.py`.
- [x] 2.3 En `src/aivony/review/reviewer.py`: mapear `ReviewRecommendation` a
  `Recommendation` con el nivel derivado; actualizar `_policy_recommendation`
  (fallback 20/55/85) y `_recalculate_recommendation` (cap).
- [x] 2.4 En `src/aivony/review/too_long.py`: `_capped_recommendation` recorta el
  porcentaje a `medium` (≤69) y deriva el nivel.
- [x] 2.5 Añadir `confidence_percent` a la recomendación de
  `tests/fixtures/mock_responses.json` (55, nivel `medium`).
- [x] 2.6 Actualizar `tests/test_review.py` y `tests/test_strict_schema.py` para el
  nuevo schema y el mapeo. Incluir el rechazo de una recomendación con nivel en vez de
  porcentaje.
- [x] 2.7 Evidencia: `uv run pytest -q tests/test_review.py tests/test_strict_schema.py`.

## 3. Linter, síntesis y checks (W3 · `build-c`)

- [x] 3.1 `check_confidence`: exigir `confidence_percent` en dossiers v2, comprobar
  `confidence == confidence_level(percent)`, exigir rationale no vacía y eliminar la
  comparación con `recommendation_confidence`. Mantener intacta la regla por claim.
- [x] 3.2 `check_too_long`: exigir `confidence_percent <= 69` cuando exista.
- [x] 3.3 `synthesize`: calcular `main_value_changed` por cambio de valor; un cambio
  solo de confianza no recalcula recomendación ni resumen; conservar y recortar el
  porcentaje; registrar `metadata.synthesis.recommendation_confidence`; eliminar
  `_CONFIDENCE_SUMMARY`.
- [x] 3.4 `inspect/apply.py`: conservar y recortar el porcentaje al recalcular la
  recomendación; registrar el cambio en `metadata.checks.recommendation_confidence`.
- [x] 3.5 Actualizar `tests/test_linter.py`, `tests/test_synthesize.py` y
  `tests/test_checks.py`: porcentaje/level mismatch, porcentaje ausente, rationale
  vacía, contradicted main con porcentaje alto (no falla por confianza), cambio solo de
  confianza (no toca recomendación/resumen), cap 90→69 y 55→55.
- [x] 3.6 Evidencia: `uv run pytest -q tests/test_linter.py tests/test_synthesize.py tests/test_checks.py`.

## 4. Render, índice y servicio (W4 · `build-d`)

- [x] 4.1 Sustituir `confidence_band`/`confidence_label` por
  `confidence_display(percent, level)` en `src/aivony/render/confidence.py` y exportarlo
  en `src/aivony/render/__init__.py`.
- [x] 4.2 `markdown.py`: quitar la columna `Confidence` de la tabla de main claims y la
  línea `**Evidence confidence:**`; renderizar la recomendación como
  `<percent>% (<level>)`.
- [x] 4.3 `index.py`: añadir `recommendation_confidence_percent` a `IndexEntry`, usar
  `confidence_display` en la celda y actualizar el preámbulo con la nota de que el
  porcentaje es una puntuación de confianza, no una probabilidad calibrada.
- [x] 4.4 `service/review_service.py`: poblar
  `recommendation_confidence_percent` desde la recomendación del dossier.
- [x] 4.5 Actualizar `tests/test_render.py` (formato, ausencia de confianza por claim,
  fallback legacy, índice) y `tests/test_service.py` (fixture con porcentaje, índice).
- [x] 4.6 Evidencia: `uv run pytest -q tests/test_render.py tests/test_service.py`.

## 5. Ejemplos y documentación (W5 · `build-e`)

- [x] 5.1 Regenerar/editar `examples/expected_out/mini_paper/dossier.md`,
  `examples/expected_out/mini_paper/dossier.json` y `examples/expected_out/index.md` con
  el nuevo formato (`55% (medium)`; JSON con `confidence_percent`).
- [x] 5.2 Actualizar `README.md`: colección (formato del índice y la nota de que el
  porcentaje es una puntuación de confianza, no una probabilidad), política (la
  confianza de la recomendación es un porcentaje del reviewer; la confianza por claim no
  se renderiza) y el cap de `too_long`.
- [x] 5.3 Actualizar `docs/QUALITY_RUBRIC.md` (criterios 3 y 7) y `docs/FAILURE.md`
  (la sección histórica puede conservar los findings del run viejo; la sección "Fix in
  the current tree" describe el nuevo comportamiento).
- [x] 5.4 Actualizar `docs/WRITEUP.md`, `docs/VIDEO_SCRIPT.md` y
  `docs/design/aivony.md` (Confidence, tipos, pipeline, linter).
- [x] 5.5 Actualizar `docs/KNOWN_BUGS.md`: marcar el caso confidence-only como resuelto
  por este cambio.
- [x] 5.6 Evidencia: `uv run pytest -q tests/test_end_to_end.py` y revisar que ningún
  documento describa las bandas como comportamiento actual.

## 6. Integración y verificación (W6 · `build-f`)

- [x] 6.1 Actualizar `tests/test_end_to_end.py` (mock inline y expectativas) y
  `tests/test_collection.py` (fixture de `Recommendation` con porcentaje).
- [x] 6.2 Buscar fixtures o constructores residuales de `Recommendation` sin
  `confidence_percent` en `tests/` y corregirlos.
- [x] 6.3 Ejecutar `uv run pytest -q` completo y corregir solo errores de integración,
  sin cambiar el contrato.
- [x] 6.4 Ejecutar `uv run ruff check .` y `uv run pyright`.
- [x] 6.5 Ejecutar `uv run openspec validate recommendation-confidence-percent --strict`
  y `uv run openspec validate --all --strict`.
- [x] 6.6 Evidencia: salida de los cinco comandos en el informe.

## 7. Revisión (W7 · `reviewer`)

- [x] 7.1 Revisar el diff integrado por severidad: contrato, regresiones, tests
  ausentes, documentación desactualizada.
- [x] 7.2 Reportar cualquier hallazgo bloqueante con `ruta:línea`; no editar código.
