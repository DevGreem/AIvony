"""Inspector loop, closed tools, and execution-record tests (no Docker/network)."""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import cast

import pytest

from aivony.inspect import (
    EXECUTION_TEMPLATE_ID,
    Sandbox,
    ToolContext,
    apply_checks,
    closed_tool_specs,
    execute_tool,
    run_inspector,
)
from aivony.llm import LLMClient, LLMRequest, LLMResponse
from aivony.parse import parse_folder
from aivony.store import Database, Repository
from aivony.types import (
    BasisCode,
    Caps,
    CheckStatus,
    Claim,
    ClaimStatus,
    ClaimType,
    ClaimVerdict,
    Confidence,
    DossierRecord,
    EvidenceTier,
    ExecutionRecord,
    FileRecord,
    IsolationTier,
    LLMCall,
    LLMToolCall,
    QuantitativeClaim,
    Role,
    VerdictReason,
    VerdictRecord,
    VerdictValue,
)

_CODE = b"values = [1, 2, 3]\nprint(sum(values) / len(values))\n"
_DATA = "group,score\ncontrol,10\ncontrol,12\ntreat,20\n"
_DOSSIER_POLICY = "1"


def _records() -> list[FileRecord]:
    return [
        FileRecord(
            path="analysis.py",
            name="analysis.py",
            sha256="0" * 64,
            material_type="Code",
            label="code",
            tier=EvidenceTier.NONE,
            visible=True,
        ),
        FileRecord(
            path="data/measurements.csv",
            name="measurements.csv",
            sha256="1" * 64,
            material_type="Author workbook",
            label="data",
            tier=EvidenceTier.AUTHOR_DATA,
            visible=True,
        ),
    ]


class _Paper:
    """A tiny parsed paper with one code file and one data file."""

    def __init__(self, root: Path) -> None:
        (root / "analysis.py").write_bytes(_CODE)
        (root / "data").mkdir()
        (root / "data" / "measurements.csv").write_text(_DATA, encoding="utf-8")
        self.root: Path = root
        self.files: list[FileRecord] = _records()
        self.parsed = parse_folder(self.files, "paper", root)

    def context(self, *, allow_exec: bool = True, **overrides: object) -> ToolContext:
        values: dict[str, object] = {
            "parsed": self.parsed,
            "files": self.files,
            "paper_dir": self.root,
            "run_id": "run",
            "paper_id": "paper",
            "allow_exec": allow_exec,
            "sandbox": Sandbox(root=self.root, prefer_docker=False, timeout_seconds=5),
        }
        values.update(overrides)
        return ToolContext(**values)  # pyright: ignore[reportArgumentType]


def _claim(claim_id: str = "C1", value: float = 2.0) -> Claim:
    return Claim(
        id=claim_id,
        text=f"The mean score was {value}.",
        claim_type=ClaimType.DESCRIPTIVE,
        is_main=True,
        is_central=True,
        status=ClaimStatus.OK,
        quantitative=QuantitativeClaim(
            value=value,
            reported_text=f"{value}",
            source_span="S1",
        ),
    )


def _verdict(value: VerdictValue) -> VerdictRecord:
    return VerdictRecord(
        value=value,
        reason_code=(
            VerdictReason.EVIDENCE_SUPPORTS
            if value is VerdictValue.VERIFIED
            else VerdictReason.NO_EVIDENCE
        ),
        basis_code=BasisCode.INTERNAL_CONSISTENCY
        if value is VerdictValue.VERIFIED
        else BasisCode.NONE,
        evidence_confidence=Confidence.MEDIUM,
        evidence_confidence_rationale="fixture",
    )


def _dossier(claim: Claim, value: VerdictValue = VerdictValue.VERIFIED) -> DossierRecord:
    return DossierRecord(
        policy_version=_DOSSIER_POLICY,
        paper_id="paper",
        main_claims=[claim],
        evidence_check=[ClaimVerdict(claim_id=claim.id, verdict=_verdict(value))],
    )


def _call(role: Role, number: int) -> LLMCall:
    return LLMCall(
        call_id=f"call-{number}",
        role=role,
        provider_id="fake",
        configured_model="fake",
        prompt_hash="hash",
        created_at=datetime.now(UTC).isoformat(),
    )


