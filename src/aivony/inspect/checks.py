"""Deterministic, bounded check templates over parsed data.

The module is pure: it reads a :class:`ParsedDocument`, the extracted claims,
and the file records, and returns ``CheckResult`` records. It never executes
code, touches the network, or writes to the store. The five templates are a
closed set: row count, column sum, rate ``n/N``, group comparison, and a
reported-versus-recomputed delta.

Matching is conservative. A claim with a quantitative value is compared only
against data whose values can satisfy it; a single structural candidate may
produce a mismatch finding, but several candidates with no unique match become
``no_template`` with the candidates recorded in ``inputs``. The run is capped at
``caps.data_checks_per_paper`` executed checks; further executable candidates are
recorded as ``not_run`` with reason ``cap_reached``.
"""

from __future__ import annotations

import hashlib
import math
import re
from dataclasses import dataclass
from typing import Final, Literal

from aivony.parse import ParsedDocument, SheetData
from aivony.types import (
    BasisCode,
    Caps,
    CheckResult,
    CheckStatus,
    Claim,
    ClaimStatus,
    EvidenceTier,
    FileRecord,
    QuantitativeClaim,
    SheetCell,
    SourceKind,
)

TEMPLATE_IDS: Final[frozenset[str]] = frozenset(
    {
        "row_count",
        "column_sum",
        "rate_n_over_n",
        "group_comparison",
        "reported_delta",
    }
)
NO_TEMPLATE_ID: Final[str] = "none"

_DEFAULT_TOLERANCE: Final[float] = 0.01
_MAX_GROUPS: Final[int] = 12
_PERCENT_RE: Final[re.Pattern[str]] = re.compile(r"([-+]?\d+(?:\.\d+)?)\s*%")
_FRACTION_RE: Final[re.Pattern[str]] = re.compile(
    r"(\d+(?:\.\d+)?)\s*(?:/|of|out\s+of)\s*(\d+(?:\.\d+)?)",
    re.IGNORECASE,
)
_RATE_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:rates?|proportions?|percent(?:age)?s?|incidence|prevalence)\b",
    re.IGNORECASE,
)
_COUNT_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:rows?|records?|observations?|entries|lines|samples?)\b",
    re.IGNORECASE,
)
_SUM_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:sum|sums|summed|total|totals|combined|overall)\b",
    re.IGNORECASE,
)
_GROUP_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:groups?|arms?|cohorts?|conditions?|classes|categories)\b",
    re.IGNORECASE,
)
_MEAN_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:means?|averages?|median|score|level|value)\b",
    re.IGNORECASE,
)
_DIFF_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:higher|lower|greater|less|more|fewer|difference|than|compared|versus|vs\.?)\b",
    re.IGNORECASE,
)
_DELTA_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:increas(?:e|es|ed|ing)|decreas(?:e|es|ed|ing)|reduc(?:e|es|ed|tion)|"
    r"chang(?:e|es|ed)|delta|difference|improv(?:e|es|ed|ement)|declin(?:e|es|ed)|"
    r"drop(?:s|ped)?|gains?)\b",
    re.IGNORECASE,
)
_MAGNITUDE_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:decreas|reduc|declin|drop|lower|less|fewer)",
    re.IGNORECASE,
)
_PERCENT_UNITS: Final[frozenset[str]] = frozenset({"%", "percent", "percentage", "pct"})


@dataclass(frozen=True, slots=True)
class _ClaimTarget:
    """The quantitative value and mode a claim asks the checks to verify."""

    claim: Claim
    reported: float
    percent_mode: bool
    tolerance: float


@dataclass(frozen=True, slots=True)
class _Candidate:
    """One structural way a template can recompute the claim's value."""

    template_id: str
    file: str
    sheet: str
    headers: tuple[str, ...]
    computed: float
    locator: SheetCell
    summary: str
    row_count: int
    tier: EvidenceTier
    truncated: bool


@dataclass(frozen=True, slots=True)
class _Decision:
    """The matcher's conservative outcome for one claim."""

    claim_id: str
    reported: float
    kind: Literal["ok", "no_template", "failed"]
    candidates: tuple[_Candidate, ...] = ()
    chosen: _Candidate | None = None
    matched: bool = False
    reason: str = ""
    unreadable: tuple[str, ...] = ()