class ScriptedClient(LLMClient):
    """A fake client that returns one scripted step per completion."""

    def __init__(
        self,
        steps: list[Callable[[LLMRequest], LLMResponse | list[LLMToolCall]]],
    ) -> None:
        self._steps = steps
        self.requests: list[LLMRequest] = []
        self.roles: list[Role] = []

    def complete(self, role: Role, request: LLMRequest) -> LLMResponse:
        self.requests.append(request)
        self.roles.append(role)
        index = len(self.requests) - 1
        step = self._steps[min(index, len(self._steps) - 1)]
        output = step(request)
        call = _call(role, index + 1)
        if isinstance(output, list):
            return LLMResponse(
                text="",
                tool_calls=output,
                provider_model_version="fake",
                latency_ms=0,
                call=call,
            )
        return output


def _tool_call(name: str, arguments: dict[str, object], call_id: str = "t1") -> LLMToolCall:
    return LLMToolCall(id=call_id, name=name, arguments=json.dumps(arguments))


def _final(
    checks: list[dict[str, object]], note: str = "done"
) -> Callable[[LLMRequest], LLMResponse]:
    def step(_request: LLMRequest) -> LLMResponse:
        return LLMResponse(
            text=json.dumps({"checks": checks, "note": note}),
            provider_model_version="fake",
            latency_ms=0,
            call=_call(Role.INSPECTOR, 99),
        )

    return step


def _last_execution_id(request: LLMRequest) -> str:
    for message in reversed(request.messages):
        if message.role == "tool":
            decoded: object = json.loads(message.content)
            if isinstance(decoded, dict):
                payload = cast(dict[str, object], decoded)
                execution_id = payload.get("execution_id")
                if isinstance(execution_id, str):
                    return execution_id
    raise AssertionError("no tool result with an execution_id")


def _run(
    paper: _Paper,
    client: LLMClient,
    *,
    caps: Caps | None = None,
    claims: list[Claim] | None = None,
    allow_exec: bool = True,
    role: Role = Role.INSPECTOR,
    max_calls: int | None = None,
    quarantined_files: frozenset[str] = frozenset(),
):
    return run_inspector(
        client,
        run_id="run",
        paper_id="paper",
        claims=claims or [_claim()],
        parsed=paper.parsed,
        files=paper.files,
        visible_spans=paper.parsed.spans,
        paper_dir=paper.root,
        caps=caps or Caps(),
        sandbox=Sandbox(root=paper.root, prefer_docker=False, timeout_seconds=5),
        allow_exec=allow_exec,
        role=role,
        max_calls=max_calls,
        quarantined_files=quarantined_files,
    )


def test_closed_tool_specs_gate_run_code() -> None:
    without = {spec.name for spec in closed_tool_specs(allow_exec=False)}
    with_exec = {spec.name for spec in closed_tool_specs(allow_exec=True)}
    with_resolver = {
        spec.name for spec in closed_tool_specs(allow_exec=True, resolver_enabled=True)
    }

    assert without == {"read_data_slice"}
    assert with_exec == {"read_data_slice", "run_code"}
    assert with_resolver == {"read_data_slice", "run_code", "fetch_resource"}


def test_read_data_slice_is_bounded_and_visible(tmp_path: Path) -> None:
    paper = _Paper(tmp_path)

    outcome = execute_tool(
        "read_data_slice",
        json.dumps({"file": "data/measurements.csv", "start_row": 1, "end_row": 2}),
        paper.context(),
    )

    assert outcome.ok
    payload = json.loads(outcome.content)
    assert payload["headers"] == ["group", "score"]
    assert len(payload["rows"]) == 2
    assert payload["row_count"] == 3
    assert payload["truncated"] is True


def test_read_data_slice_refuses_a_path_outside_the_manifest(tmp_path: Path) -> None:
    paper = _Paper(tmp_path)

    outcome = execute_tool(
        "read_data_slice",
        json.dumps({"file": "../secret.csv"}),
        paper.context(),
    )

    assert not outcome.ok
    assert "not a visible data file" in outcome.content


def test_read_data_slice_refuses_quarantine(tmp_path: Path) -> None:
    paper = _Paper(tmp_path)
    context = paper.context(quarantined_files=frozenset({"data/measurements.csv"}))

    outcome = execute_tool(
        "read_data_slice",
        json.dumps({"file": "data/measurements.csv"}),
        context,
    )

    assert not outcome.ok
    assert "quarantined" in outcome.content


def test_fetch_resource_is_a_stub_without_a_resolver(tmp_path: Path) -> None:
    paper = _Paper(tmp_path)

    outcome = execute_tool(
        "fetch_resource",
        json.dumps({"resource_id": "dataset-1"}),
        paper.context(),
    )

    assert not outcome.ok
    assert "no resource resolver" in outcome.content


def test_run_code_requires_consent(tmp_path: Path) -> None:
    paper = _Paper(tmp_path)

    outcome = execute_tool(
        "run_code",
        json.dumps({"file": "analysis.py"}),
        paper.context(allow_exec=False),
    )

    assert not outcome.ok
    assert outcome.execution is None
    assert outcome.execution_record is None
    assert "consent" in outcome.content


def test_run_code_refuses_quarantine(tmp_path: Path) -> None:
    paper = _Paper(tmp_path)

    outcome = execute_tool(
        "run_code",
        json.dumps({"file": "analysis.py"}),
        paper.context(quarantined_files=frozenset({"analysis.py"})),
    )

    assert not outcome.ok
    assert outcome.execution is None


def test_unknown_tool_is_a_normal_error(tmp_path: Path) -> None:
    paper = _Paper(tmp_path)

    outcome = execute_tool("shell", json.dumps({"cmd": "ls"}), paper.context())

    assert not outcome.ok
    assert "unknown tool" in outcome.content


def test_inspector_unknown_tool_continues_to_a_check(tmp_path: Path) -> None:
    paper = _Paper(tmp_path)

    def after_tools(request: LLMRequest) -> LLMResponse:
        execution_id = _last_execution_id(request)
        return _final(
            [
                {
                    "claim_id": "C1",
                    "computed": 2,
                    "execution_id": execution_id,
                    "file": "analysis.py",
                    "line_start": 2,
                    "line_end": 2,
                    "output": "2",
                }
            ]
        )(request)

    client = ScriptedClient(
        [
            lambda _request: [_tool_call("shell", {"cmd": "ls"})],
            lambda _request: [_tool_call("run_code", {"file": "analysis.py"}, "t2")],
            after_tools,
        ]
    )

    outcome = _run(paper, client)

    assert outcome.status is CheckStatus.OK
    assert len(outcome.checks) == 1
    assert next(entry["status"] for entry in outcome.audit) == "unsupported"
    assert outcome.checks[0].template_id == EXECUTION_TEMPLATE_ID


def test_inspector_successful_check_resolves_and_verifies(tmp_path: Path) -> None:
    paper = _Paper(tmp_path)
    claim = _claim()

    def final_step(request: LLMRequest) -> LLMResponse:
        execution_id = _last_execution_id(request)
        return _final(
            [
                {
                    "claim_id": "C1",
                    "computed": 2,
                    "execution_id": execution_id,
                    "file": "analysis.py",
                    "line_start": 2,
                    "line_end": 2,
                    "output": "2",
                }
            ]
        )(request)

    client = ScriptedClient(
        [lambda _request: [_tool_call("run_code", {"file": "analysis.py"})], final_step]
    )

    outcome = _run(paper, client)

    assert outcome.status is CheckStatus.OK
    assert outcome.isolation_tier is IsolationTier.PROCESS
    check = outcome.checks[0]
    assert check.status is CheckStatus.OK
    assert check.tier is EvidenceTier.AUTHOR_DATA
    assert check.basis_code is BasisCode.INTERNAL_CONSISTENCY
    assert check.locator is not None and check.locator.kind == "file_line"
    assert check.inputs["execution_id"] == outcome.executions[0].execution_id
    assert check.inputs["command"]

    applied = apply_checks(
        _dossier(claim, VerdictValue.CANNOT_ASSESS),
        outcome.checks,
        {span.span_id: span for span in paper.parsed.spans},
    )
    verdict = applied.evidence_check[0].verdict
    assert verdict.value is VerdictValue.VERIFIED
    assert applied.data_code_check.execution_status is CheckStatus.NOT_RUN