def run_checks(
    parsed: ParsedDocument,
    claims: list[Claim],
    file_records: list[FileRecord],
    caps: Caps,
) -> list[CheckResult]:
    """Run the deterministic check templates for one paper.

    The result is deterministic, capped at ``caps.data_checks_per_paper``
    executed checks, and contains no fabricated result: a claim that no template
    can answer becomes ``no_template`` with a reason, and an unreadable data file
    becomes ``failed``.
    """
    files_by_path: dict[str, FileRecord] = {record.path: record for record in file_records}
    readable: list[tuple[SheetData, EvidenceTier]] = []
    unreadable: list[str] = []
    for sheet in parsed.data_documents:
        record = files_by_path.get(sheet.file)
        if record is None or not record.visible or record.tier is EvidenceTier.NONE:
            continue
        if sheet.error is not None:
            unreadable.append(f"{sheet.file}:{sheet.error}")
            continue
        readable.append((sheet, record.tier))

    targets = [target for claim in claims if (target := _target_for(claim)) is not None]
    if not targets:
        return []

    decisions = [_decide(target, readable, unreadable) for target in targets]
    limit = max(int(caps.data_checks_per_paper), 0)
    results: list[CheckResult] = []
    executed = 0
    for index, decision in enumerate(decisions, start=1):
        check_id = f"K{index}"
        if decision.kind == "failed":
            results.append(_failed_result(check_id, decision))
            continue
        if decision.kind == "no_template":
            results.append(_no_template_result(check_id, decision))
            continue
        candidate = decision.chosen
        if candidate is None:
            results.append(_no_template_result(check_id, decision))
            continue
        if executed >= limit:
            results.append(_not_run_result(check_id, decision, candidate, reason="cap_reached"))
            continue
        executed += 1
        results.append(_ok_result(check_id, decision, candidate))
    return results


def not_run_checks(
    claims: list[Claim],
    caps: Caps,
    *,
    reason: str = "user_disabled",
) -> list[CheckResult]:
    """Record the candidate claims as not run because the user disabled checks.

    This is the honest ``--no-checks`` path: no template is evaluated, no locator
    is attached, and ``apply_checks`` downgrades every dependent claim instead of
    inventing a result.
    """
    limit = max(int(caps.data_checks_per_paper), 0)
    targets = [target for claim in claims if (target := _target_for(claim)) is not None]
    results: list[CheckResult] = []
    for index, target in enumerate(targets[:limit], start=1):
        results.append(
            CheckResult(
                check_id=f"K{index}",
                claim_id=target.claim.id,
                template_id=NO_TEMPLATE_ID,
                inputs={
                    "reason": reason,
                    "reported": _format_number(target.reported),
                },
                output=None,
                reported_value=_format_number(target.reported),
                locator=None,
                status=CheckStatus.NOT_RUN,
                basis_code=BasisCode.NONE,
                tier=EvidenceTier.NONE,
                source_kind=SourceKind.FILE,
            )
        )
    return results


def _target_for(claim: Claim) -> _ClaimTarget | None:
    """Build the quantitative target for a main, active claim, or return ``None``."""
    quantitative = claim.quantitative
    if (
        not claim.is_main
        or claim.status is not ClaimStatus.OK
        or quantitative is None
        or claim.claim_type is None
    ):
        return None
    number = _rate_number(claim, quantitative)
    if number is None:
        number = quantitative.value
    if number is None:
        return None
    percent_mode = _is_percent_claim(claim.text, quantitative.unit)
    tolerance = 0.0 if _is_integer(number) and not percent_mode else _DEFAULT_TOLERANCE
    return _ClaimTarget(
        claim=claim,
        reported=number,
        percent_mode=percent_mode,
        tolerance=tolerance,
    )


def _rate_number(claim: Claim, quantitative: QuantitativeClaim) -> float | None:
    """Return the ratio or percentage a rate-like claim reports.

    The extractor records the first number of the claim, which is the numerator
    for a phrase such as ``12 of 120 (10%)``. The explicit percentage or the
    recorded fraction is therefore preferred for rate claims.
    """
    text = claim.text
    explicit = _PERCENT_RE.search(text)
    fraction = _fraction(claim)
    if explicit is not None:
        return float(explicit.group(1))
    if fraction is not None and fraction[1] != 0:
        ratio = fraction[0] / fraction[1]
        return ratio * 100 if _is_percent_claim(text, quantitative.unit) else ratio
    if (
        quantitative.numerator is not None
        and quantitative.denominator is not None
        and quantitative.denominator != 0
    ):
        ratio = quantitative.numerator / quantitative.denominator
        return ratio * 100 if _is_percent_claim(text, quantitative.unit) else ratio
    return None


def _fraction(claim: Claim) -> tuple[float, float] | None:
    """Return an ``n/N`` fraction from the claim's fields or its text."""
    quantitative = claim.quantitative
    if (
        quantitative is not None
        and quantitative.numerator is not None
        and quantitative.denominator is not None
        and quantitative.denominator != 0
    ):
        return quantitative.numerator, quantitative.denominator
    match = _FRACTION_RE.search(claim.text)
    if match is None or float(match.group(2)) == 0:
        return None
    return float(match.group(1)), float(match.group(2))


def _is_percent_claim(text: str, unit: str | None) -> bool:
    """Whether a claim reports a percentage rather than a raw ratio."""
    return "%" in text or (unit is not None and unit.strip().lower() in _PERCENT_UNITS)


def _is_integer(value: float) -> bool:
    """Whether a number has no fractional part."""
    return math.isfinite(value) and float(value).is_integer()


def _decide(
    target: _ClaimTarget,
    sheets: list[tuple[SheetData, EvidenceTier]],
    unreadable: list[str],
) -> _Decision:
    """Match one claim against every template and decide conservatively."""
    candidates: list[_Candidate] = []
    for finder in (
        _rate_candidates,
        _group_candidates,
        _delta_candidates,
        _sum_candidates,
        _count_candidates,
    ):
        candidates.extend(finder(target, sheets))

    if not candidates:
        if not sheets and unreadable:
            return _Decision(
                claim_id=target.claim.id,
                reported=target.reported,
                kind="failed",
                reason="unreadable_data",
                unreadable=tuple(unreadable),
            )
        reason = "no_matching_data"
        if _SUM_RE.search(target.claim.text) and any(
            sheet.row_count > len(sheet.rows)
            and _numeric_columns(sheet, _named_headers(sheet, target.claim.text))
            for sheet, _tier in sheets
        ):
            reason = "slice_truncated"
        return _Decision(
            claim_id=target.claim.id,
            reported=target.reported,
            kind="no_template",
            reason=reason,
            unreadable=tuple(unreadable),
        )

    matching = [
        candidate
        for candidate in candidates
        if _values_match(candidate.computed, target.reported, target.tolerance)
    ]
    if len(matching) == 1:
        return _Decision(
            claim_id=target.claim.id,
            reported=target.reported,
            kind="ok",
            candidates=tuple(candidates),
            chosen=matching[0],
            matched=True,
            unreadable=tuple(unreadable),
        )
    if len(matching) > 1:
        return _Decision(
            claim_id=target.claim.id,
            reported=target.reported,
            kind="no_template",
            candidates=tuple(candidates),
            reason="ambiguous",
            unreadable=tuple(unreadable),
        )
    if len(candidates) == 1 and not candidates[0].truncated:
        return _Decision(
            claim_id=target.claim.id,
            reported=target.reported,
            kind="ok",
            candidates=tuple(candidates),
            chosen=candidates[0],
            matched=False,
            unreadable=tuple(unreadable),
        )
    if candidates and all(candidate.truncated for candidate in candidates):
        reason = "slice_truncated"
    else:
        reason = "ambiguous"
    return _Decision(
        claim_id=target.claim.id,
        reported=target.reported,
        kind="no_template",
        candidates=tuple(candidates),
        reason=reason,
        unreadable=tuple(unreadable),
    )