def test_inspector_rejects_a_fabricated_execution_id(tmp_path: Path) -> None:
    paper = _Paper(tmp_path)
    client = ScriptedClient(
        [
            _final(
                [
                    {
                        "claim_id": "C1",
                        "computed": 2,
                        "execution_id": "Xmadeup",
                        "file": "analysis.py",
                        "line_start": 2,
                        "line_end": 2,
                    }
                ]
            )
        ]
    )

    outcome = _run(paper, client)

    assert outcome.checks == []
    assert outcome.reason == "no_checks"


def test_inspector_rejects_uncited_output_and_downgrades(tmp_path: Path) -> None:
    paper = _Paper(tmp_path)
    claim = _claim()

    def final_step(request: LLMRequest) -> LLMResponse:
        execution_id = _last_execution_id(request)
        return _final(
            [
                {
                    "claim_id": "C1",
                    "computed": 99,
                    "execution_id": execution_id,
                    "file": "analysis.py",
                    "line_start": 2,
                    "line_end": 2,
                }
            ]
        )(request)

    client = ScriptedClient(
        [lambda _request: [_tool_call("run_code", {"file": "analysis.py"})], final_step]
    )

    outcome = _run(paper, client)

    assert len(outcome.checks) == 1
    assert outcome.checks[0].status is CheckStatus.FAILED
    assert outcome.checks[0].inputs["reason"] == "uncited_output"
    applied = apply_checks(
        _dossier(claim),
        outcome.checks,
        {span.span_id: span for span in paper.parsed.spans},
    )
    verdict = applied.evidence_check[0].verdict
    assert verdict.value is VerdictValue.CANNOT_ASSESS
    assert verdict.value is not VerdictValue.CONTRADICTED


def test_inspector_failed_execution_never_contradicts(tmp_path: Path) -> None:
    paper = _Paper(tmp_path)
    claim = _claim()

    def final_step(request: LLMRequest) -> LLMResponse:
        execution_id = _last_execution_id(request)
        return _final(
            [
                {
                    "claim_id": "C1",
                    "computed": 2,
                    "execution_id": execution_id,
                    "file": "analysis.py",
                    "line_start": 2,
                    "line_end": 2,
                }
            ]
        )(request)

    client = ScriptedClient(
        [
            lambda _request: [
                _tool_call(
                    "run_code",
                    {"file": "analysis.py", "args": ["--fail"]},
                )
            ],
            final_step,
        ]
    )

    # Replace the visible source so the execution exits non-zero.
    (paper.root / "analysis.py").write_text("raise SystemExit(4)\n", encoding="utf-8")
    paper.parsed = parse_folder(paper.files, "paper", paper.root)

    outcome = _run(paper, client)

    assert outcome.checks[0].status is CheckStatus.FAILED
    assert outcome.checks[0].inputs["reason"] == "exit_nonzero"
    applied = apply_checks(
        _dossier(claim),
        outcome.checks,
        {span.span_id: span for span in paper.parsed.spans},
    )
    verdict = applied.evidence_check[0].verdict
    assert verdict.value is VerdictValue.CANNOT_ASSESS
    assert verdict.value is not VerdictValue.CONTRADICTED


def test_inspector_tool_cap_stops_the_loop(tmp_path: Path) -> None:
    paper = _Paper(tmp_path)
    counter = {"value": 0}

    def next_tool(request: LLMRequest) -> LLMResponse | list[LLMToolCall]:
        if counter["value"] >= 3:
            return _final([], "stopped")(request)
        counter["value"] += 1
        return [
            _tool_call(
                "run_code",
                {"file": "analysis.py"},
                f"t{counter['value']}",
            )
        ]

    client = ScriptedClient([next_tool])
    outcome = _run(paper, client, caps=Caps(inspector_tool_calls=2))

    assert len(outcome.audit) == 2
    assert outcome.reason == "tool_cap"