def _rate_candidates(
    target: _ClaimTarget,
    sheets: list[tuple[SheetData, EvidenceTier]],
) -> list[_Candidate]:
    """Recompute a rate from a binary column over the bounded full preview."""
    text = target.claim.text
    fraction = _fraction(target.claim)
    if not (_RATE_RE.search(text) or "%" in text or fraction is not None):
        return []
    candidates: list[_Candidate] = []
    for sheet, tier in sheets:
        truncated = sheet.row_count > len(sheet.rows)
        for index, header, values in _numeric_columns(sheet, _named_headers(sheet, text)):
            binary = _binary_counts(values)
            if binary is None:
                continue
            positives, total = binary
            if total == 0:
                continue
            if fraction is not None and (positives, total) != (fraction[0], fraction[1]):
                continue
            ratio = positives / total
            computed = ratio * 100 if target.percent_mode else ratio
            locator = _header_locator(sheet, index, header)
            if locator is None:
                continue
            candidates.append(
                _Candidate(
                    template_id="rate_n_over_n",
                    file=sheet.file,
                    sheet=sheet.sheet,
                    headers=(header,),
                    computed=computed,
                    locator=locator,
                    summary=f"rate({header}) = {positives:g}/{total:g}",
                    row_count=sheet.row_count,
                    tier=tier,
                    truncated=truncated,
                )
            )
    return candidates


def _group_candidates(
    target: _ClaimTarget,
    sheets: list[tuple[SheetData, EvidenceTier]],
) -> list[_Candidate]:
    """Compare a numeric column across the groups named in the claim."""
    text = target.claim.text
    if not _GROUP_RE.search(text):
        return []
    delta_only = _DELTA_RE.search(text) is not None and _MEAN_RE.search(text) is None
    candidates: list[_Candidate] = []
    for sheet, tier in sheets:
        truncated = sheet.row_count > len(sheet.rows)
        for category_index, category in _category_columns(sheet):
            groups = [group for group in _mentioned_groups(sheet, category_index, text) if group]
            if not groups:
                continue
            comparison = _DIFF_RE.search(text) is not None or _DELTA_RE.search(text) is not None
            if len(groups) >= 2 and comparison:
                candidates.extend(
                    _group_difference_candidates(
                        sheet,
                        tier,
                        category_index,
                        category,
                        groups[:2],
                        _named_headers(sheet, text),
                        truncated,
                    )
                )
                continue
            if delta_only:
                continue
            for group in groups:
                candidates.extend(
                    _group_mean_candidates(
                        sheet,
                        tier,
                        category_index,
                        category,
                        group,
                        _named_headers(sheet, text),
                        truncated,
                    )
                )
    return candidates


def _group_mean_candidates(
    sheet: SheetData,
    tier: EvidenceTier,
    category_index: int,
    category: str,
    group: str,
    named: set[str],
    truncated: bool,
) -> list[_Candidate]:
    """Build mean-of-one-group candidates for every eligible numeric column."""
    candidates: list[_Candidate] = []
    for index, header, _values in _numeric_columns(sheet, named):
        selected: list[float] = []
        first_row: int | None = None
        for row_index, row in enumerate(sheet.rows):
            if _cell(row, category_index).strip().lower() != group:
                continue
            value = _to_float(_cell(row, index))
            if value is None:
                continue
            selected.append(value)
            if first_row is None:
                first_row = row_index
        if not selected or first_row is None:
            continue
        locator = _cell_locator(sheet, first_row, index)
        if locator is None:
            continue
        candidates.append(
            _Candidate(
                template_id="group_comparison",
                file=sheet.file,
                sheet=sheet.sheet,
                headers=(category, header),
                computed=sum(selected) / len(selected),
                locator=locator,
                summary=f"mean({header}) where {category}={group}",
                row_count=sheet.row_count,
                tier=tier,
                truncated=truncated,
            )
        )
    return candidates


def _group_difference_candidates(
    sheet: SheetData,
    tier: EvidenceTier,
    category_index: int,
    category: str,
    groups: list[str],
    named: set[str],
    truncated: bool,
) -> list[_Candidate]:
    """Build between-group difference candidates for every eligible numeric column."""
    if len(groups) < 2:
        return []
    candidates: list[_Candidate] = []
    for index, header, _values in _numeric_columns(sheet, named):
        means: list[float] = []
        valid = True
        for label in groups[:2]:
            selected = [
                value
                for row in sheet.rows
                if _cell(row, category_index).strip().lower() == label
                if (value := _to_float(_cell(row, index))) is not None
            ]
            if not selected:
                valid = False
                break
            means.append(sum(selected) / len(selected))
        if not valid:
            continue
        first_group = groups[0]
        first_row = next(
            (
                row_index
                for row_index, row in enumerate(sheet.rows)
                if _cell(row, category_index).strip().lower() == first_group
            ),
            None,
        )
        if first_row is None:
            continue
        locator = _cell_locator(sheet, first_row, index)
        if locator is None:
            continue
        candidates.append(
            _Candidate(
                template_id="group_comparison",
                file=sheet.file,
                sheet=sheet.sheet,
                headers=(category, header),
                computed=abs(means[0] - means[1]),
                locator=locator,
                summary=f"difference({header}) between {groups[0]} and {groups[1]}",
                row_count=sheet.row_count,
                tier=tier,
                truncated=truncated,
            )
        )
    return candidates


def _delta_candidates(
    target: _ClaimTarget,
    sheets: list[tuple[SheetData, EvidenceTier]],
) -> list[_Candidate]:
    """Recompute a mean per-row delta between two numeric columns."""
    text = target.claim.text
    if not _DELTA_RE.search(text):
        return []
    magnitude = _MAGNITUDE_RE.search(text) is not None
    candidates: list[_Candidate] = []
    for sheet, tier in sheets:
        truncated = sheet.row_count > len(sheet.rows)
        columns = _raw_numeric_columns(sheet, _named_headers(sheet, text))
        for left_index, left_header, left_values in columns:
            for right_index, right_header, right_values in columns:
                if right_index <= left_index:
                    continue
                if any(value is None for value in left_values):
                    continue
                if any(value is None for value in right_values):
                    continue
                deltas: list[float] = []
                for left, right in zip(left_values, right_values, strict=False):
                    if left is None or right is None:
                        continue
                    deltas.append(right - left)
                if not deltas:
                    continue
                computed = sum(deltas) / len(deltas)
                if magnitude:
                    computed = abs(computed)
                locator = _cell_locator(sheet, 0, right_index)
                if locator is None:
                    continue
                candidates.append(
                    _Candidate(
                        template_id="reported_delta",
                        file=sheet.file,
                        sheet=sheet.sheet,
                        headers=(left_header, right_header),
                        computed=computed,
                        locator=locator,
                        summary=f"delta({right_header}-{left_header})",
                        row_count=sheet.row_count,
                        tier=tier,
                        truncated=truncated,
                    )
                )
    return candidates


def _sum_candidates(
    target: _ClaimTarget,
    sheets: list[tuple[SheetData, EvidenceTier]],
) -> list[_Candidate]:
    """Sum one numeric column over a full bounded preview."""
    text = target.claim.text
    if not _SUM_RE.search(text):
        return []
    candidates: list[_Candidate] = []
    for sheet, tier in sheets:
        if not _full_preview(sheet):
            continue
        for index, header, values in _numeric_columns(sheet, _named_headers(sheet, text)):
            if not values:
                continue
            locator = _header_locator(sheet, index, header)
            if locator is None:
                continue
            candidates.append(
                _Candidate(
                    template_id="column_sum",
                    file=sheet.file,
                    sheet=sheet.sheet,
                    headers=(header,),
                    computed=sum(values),
                    locator=locator,
                    summary=f"sum({header})",
                    row_count=sheet.row_count,
                    tier=tier,
                    truncated=False,
                )
            )
    return candidates


def _count_candidates(
    target: _ClaimTarget,
    sheets: list[tuple[SheetData, EvidenceTier]],
) -> list[_Candidate]:
    """Compare a reported row count with a sheet's bounded row count."""
    if not _COUNT_RE.search(target.claim.text) or not _is_integer(target.reported):
        return []
    candidates: list[_Candidate] = []
    for sheet, tier in sheets:
        if not sheet.headers:
            continue
        index = next((position for position, header in enumerate(sheet.headers) if header), None)
        if index is None:
            continue
        header = sheet.headers[index]
        locator = _header_locator(sheet, index, header)
        if locator is None:
            continue
        candidates.append(
            _Candidate(
                template_id="row_count",
                file=sheet.file,
                sheet=sheet.sheet,
                headers=(header,),
                computed=float(sheet.row_count),
                locator=locator,
                summary=f"row_count({sheet.file}[{sheet.sheet}])",
                row_count=sheet.row_count,
                tier=tier,
                truncated=False,
            )
        )
    return candidates