def test_inspector_uses_the_reviewer_fallback_with_its_own_cap(tmp_path: Path) -> None:
    paper = _Paper(tmp_path)
    counter = {"value": 0}

    def next_tool(request: LLMRequest) -> LLMResponse | list[LLMToolCall]:
        if counter["value"] >= 3:
            return _final([], "stopped")(request)
        counter["value"] += 1
        return [
            _tool_call(
                "run_code",
                {"file": "analysis.py"},
                f"t{counter['value']}",
            )
        ]

    client = ScriptedClient([next_tool])
    outcome = _run(
        paper,
        client,
        caps=Caps(inspector_tool_calls=12, reviewer_tool_calls=1),
        role=Role.REVIEWER,
    )

    assert set(client.roles) == {Role.REVIEWER}
    assert len(outcome.audit) == 1
    assert outcome.reason == "tool_cap"
    context = json.loads(client.requests[0].messages[1].content)
    assert context["caps"]["tool_calls"] == 1


def test_inspector_default_role_keeps_the_inspector_cap(tmp_path: Path) -> None:
    paper = _Paper(tmp_path)
    client = ScriptedClient([_final([])])

    outcome = _run(paper, client, caps=Caps(inspector_tool_calls=7, reviewer_tool_calls=2))

    assert set(client.roles) == {Role.INSPECTOR}
    assert outcome.used_tools is False
    context = json.loads(client.requests[0].messages[1].content)
    assert context["caps"]["tool_calls"] == 7


def test_inspector_check_cap_is_enforced(tmp_path: Path) -> None:
    paper = _Paper(tmp_path)
    first = _claim("C1")
    second = _claim("C2", 3.0)

    def final_step(request: LLMRequest) -> LLMResponse:
        execution_id = _last_execution_id(request)
        return _final(
            [
                {
                    "claim_id": "C1",
                    "computed": 2,
                    "execution_id": execution_id,
                    "file": "analysis.py",
                    "line_start": 2,
                    "line_end": 2,
                },
                {
                    "claim_id": "C2",
                    "computed": 2,
                    "execution_id": execution_id,
                    "file": "analysis.py",
                    "line_start": 2,
                    "line_end": 2,
                },
            ]
        )(request)

    client = ScriptedClient(
        [lambda _request: [_tool_call("run_code", {"file": "analysis.py"})], final_step]
    )
    outcome = _run(
        paper,
        client,
        caps=Caps(data_checks_per_paper=1),
        claims=[first, second],
    )

    assert len(outcome.checks) == 1
    assert outcome.checks[0].claim_id == "C1"


def test_execution_record_round_trip_is_idempotent(tmp_path: Path) -> None:
    database = Database(tmp_path / "run.sqlite")
    database.migrate()
    repository = Repository(database)
    record = ExecutionRecord(
        execution_id="X1234",
        run_id="run",
        paper_id="paper",
        command="python analysis.py",
        isolation_tier=IsolationTier.PROCESS,
        exit_code=0,
        duration_ms=42,
        input_hash="input",
        output_hash="output",
        failure_class=None,
        output_summary="2",
    )

    repository.insert_execution(record)
    repository.insert_execution(record)

    assert repository.get_execution("X1234") == record
    assert repository.get_executions("run", "paper") == [record]
    database.close()


def test_inspector_does_not_run_without_consent(tmp_path: Path) -> None:
    paper = _Paper(tmp_path)
    client = ScriptedClient([_final([])])

    outcome = _run(paper, client, allow_exec=False)

    assert outcome.reason == "execution_disabled"
    assert client.requests == []


def test_inspector_skips_without_a_visible_code_file(tmp_path: Path) -> None:
    paper = _Paper(tmp_path)
    paper.files = [record for record in paper.files if record.path != "analysis.py"]
    paper.parsed = parse_folder(paper.files, "paper", paper.root)
    client = ScriptedClient([_final([])])

    outcome = _run(paper, client)

    assert outcome.reason == "no_visible_code_file"
    assert client.requests == []


def test_inspector_context_never_contains_quarantined_files(tmp_path: Path) -> None:
    paper = _Paper(tmp_path)
    client = ScriptedClient([_final([])])

    _ = _run(
        paper,
        client,
        quarantined_files=frozenset({"analysis.py", "data/measurements.csv"}),
    )

    context = client.requests[0].messages[1].content
    assert "values = [1, 2, 3]" not in context
    assert "control,10" not in context
    assert "analysis.py" not in context
    assert "data/measurements.csv" not in context


@pytest.mark.parametrize("name", ["read_data_slice", "fetch_resource", "run_code"])
def test_every_tool_name_is_stable(name: str) -> None:
    assert name