def _ok_result(check_id: str, decision: _Decision, candidate: _Candidate) -> CheckResult:
    """Build a completed check result that carries its computed value."""
    return CheckResult(
        check_id=check_id,
        claim_id=decision.claim_id,
        template_id=candidate.template_id,
        inputs={
            "file": candidate.file,
            "sheet": candidate.sheet,
            "template": candidate.template_id,
            "headers": list(candidate.headers),
            "rows": candidate.row_count,
            "computed": _format_number(candidate.computed),
            "match": decision.matched,
        },
        output=f"{candidate.summary} = {_format_number(candidate.computed)}",
        reported_value=_format_number(decision.reported),
        locator=candidate.locator,
        status=CheckStatus.OK,
        basis_code=BasisCode.INTERNAL_CONSISTENCY,
        tier=candidate.tier,
        source_kind=SourceKind.FILE,
    )


def _no_template_result(check_id: str, decision: _Decision) -> CheckResult:
    """Build an honest no-template result with its candidates."""
    candidates = [
        f"{candidate.summary} = {_format_number(candidate.computed)}"
        for candidate in decision.candidates
    ]
    return CheckResult(
        check_id=check_id,
        claim_id=decision.claim_id,
        template_id=NO_TEMPLATE_ID,
        inputs={
            "reason": decision.reason,
            "candidates": candidates,
            "unreadable": list(decision.unreadable),
            "reported": _format_number(decision.reported),
        },
        output=None,
        reported_value=_format_number(decision.reported),
        locator=None,
        status=CheckStatus.NO_TEMPLATE,
        basis_code=BasisCode.NONE,
        tier=EvidenceTier.NONE,
        source_kind=SourceKind.FILE,
    )


def _failed_result(check_id: str, decision: _Decision) -> CheckResult:
    """Build a failed result for a data file that cannot be read."""
    detail = ", ".join(decision.unreadable) or decision.reason
    return CheckResult(
        check_id=check_id,
        claim_id=decision.claim_id,
        template_id=NO_TEMPLATE_ID,
        inputs={"reason": f"unreadable_data:{detail}", "files": list(decision.unreadable)},
        output=None,
        reported_value=_format_number(decision.reported),
        locator=None,
        status=CheckStatus.FAILED,
        basis_code=BasisCode.NONE,
        tier=EvidenceTier.NONE,
        source_kind=SourceKind.FILE,
    )


def _not_run_result(
    check_id: str,
    decision: _Decision,
    candidate: _Candidate,
    *,
    reason: str,
) -> CheckResult:
    """Build a not-run result for a candidate that exceeded the per-paper cap."""
    return CheckResult(
        check_id=check_id,
        claim_id=decision.claim_id,
        template_id=candidate.template_id,
        inputs={
            "reason": reason,
            "file": candidate.file,
            "sheet": candidate.sheet,
            "template": candidate.template_id,
        },
        output=None,
        reported_value=_format_number(decision.reported),
        locator=None,
        status=CheckStatus.NOT_RUN,
        basis_code=BasisCode.NONE,
        tier=EvidenceTier.NONE,
        source_kind=SourceKind.FILE,
    )


def _values_match(computed: float, reported: float, tolerance: float) -> bool:
    """Compare a recomputed value with a reported value and its tolerance."""
    if not math.isfinite(computed) or not math.isfinite(reported):
        return False
    if tolerance <= 0.0:
        return math.isclose(computed, reported, rel_tol=0.0, abs_tol=1e-9)
    threshold = max(abs(reported) * tolerance, 0.01)
    return abs(computed - reported) <= threshold


def _full_preview(sheet: SheetData) -> bool:
    """Whether the bounded preview contains every data row of the sheet."""
    return sheet.row_count > 0 and sheet.row_count == len(sheet.rows)


def _numeric_columns(
    sheet: SheetData,
    named: set[str],
) -> list[tuple[int, str, list[float]]]:
    """Return numeric columns with every non-missing value parsed."""
    columns: list[tuple[int, str, list[float]]] = []
    numeric_named = named & _numeric_headers(sheet)
    for index, header in enumerate(sheet.headers):
        if sheet.dtypes.get(header) not in {"int", "float"}:
            continue
        if numeric_named and header not in numeric_named:
            continue
        values: list[float] = []
        valid = True
        for row in sheet.rows:
            cell = _cell(row, index)
            if not cell.strip():
                continue
            value = _to_float(cell)
            if value is None:
                valid = False
                break
            values.append(value)
        if valid and values:
            columns.append((index, header, values))
    return columns


def _raw_numeric_columns(
    sheet: SheetData,
    named: set[str],
) -> list[tuple[int, str, list[float | None]]]:
    """Return numeric columns including missing cells as ``None``."""
    columns: list[tuple[int, str, list[float | None]]] = []
    numeric_named = named & _numeric_headers(sheet)
    for index, header in enumerate(sheet.headers):
        if sheet.dtypes.get(header) not in {"int", "float"}:
            continue
        if numeric_named and header not in numeric_named:
            continue
        values: list[float | None] = []
        for row in sheet.rows:
            cell = _cell(row, index)
            values.append(None if not cell.strip() else _to_float(cell))
        columns.append((index, header, values))
    return columns


def _numeric_headers(sheet: SheetData) -> set[str]:
    """Return the headers whose inferred type is numeric."""
    return {header for header in sheet.headers if sheet.dtypes.get(header) in {"int", "float"}}


def _category_columns(sheet: SheetData) -> list[tuple[int, str]]:
    """Return string columns with a small, non-trivial label set."""
    columns: list[tuple[int, str]] = []
    for index, header in enumerate(sheet.headers):
        if sheet.dtypes.get(header) != "string":
            continue
        labels = {cell.strip().lower() for row in sheet.rows if (cell := _cell(row, index)).strip()}
        if 2 <= len(labels) <= _MAX_GROUPS:
            columns.append((index, header))
    return columns


def _mentioned_groups(sheet: SheetData, index: int, text: str) -> list[str]:
    """Return the sheet's group labels mentioned in the claim, in sheet order."""
    labels: list[str] = []
    seen: set[str] = set()
    for row in sheet.rows:
        label = _cell(row, index).strip()
        normalized = label.lower()
        if not label or normalized in seen:
            continue
        seen.add(normalized)
        if _mentions(text, label):
            labels.append(normalized)
    return labels


def _mentions(text: str, label: str) -> bool:
    """Whether a group label appears in the claim as a whole word."""
    return re.search(rf"(?<!\w){re.escape(label)}(?!\w)", text, re.IGNORECASE) is not None


def _named_headers(sheet: SheetData, text: str) -> set[str]:
    """Return the sheet headers the claim names explicitly."""
    return {header for header in sheet.headers if header and _mentions(text, header)}


def _binary_counts(values: list[float]) -> tuple[int, int] | None:
    """Count positive and total observations of a binary numeric column."""
    positives = 0
    total = 0
    for value in values:
        if value not in (0.0, 1.0):
            return None
        positives += int(value)
        total += 1
    return positives, total


def _header_locator(sheet: SheetData, index: int, header: str) -> SheetCell | None:
    """Build a resolvable locator for a header cell."""
    return _sheet_cell(sheet, 1, index + 1, header)


def _cell_locator(sheet: SheetData, row_index: int, index: int) -> SheetCell | None:
    """Build a resolvable locator for one preview cell."""
    return _sheet_cell(sheet, row_index + 2, index + 1, _cell(sheet.rows[row_index], index))


def _sheet_cell(sheet: SheetData, row: int, col: int, text: str) -> SheetCell | None:
    """Build a sheet-cell locator with the parser's text hash, or ``None``."""
    if not text or not sheet.sheet:
        return None
    return SheetCell(
        file=sheet.file,
        sheet=sheet.sheet,
        row=row,
        col=col,
        text_hash=hashlib.sha256(text.encode("utf-8")).hexdigest(),
    )


def _cell(row: list[str], index: int) -> str:
    """Read a cell defensively from a preview row."""
    return row[index] if index < len(row) else ""


def _to_float(text: str) -> float | None:
    """Parse a numeric cell, ignoring thousands separators and a percent sign."""
    candidate = text.strip().replace(",", "").removesuffix("%")
    try:
        value = float(candidate)
    except ValueError:
        return None
    return value if math.isfinite(value) else None


def _format_number(value: float) -> str:
    """Format a number deterministically without trailing zeros."""
    if not math.isfinite(value):
        return "nan"
    return f"{value:.6g}"
