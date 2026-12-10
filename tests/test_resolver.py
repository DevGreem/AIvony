"""Offline tests for the optional resource resolver.

Crossref/DataCite metadata and every fetched body come from an httpx mock
transport; no test touches the public internet.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any, Literal

import httpx
import pytest
from pydantic import ValidationError

import aivony.policy as policy_module
from aivony.classify import classify_pages
from aivony.ingest import ingest_files
from aivony.llm import LLMClient, LLMRequest, LLMResponse, prompt_hash
from aivony.parse import parse_folder
from aivony.policy import POLICY_VERSION
from aivony.render.markdown import render_dossier
from aivony.resolve import (
    FAILURE_ACCESS_CONTROLLED,
    FAILURE_FORBIDDEN_TYPE,
    FAILURE_HOST_NOT_ALLOWED,
    FAILURE_SIZE_CAP,
    Resolver,
    assess_independence,
    build_card,
    extract_identifiers,
    render_card_line,
    run_resolution,
)
from aivony.resolve.allowlist import (
    check_url,
    is_forbidden_type,
    normalize_type,
)
from aivony.resolve.catalog import summarize_content
from aivony.review.prompt import build_review_request
from aivony.service import ReviewService
from aivony.store import SCHEMA_VERSION, Database, Repository, prepare_run
from aivony.types import (
    AppConfig,
    BasisCode,
    Budget,
    CheckStatus,
    Claim,
    ClaimType,
    ClaimTypeSource,
    ClaimVerdict,
    Confidence,
    DataCodeCheck,
    DossierRecord,
    EvidenceRef,
    EvidenceTier,
    FetchRecord,
    FileRecord,
    IndependenceStatus,
    LLMCall,
    LocatorKind,
    ProviderConfig,
    Recommendation,
    RecommendationDecision,
    ResourceAccess,
    ResourceCard,
    ResourceIdentifier,
    ResourceSlice,
    ResourceType,
    Role,
    RoleConfig,
    RunManifest,
    SourceKind,
    Span,
    VerdictReason,
    VerdictRecord,
    VerdictValue,
)
from aivony.validate import lint

_RUN_ID = "run-resolver"
_PAPER_ID = "paper-a"
_CSV = b"sample_id,group,score\n1,control,10\n2,intervention,12\n"

_HANDLER = Callable[[httpx.Request], httpx.Response]


def _span(
    text: str,
    *,
    span_id: str = "S1",
    file: str = "paper.pdf",
    kind: LocatorKind = LocatorKind.PAGE_SPAN,
    page: int | None = 1,
    visible: bool = True,
    instruction_like: bool = False,
) -> Span:
    if kind is LocatorKind.FILE_LINE:
        return Span(
            span_id=span_id,
            file=file,
            kind=kind,
            text=text,
            text_hash=_hash(text),
            line_start=1,
            line_end=1,
            visible=visible,
            instruction_like=instruction_like,
        )
    return Span(
        span_id=span_id,
        file=file,
        kind=kind,
        page=page,
        char_start=0,
        char_end=len(text),
        text=text,
        text_hash=_hash(text),
        visible=visible,
        instruction_like=instruction_like,
    )


def _hash(text: str) -> str:
    import hashlib

    return hashlib.sha256(text.encode()).hexdigest()


def _file(
    path: str,
    *,
    label: str = "paper",
    tier: EvidenceTier = EvidenceTier.PAPER_TABLE,
) -> FileRecord:
    return FileRecord(
        path=path,
        name=Path(path).name,
        sha256=_hash(path),
        material_type="Article PDF" if path.endswith(".pdf") else "Author workbook",
        label=label,
        tier=tier,
    )


def _identifier(
    value: str = "10.5281/zenodo.12345",
    *,
    kind: Literal["url", "doi", "accession"] = "doi",
    span_id: str = "S1",
) -> ResourceIdentifier:
    return ResourceIdentifier(identifier=value, kind=kind, span_id=span_id, in_scope=True)


def _crossref_dataset(
    url: str = "https://raw.githubusercontent.com/example/data/main/cohort.csv",
) -> dict[str, Any]:
    return {
        "message": {
            "type": "dataset",
            "title": ["Public cohort"],
            "author": [{"given": "Ada", "family": "Lovelace"}],
            "URL": url,
            "license": [{"URL": "https://creativecommons.org/licenses/by/4.0/"}],
        }
    }


def _client(handler: _HANDLER) -> httpx.Client:
    return httpx.Client(
        transport=httpx.MockTransport(handler),
        follow_redirects=False,
        timeout=httpx.Timeout(5.0),
    )


def _manifest(**updates: Any) -> RunManifest:
    values: dict[str, Any] = {
        "run_id": _RUN_ID,
        "schema_version": "1",
        "pipeline_version": "1",
        "policy_version": POLICY_VERSION,
        "prompt_version": "1",
        "git_commit": "abc",
        "config_hash": "config",
        "providers": [
            ProviderConfig(
                id="mock",
                base_url="http://127.0.0.1:9/v1",
                api_key_env="MOCK_KEY",
            )
        ],
        "roles": {Role.REVIEWER: RoleConfig(provider_id="mock", model="mock")},
        "budget": Budget(),
        "started_at": "2026-01-01T00:00:00+00:00",
    }
    values.update(updates)
    return RunManifest(**values)


def _card(
    *,
    resource_id: str = "R1",
    access: ResourceAccess = ResourceAccess.OPEN,
    independence: IndependenceStatus = IndependenceStatus.INDEPENDENT,
    failure: str | None = None,
    sha: str | None = "a" * 64,
    in_scope: bool = True,
) -> ResourceCard:
    return build_card(
        paper_id=_PAPER_ID,
        resource_id=resource_id,
        evidence_id=resource_id,
        identifier="10.5281/zenodo.12345",
        url="https://raw.githubusercontent.com/example/data/main/cohort.csv",
        resource_type=ResourceType.DATASET,
        title="Public cohort",
        description="A public cohort table",
        license="https://creativecommons.org/licenses/by/4.0/",
        access_status=access,
        independence=independence,
        authors=["Ada Lovelace"],
        accessions=["zenodo.12345"],
        body=_CSV,
        content_type="text/csv",
        http_status=200,
        sha256=sha,
        size_bytes=len(_CSV),
        failure_class=failure,
        in_scope=in_scope,
    )


def _dossier(
    card: ResourceCard,
    *,
    reference: EvidenceRef,
    stored_span: Span,
) -> DossierRecord:
    claim = Claim(
        id="C1",
        text="The public cohort reports two samples.",
        claim_type=ClaimType.DESCRIPTIVE,
        claim_type_source=ClaimTypeSource.CLASSIFIER,
        is_main=True,
        is_central=True,
        locator=stored_span.to_locator(),
        span_id=stored_span.span_id,
    )
    verdict = VerdictRecord(
        value=VerdictValue.VERIFIED,
        reason_code=VerdictReason.EVIDENCE_SUPPORTS,
        basis_code=BasisCode.INTERNAL_CONSISTENCY,
        evidence_confidence=Confidence.HIGH,
        evidence_confidence_rationale="The dataset is public and independent.",
        evidence_refs=[reference],
    )
    return DossierRecord(
        policy_version=POLICY_VERSION,
        paper_id=_PAPER_ID,
        summary="The public cohort supports the descriptive claim.",
        main_claims=[claim],
        evidence_check=[ClaimVerdict(claim_id="C1", verdict=verdict)],
        data_code_check=DataCodeCheck(
            files=["resources/R1.catalog"],
            tiers=[EvidenceTier.INDEPENDENT_DATA],
            checks=[],
            execution_status=CheckStatus.NOT_RUN,
            outcomes=["resolver catalog only"],
        ),
        recommendation=Recommendation(
            decision=RecommendationDecision.ACCEPT,
            confidence=Confidence.HIGH,
            confidence_percent=85,
            rationale="The claim is supported by an independent public resource.",
            basis_refs=["C1"],
        ),
        metadata={
            "resource_resolution": {
                "enabled": True,
                "identifiers": ["10.5281/zenodo.12345"],
                "attempted": 1,
                "catalog_size": 1,
                "evidence_cards": 1,
                "failure_classes": [],
                "note": "independent_data is available for the open, independent card.",
            },
            "resource_catalog": [card.model_dump(mode="json")],
        },
    )


def _repository(tmp_path: Path, spans: list[Span], card: ResourceCard | None) -> Repository:
    database = Database(tmp_path / "run.sqlite")
    database.migrate()
    repository = Repository(database)
    repository.insert_run(_manifest())
    repository.insert_spans(_RUN_ID, _PAPER_ID, spans)
    if card is not None:
        repository.insert_resource(_RUN_ID, card, "2026-01-01T00:00:00+00:00")
    return repository


# Allowlist and extraction -------------------------------------------------


def test_allowlist_refuses_unknown_hosts_schemes_and_credentials() -> None:
    assert check_url("https://api.crossref.org/works/1") is None
    assert check_url("http://api.crossref.org/works/1") == FAILURE_HOST_NOT_ALLOWED
    assert check_url("https://evil.example.com/data.csv") == FAILURE_HOST_NOT_ALLOWED
    assert check_url("https://user:secret@api.crossref.org/works/1") == FAILURE_HOST_NOT_ALLOWED
    assert (
        check_url("https://www.ncbi.nlm.nih.gov/geo/query/acc.cgi?acc=GSE1&token=abc")
        == FAILURE_HOST_NOT_ALLOWED
    )


@pytest.mark.parametrize(
    "token",
    [
        "journal-article",
        "peer-review",
        "posted-content",
        "correction",
        "retraction",
        "replication",
        "re-analysis",
        "commentary",
    ],
)
def test_deny_overrides_win_for_every_forbidden_type(token: str) -> None:
    assert is_forbidden_type(token)
    assert normalize_type(token) is None


def test_allowed_types_map_deterministically() -> None:
    assert normalize_type("dataset") is ResourceType.DATASET
    assert normalize_type("Software") is ResourceType.CODE
    assert normalize_type("collection") is ResourceType.DATASET


def test_extraction_uses_only_visible_in_scope_spans() -> None:
    files = {
        "paper.pdf": _file("paper.pdf"),
        "data/notes.csv": _file("data/notes.csv", label="data", tier=EvidenceTier.AUTHOR_DATA),
    }
    spans = [
        _span("Data: doi:10.5281/zenodo.12345 and GSE12345.", span_id="S1"),
        _span("https://github.com/example/data", span_id="S2", file="README.md"),
        _span("https://github.com/example/data", span_id="S3", instruction_like=True),
        _span("doi:10.9999/out.of.scope", span_id="S4", file="data/notes.csv"),
    ]

    identifiers = extract_identifiers(spans, files)

    values = [item.identifier for item in identifiers]
    assert "10.5281/zenodo.12345" in values
    assert "GSE12345" in values
    assert not any("github.com" in value for value in values)
    assert "10.9999/out.of.scope" not in values


def test_extraction_intersects_an_explicit_scope() -> None:
    span = _span("doi:10.5281/zenodo.12345 and doi:10.5281/zenodo.99999")

    identifiers = extract_identifiers(
        [span],
        {"paper.pdf": _file("paper.pdf")},
        scope={"10.5281/zenodo.99999"},
    )

    assert [item.identifier for item in identifiers] == ["10.5281/zenodo.99999"]


def test_doi_org_url_is_normalized_to_one_doi() -> None:
    span = _span("Dataset: https://doi.org/10.5281/zenodo.12345")

    identifiers = extract_identifiers([span], {"paper.pdf": _file("paper.pdf")})

    assert [(item.kind, item.identifier) for item in identifiers] == [
        ("doi", "10.5281/zenodo.12345")
    ]


def test_extraction_drops_urls_with_credential_query_parameters() -> None:
    span = _span(
        "https://www.ncbi.nlm.nih.gov/geo/query/acc.cgi?acc=GSE1&token=secret "
        "https://www.ncbi.nlm.nih.gov/geo/query/acc.cgi?acc=GSE2"
    )

    identifiers = extract_identifiers([span], {"paper.pdf": _file("paper.pdf")})

    assert [item.identifier for item in identifiers] == [
        "https://www.ncbi.nlm.nih.gov/geo/query/acc.cgi?acc=GSE2"
    ]


def test_independence_requires_both_author_lists_and_no_overlap() -> None:
    assert assess_independence(["Ada Lovelace"], ["Alan Turing"]) is IndependenceStatus.INDEPENDENT
    assert assess_independence(["Alan Turing"], ["Alan Turing"]) is IndependenceStatus.AUTHOR
    assert assess_independence([], ["Alan Turing"]) is IndependenceStatus.UNKNOWN


# Resolution and fetch -----------------------------------------------------


def test_doi_dataset_is_fetched_and_cached(tmp_path: Path) -> None:
    requests: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(str(request.url))
        if str(request.url).startswith("https://api.crossref.org/works/"):
            return httpx.Response(
                200,
                headers={"content-type": "application/json"},
                json=_crossref_dataset(),
            )
        if str(request.url).endswith("/cohort.csv"):
            return httpx.Response(200, headers={"content-type": "text/csv"}, content=_CSV)
        return httpx.Response(404)

    resolver = Resolver(cache_dir=tmp_path / "cache", client=_client(handler))
    with resolver:
        first = run_resolution(
            [_identifier()],
            resolver,
            run_id=_RUN_ID,
            paper_id=_PAPER_ID,
            paper_authors=["Alan Turing"],
        )
        second = run_resolution(
            [_identifier()],
            resolver,
            run_id=_RUN_ID,
            paper_id=_PAPER_ID,
            paper_authors=["Alan Turing"],
        )

    card = first.cards[0]
    assert card.name == "Public cohort"
    assert card.access_status is ResourceAccess.OPEN
    assert card.independence is IndependenceStatus.INDEPENDENT
    assert card.tables[0].headers == ["sample_id", "group", "score"]
    assert card.sample_sizes == ["rows=2"]
    assert card.sha256 == _hash(_CSV.decode())
    assert first.spans and first.spans[0].span_id == "R1"
    assert first.files and first.files[0].tier is EvidenceTier.INDEPENDENT_DATA
    assert first.slices["R1"].in_scope is True
    assert "sample_id" in first.slices["R1"].content
    assert second.fetches[0].sha256 == first.fetches[0].sha256
    # Second run reuses the cache: the metadata and content endpoints are not hit again.
    assert len(requests) == 2


def test_resolver_accepts_a_transport_without_a_client(tmp_path: Path) -> None:
    transport = httpx.MockTransport(
        lambda _request: httpx.Response(200, headers={"content-type": "text/csv"}, content=_CSV)
    )
    with Resolver(cache_dir=tmp_path / "cache", transport=transport) as resolver:
        outcome = resolver.resolve(
            _identifier(
                "https://raw.githubusercontent.com/example/data/main/cohort.csv", kind="url"
            ),
            run_id=_RUN_ID,
            paper_id=_PAPER_ID,
            resource_id="R1",
            evidence_id="R1",
        )

    assert outcome.card is not None
    assert outcome.card.resource_type is ResourceType.DATASET
    assert outcome.fetch.access_status is ResourceAccess.OPEN


def test_journal_article_is_forbidden(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"content-type": "application/json"},
            json={"message": {"type": "journal-article", "title": ["A paper"]}},
        )

    with Resolver(cache_dir=tmp_path / "cache", client=_client(handler)) as resolver:
        outcome = resolver.resolve(
            _identifier(),
            run_id=_RUN_ID,
            paper_id=_PAPER_ID,
            resource_id="R1",
            evidence_id="R1",
        )

    assert outcome.card is None
    assert outcome.fetch.failure_class == FAILURE_FORBIDDEN_TYPE


def test_doi_content_that_is_a_pdf_is_forbidden(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if str(request.url).startswith("https://api.crossref.org/works/"):
            return httpx.Response(
                200,
                headers={"content-type": "application/json"},
                json=_crossref_dataset(
                    "https://raw.githubusercontent.com/example/data/main/paper.pdf"
                ),
            )
        return httpx.Response(200, headers={"content-type": "application/pdf"}, content=b"%PDF")

    with Resolver(cache_dir=tmp_path / "cache", client=_client(handler)) as resolver:
        outcome = resolver.resolve(
            _identifier(),
            run_id=_RUN_ID,
            paper_id=_PAPER_ID,
            resource_id="R1",
            evidence_id="R1",
        )

    assert outcome.card is None
    assert outcome.fetch.failure_class == FAILURE_FORBIDDEN_TYPE


def test_unknown_doi_is_unknown_identifier(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404)

    with Resolver(cache_dir=tmp_path / "cache", client=_client(handler)) as resolver:
        outcome = resolver.resolve(
            _identifier("10.9999/absent"),
            run_id=_RUN_ID,
            paper_id=_PAPER_ID,
            resource_id="R1",
            evidence_id="R1",
        )

    assert outcome.card is None
    assert outcome.fetch.failure_class == "unknown_identifier"


def test_datacite_is_used_when_crossref_has_no_record(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url.startswith("https://api.crossref.org/"):
            return httpx.Response(404)
        if url.startswith("https://api.datacite.org/dois/"):
            return httpx.Response(
                200,
                headers={"content-type": "application/json"},
                json={
                    "data": {
                        "attributes": {
                            "types": {"resourceTypeGeneral": "Dataset"},
                            "titles": [{"title": "DataCite cohort"}],
                            "creators": [{"name": "Grace Hopper"}],
                            "url": "https://raw.githubusercontent.com/example/data/main/cohort.csv",
                            "rightsList": [
                                {"rightsUri": "https://creativecommons.org/licenses/by/4.0/"}
                            ],
                        }
                    }
                },
            )
        if url.endswith("/cohort.csv"):
            return httpx.Response(200, headers={"content-type": "text/csv"}, content=_CSV)
        return httpx.Response(404)

    with Resolver(cache_dir=tmp_path / "cache", client=_client(handler)) as resolver:
        outcome = resolver.resolve(
            _identifier(),
            run_id=_RUN_ID,
            paper_id=_PAPER_ID,
            resource_id="R1",
            evidence_id="R1",
            paper_authors=["Alan Turing"],
        )

    assert outcome.card is not None
    assert outcome.card.name == "DataCite cohort"
    assert outcome.card.independence is IndependenceStatus.INDEPENDENT


def test_size_cap_stops_the_fetch_without_partial_content(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"content-type": "text/csv"},
            content=b"a,b\n" + b"1,2\n" * 1000,
        )

    with Resolver(
        cache_dir=tmp_path / "cache",
        client=_client(handler),
        max_bytes=16,
    ) as resolver:
        outcome = resolver.resolve(
            _identifier(
                "https://raw.githubusercontent.com/example/data/main/cohort.csv", kind="url"
            ),
            run_id=_RUN_ID,
            paper_id=_PAPER_ID,
            resource_id="R1",
            evidence_id="R1",
        )

    assert outcome.fetch.failure_class == FAILURE_SIZE_CAP
    assert outcome.card is None


def test_one_allowlisted_redirect_is_followed(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if str(request.url).endswith("/start.csv"):
            return httpx.Response(
                302,
                headers={
                    "location": "https://raw.githubusercontent.com/example/data/main/final.csv"
                },
            )
        if str(request.url).endswith("/final.csv"):
            return httpx.Response(200, headers={"content-type": "text/csv"}, content=_CSV)
        return httpx.Response(404)

    with Resolver(cache_dir=tmp_path / "cache", client=_client(handler)) as resolver:
        outcome = resolver.resolve(
            _identifier(
                "https://raw.githubusercontent.com/example/data/main/start.csv", kind="url"
            ),
            run_id=_RUN_ID,
            paper_id=_PAPER_ID,
            resource_id="R1",
            evidence_id="R1",
        )

    assert outcome.card is not None
    assert outcome.fetch.access_status is ResourceAccess.OPEN


def test_second_redirect_is_refused_as_http_error(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url.endswith("/one.csv"):
            return httpx.Response(302, headers={"location": "/two.csv"})
        if url.endswith("/two.csv"):
            return httpx.Response(302, headers={"location": "/three.csv"})
        return httpx.Response(200, headers={"content-type": "text/csv"}, content=_CSV)

    with Resolver(cache_dir=tmp_path / "cache", client=_client(handler)) as resolver:
        outcome = resolver.resolve(
            _identifier("https://raw.githubusercontent.com/example/data/main/one.csv", kind="url"),
            run_id=_RUN_ID,
            paper_id=_PAPER_ID,
            resource_id="R1",
            evidence_id="R1",
        )

    assert outcome.card is None
    assert outcome.fetch.failure_class == "http_error"


def test_unknown_host_is_never_requested(tmp_path: Path) -> None:
    requests: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(str(request.url))
        return httpx.Response(200)

    with Resolver(cache_dir=tmp_path / "cache", client=_client(handler)) as resolver:
        outcome = resolver.resolve(
            _identifier("https://evil.example.com/data.csv", kind="url"),
            run_id=_RUN_ID,
            paper_id=_PAPER_ID,
            resource_id="R1",
            evidence_id="R1",
        )

    assert outcome.fetch.failure_class == FAILURE_HOST_NOT_ALLOWED
    assert requests == []


def test_controlled_response_becomes_a_controlled_card(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403)

    with Resolver(cache_dir=tmp_path / "cache", client=_client(handler)) as resolver:
        outcome = resolver.resolve(
            _identifier("https://www.ncbi.nlm.nih.gov/geo/query/acc.cgi?acc=GSE1", kind="url"),
            run_id=_RUN_ID,
            paper_id=_PAPER_ID,
            resource_id="R1",
            evidence_id="R1",
        )

    assert outcome.card is not None
    assert outcome.card.access_status is ResourceAccess.CONTROLLED
    assert outcome.fetch.failure_class == FAILURE_ACCESS_CONTROLLED
    assert outcome.span is None


# Catalog ------------------------------------------------------------------


def test_incomplete_card_marks_unknown_fields() -> None:
    card = build_card(
        paper_id=_PAPER_ID,
        resource_id="R1",
        evidence_id="R1",
        identifier="GSE12345",
        url="https://www.ncbi.nlm.nih.gov/geo/query/acc.cgi?acc=GSE12345",
        resource_type=ResourceType.DATASET,
        title=None,
        description=None,
        license=None,
        access_status=ResourceAccess.OPEN,
        independence=IndependenceStatus.UNKNOWN,
        authors=[],
        accessions=[],
        body=None,
        content_type="",
        http_status=200,
        sha256=None,
        size_bytes=None,
        failure_class=None,
    )

    assert card.license == "unknown"
    assert card.name.startswith("acc.cgi")
    assert {"license", "tables", "sample_size", "content"} <= set(card.unknown)


def test_catalog_summary_never_contains_cell_values() -> None:
    tables, samples, description, unknown = summarize_content(
        name="cohort",
        url="https://raw.githubusercontent.com/example/data/main/cohort.csv",
        content_type="text/csv",
        body=_CSV,
    )

    rendered = json.dumps([table.model_dump() for table in tables]) + description
    assert tables[0].headers == ["sample_id", "group", "score"]
    assert samples == ["rows=2"]
    assert "control" not in rendered
    assert "10" not in rendered.split("rows=2")[0]
    assert unknown == []


def test_github_api_card_is_code() -> None:
    card = build_card(
        paper_id=_PAPER_ID,
        resource_id="R1",
        evidence_id="R1",
        identifier="https://github.com/example/analysis",
        url="https://api.github.com/repos/example/analysis",
        resource_type=ResourceType.CODE,
        title="example/analysis",
        description="Analysis code for the study",
        license="MIT",
        access_status=ResourceAccess.OPEN,
        independence=IndependenceStatus.UNKNOWN,
        authors=[],
        accessions=["example/analysis"],
        body=b'{"full_name":"example/analysis","description":"Analysis code"}',
        content_type="application/json",
        http_status=200,
        sha256=_hash("code"),
        size_bytes=10,
        failure_class=None,
    )

    assert card.resource_type is ResourceType.CODE
    assert card.evidence_available is False
    assert "independence_unknown" in render_card_line(card)


# Store --------------------------------------------------------------------


def test_fetch_and_resource_round_trip(tmp_path: Path) -> None:
    database = Database(tmp_path / "run.sqlite")
    database.migrate()
    repository = Repository(database)
    repository.insert_run(_manifest(resolve_enabled=True))
    card = _card()
    fetch = FetchRecord(
        fetch_id="fetch-1",
        run_id=_RUN_ID,
        paper_id=_PAPER_ID,
        identifier=card.identifier,
        url="https://raw.githubusercontent.com/example/data/main/cohort.csv",
        doi=card.identifier,
        resource_type=ResourceType.DATASET,
        license=card.license,
        size_bytes=len(_CSV),
        access_status=ResourceAccess.OPEN,
        http_status=200,
        sha256=card.sha256,
        failure_class=None,
        created_at="2026-01-01T00:00:00+00:00",
    )
    repository.insert_fetch(fetch)
    repository.insert_resource(_RUN_ID, card, "2026-01-01T00:00:00+00:00")

    manifest = repository.get_run(_RUN_ID)
    assert manifest is not None
    assert manifest.resolve_enabled is True
    assert repository.get_fetches(_RUN_ID, _PAPER_ID) == [fetch]
    assert repository.get_resources(_RUN_ID, _PAPER_ID) == [card]
    assert repository.get_resource(_RUN_ID, _PAPER_ID, "R1") == card
    serialized = json.dumps(
        [record.model_dump(mode="json") for record in repository.get_fetches(_RUN_ID)]
    )
    assert "authorization" not in serialized.lower()
    assert "api_key" not in serialized.lower()


def test_schema_migrates_an_old_runs_table_with_resolve_disabled(tmp_path: Path) -> None:
    database = Database(tmp_path / "run.sqlite")
    database.migrate()
    repository = Repository(database)
    repository.insert_run(_manifest(resolve_enabled=True))
    connection = database.connect()
    _ = connection.execute("ALTER TABLE runs DROP COLUMN resolve_enabled")
    _ = connection.execute(f"PRAGMA user_version = {SCHEMA_VERSION - 1}")

    database.migrate()

    manifest = repository.get_run(_RUN_ID)
    assert manifest is not None
    assert manifest.resolve_enabled is False
    columns = {str(row[1]) for row in connection.execute("PRAGMA table_info(runs)")}
    assert "resolve_enabled" in columns


# Prompt, review, render, and linter --------------------------------------


def test_review_prompt_includes_the_catalog_but_not_the_body() -> None:
    card = _card()
    request = build_review_request(
        paper_id=_PAPER_ID,
        visible_spans=[_span("Visible paper text.")],
        tables=[],
        figures=[],
        data_previews=[],
        claims=[],
        policy=policy_module,
        output_schema={"type": "object"},
        resource_catalog=[card],
    )
    content = request.messages[1].content

    assert "RESOURCE CATALOG" in content
    assert "[R1]" in content
    assert "sha256=" in content
    assert "control" not in content
    assert "10,12" not in content
    assert "<<<PAPER_DATA" in content


def test_reviewer_prompt_is_unchanged_without_a_catalog() -> None:
    common: dict[str, Any] = {
        "paper_id": _PAPER_ID,
        "visible_spans": [_span("Visible paper text.")],
        "tables": [],
        "figures": [],
        "data_previews": [],
        "claims": [],
        "policy": __import__("aivony.policy", fromlist=["policy"]),
        "output_schema": {"type": "object"},
    }
    default = build_review_request(**common)
    explicit_empty = build_review_request(**common, resource_catalog=[])

    assert default.messages == explicit_empty.messages


def test_linter_accepts_a_stored_independent_resource(tmp_path: Path) -> None:
    card = _card()
    paper_span = _span("The public cohort reports two samples.")
    resource_span = _span(
        render_card_line(card),
        span_id="R1",
        file="resources/R1.catalog",
        kind=LocatorKind.FILE_LINE,
    )
    reference = EvidenceRef(
        span_id="R1",
        locator=resource_span.to_locator(),
        text=resource_span.text,
        tier=EvidenceTier.INDEPENDENT_DATA,
        source_kind=SourceKind.FILE,
        matches_claim=True,
    )
    repository = _repository(tmp_path, [paper_span, resource_span], card)

    report = lint(_dossier(card, reference=reference, stored_span=paper_span), repository, _RUN_ID)

    assert report.ok
    assert report.findings == []


def test_linter_rejects_a_controlled_resource_at_independent_data(tmp_path: Path) -> None:
    card = _card(
        access=ResourceAccess.CONTROLLED,
        independence=IndependenceStatus.UNKNOWN,
        failure=FAILURE_ACCESS_CONTROLLED,
        sha=None,
    )
    paper_span = _span("The public cohort reports two samples.")
    resource_span = _span(
        render_card_line(card),
        span_id="R1",
        file="resources/R1.catalog",
        kind=LocatorKind.FILE_LINE,
    )
    reference = EvidenceRef(
        span_id="R1",
        locator=resource_span.to_locator(),
        text=resource_span.text,
        tier=EvidenceTier.INDEPENDENT_DATA,
        source_kind=SourceKind.FILE,
        matches_claim=True,
    )
    repository = _repository(tmp_path, [paper_span, resource_span], card)

    report = lint(_dossier(card, reference=reference, stored_span=paper_span), repository, _RUN_ID)

    assert not report.ok
    assert any(finding.rule == "independent_data" for finding in report.findings)


def test_linter_rejects_a_fabricated_independent_resource(tmp_path: Path) -> None:
    card = _card()
    paper_span = _span("The public cohort reports two samples.")
    resource_span = _span(
        render_card_line(card),
        span_id="R1",
        file="resources/R1.catalog",
        kind=LocatorKind.FILE_LINE,
    )
    reference = EvidenceRef(
        span_id="R1",
        locator=resource_span.to_locator(),
        text=resource_span.text,
        tier=EvidenceTier.INDEPENDENT_DATA,
        source_kind=SourceKind.FILE,
        matches_claim=True,
    )
    repository = _repository(tmp_path, [paper_span, resource_span], None)

    report = lint(_dossier(card, reference=reference, stored_span=paper_span), repository, _RUN_ID)

    assert not report.ok
    messages = [
        finding.message for finding in report.findings if finding.rule == "independent_data"
    ]
    assert any("no stored resource" in message for message in messages)


def test_render_shows_resource_status_without_the_body() -> None:
    card = _card(
        access=ResourceAccess.CONTROLLED,
        independence=IndependenceStatus.UNKNOWN,
        failure=FAILURE_ACCESS_CONTROLLED,
        sha=None,
    )
    span = _span("The public cohort reports two samples.")
    record = DossierRecord(
        policy_version=POLICY_VERSION,
        paper_id=_PAPER_ID,
        summary="A summary.",
        main_claims=[],
        evidence_check=[],
        metadata={
            "resource_resolution": {
                "enabled": True,
                "identifiers": ["10.5281/zenodo.12345"],
                "attempted": 1,
                "catalog_size": 1,
                "evidence_cards": 0,
                "failure_classes": [FAILURE_ACCESS_CONTROLLED],
                "note": "independent_data is unavailable for the controlled card.",
            },
            "resource_catalog": [card.model_dump(mode="json")],
        },
        parse_quality=[],
    )

    class _Resolver:
        def get_span(self, span_id: str) -> Span | None:
            return span if span_id == span.span_id else None

        def get_derived_value(self, derived_id: str) -> None:
            return None

        def is_quarantined(self, **_kwargs: object) -> bool:
            return False

        def get_policy_version(self, run_id: str) -> str:
            return POLICY_VERSION

        def get_parse_quality(self, run_id: str, paper_id: str) -> list[Any]:
            return []

    markdown = render_dossier(record, _Resolver())  # pyright: ignore[reportArgumentType]

    assert "## Resources" in markdown
    assert "controlled" in markdown
    assert "unavailable" in markdown
    assert "sample_id" not in markdown


# Tools and service --------------------------------------------------------


def test_fetch_tool_never_fetches_and_requires_an_in_scope_slice(tmp_path: Path) -> None:
    from aivony.inspect.tools import ToolContext, execute_tool
    from aivony.parse import ParsedDocument

    parsed = ParsedDocument(
        paper_id=_PAPER_ID,
        files=[_file("paper.pdf")],
        pages=[],
        tables=[],
        figures=[],
        spans=[],
        parse_quality=[],
        data_documents=[],
        text_docs=[],
    )
    context = ToolContext(
        parsed=parsed,
        files=parsed.files,
        paper_dir=tmp_path,
        run_id=_RUN_ID,
        paper_id=_PAPER_ID,
        allow_exec=False,
        sandbox=None,
        resolver_enabled=True,
        resource_slices={
            "R1": ResourceSlice(resource_id="R1", content="[R1] catalog line"),
            "R2": ResourceSlice(
                resource_id="R2",
                content="[R2] out of scope",
                in_scope=False,
            ),
        },
    )

    ok = execute_tool("fetch_resource", json.dumps({"resource_id": "R1"}), context)
    missing = execute_tool("fetch_resource", json.dumps({"resource_id": "R9"}), context)
    outside = execute_tool("fetch_resource", json.dumps({"resource_id": "R2"}), context)

    assert ok.ok
    assert "catalog line" in ok.content
    assert not missing.ok
    assert "unknown_identifier" in missing.content
    assert not outside.ok
    assert "no network request" in outside.content


def test_service_off_makes_no_resolver_and_records_disabled(
    tmp_path: Path,
    fixture_llm: LLMClient,
    mini_paper_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def boom(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("the resolver must not be constructed when disabled")

    monkeypatch.setattr("aivony.service.review_service.Resolver", boom)
    service = ReviewService(
        AppConfig(data_root=str(tmp_path / "data")),
        out=tmp_path / "run",
        llm=fixture_llm,
    )

    result = service.start(mini_paper_dir)

    assert result.exit_code == 0
    assert result.resolve_enabled is False
    database = Database(tmp_path / "data" / "runs" / result.run_id / "run.sqlite")
    database.migrate()
    repository = Repository(database)
    stored_manifest = repository.get_run(result.run_id)
    assert stored_manifest is not None
    assert stored_manifest.resolve_enabled is False
    assert repository.get_fetches(result.run_id) == []
    database.close()


def test_service_on_with_no_identifiers_records_not_run(
    tmp_path: Path,
    fixture_llm: LLMClient,
    mini_paper_dir: Path,
) -> None:
    service = ReviewService(
        AppConfig(data_root=str(tmp_path / "data")),
        out=tmp_path / "run",
        llm=fixture_llm,
        mock=True,
        resolve_enabled=True,
    )

    result = service.start(mini_paper_dir)

    assert result.exit_code == 0
    assert result.resolve_enabled is True
    dossier = json.loads(Path(result.papers[0].dossier_paths["json"]).read_text(encoding="utf-8"))
    resolution = dossier["metadata"]["resource_resolution"]
    assert resolution["enabled"] is True
    assert resolution["attempted"] == 0
    assert resolution["identifiers"] == []
    assert dossier["metadata"]["resource_catalog"] == []
    markdown = Path(result.papers[0].dossier_paths["markdown"]).read_text(encoding="utf-8")
    assert "## Resources" in markdown


def test_resource_card_rejects_unknown_fields() -> None:
    card = _card()
    payload = card.model_dump(mode="json")
    payload["body"] = "raw"
    with pytest.raises(ValidationError):
        ResourceCard.model_validate(payload)


def test_manifest_requires_the_new_resolve_default() -> None:
    manifest = _manifest()
    assert manifest.resolve_enabled is False
    legacy = _manifest(resolve_enabled=True)
    assert legacy.resolve_enabled is True


def test_plan_preview_does_not_fetch(
    tmp_path: Path,
    mini_paper_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from aivony.service import plan

    def boom(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("plan must not create an HTTP client")

    monkeypatch.setattr("aivony.resolve.resolver.httpx.Client", boom)
    report = plan(
        mini_paper_dir,
        None,
        AppConfig(data_root=str(tmp_path / "data")),
        resolve=True,
    )

    assert report.resolve_enabled is True
    assert report.papers[0].resource_identifiers == []


def test_plan_lists_in_scope_identifiers_from_a_visible_supplement(
    tmp_path: Path,
    mini_paper_dir: Path,
) -> None:
    import shutil

    from aivony.service import plan

    paper = tmp_path / "paper"
    _ = shutil.copytree(mini_paper_dir, paper)
    _ = (paper / "supplements" / "notes.py").write_text(
        "# Data: doi:10.5281/zenodo.12345 and GSE12345.\n", encoding="utf-8"
    )
    _ = (paper / "sources.csv").write_text(
        "file,material_type\npaper.pdf,Article PDF\nsupplements/notes.py,Supplement PDF\n",
        encoding="utf-8",
    )

    report = plan(paper, None, AppConfig(data_root=str(tmp_path / "data")), resolve=True)

    identifiers = report.papers[0].resource_identifiers
    assert "10.5281/zenodo.12345" in identifiers
    assert "GSE12345" in identifiers


# Full pipeline with a synthetic paper -------------------------------------

_PAGE_LINES = (
    "Ada Byron, Charles Babbage",
    "The public cohort reports two samples.",
    "The intervention improved the score.",
    "Biomarker X predicts the outcome.",
    "The groups differ in mean score.",
    "The study enrolled 120 adults.",
    "Data: doi:10.5281/zenodo.12345",
)
_CLAIMS = (
    ("C1", "The public cohort reports two samples."),
    ("C2", "The intervention improved the score."),
    ("C3", "Biomarker X predicts the outcome."),
    ("C4", "The groups differ in mean score."),
    ("C5", "The study enrolled 120 adults."),
)


def _write_pdf(path: Path, lines: tuple[str, ...]) -> None:
    import reportlab.pdfgen.canvas as reportlab_canvas

    canvas = reportlab_canvas.Canvas(str(path))  # pyright: ignore[reportUnknownMemberType]
    y = 800
    for line in lines:
        canvas.drawString(72, y, line)  # pyright: ignore[reportUnknownMemberType]
        y -= 20
    canvas.save()  # pyright: ignore[reportUnknownMemberType]


class _PipelineLLM:
    """Deterministic extractor/classifier/reviewer for the synthetic paper."""

    def complete(self, role: Role, request: LLMRequest) -> LLMResponse:
        if role is Role.EXTRACTOR:
            payload: dict[str, Any] = {
                "claims": [
                    {
                        "text": text,
                        "span_id": "S1",
                        "is_main": True,
                        "is_central": claim_id == "C1",
                        "quantitative": False,
                    }
                    for claim_id, text in _CLAIMS
                ]
            }
        elif role is Role.CLASSIFIER:
            payload = {
                "claims": [
                    {
                        "claim_id": claim_id,
                        "claim_type": "descriptive",
                        "reason": "Synthetic descriptive sentence.",
                    }
                    for claim_id, _text in _CLAIMS
                ]
            }
        else:
            verdicts: list[dict[str, Any]] = [
                {
                    "claim_id": "C1",
                    "value": "Verified",
                    "reason_code": "evidence_supports",
                    "basis_code": "internal_consistency",
                    "basis_refs": [],
                    "evidence_confidence": "high",
                    "evidence_confidence_rationale": ("The public cohort is independent and open."),
                    "evidence_span_ids": ["R1"],
                    "conflict_span_ids": [],
                }
            ]
            for claim_id, _text in _CLAIMS[1:]:
                verdicts.append(
                    {
                        "claim_id": claim_id,
                        "value": "Cannot be assessed",
                        "reason_code": "inference_standard_not_met",
                        "basis_code": "none",
                        "basis_refs": [],
                        "evidence_confidence": "low",
                        "evidence_confidence_rationale": (
                            "The synthetic paragraph reports no adequate design."
                        ),
                        "evidence_span_ids": [],
                        "conflict_span_ids": [],
                    }
                )
            candidates: list[dict[str, Any]] = [
                {
                    "claim_id": "C1",
                    "span_id": "R1",
                    "rank": 1,
                    "selected": True,
                    "reject_reason": None,
                },
                {
                    "claim_id": "C1",
                    "span_id": "S1",
                    "rank": 2,
                    "selected": False,
                    "reject_reason": "The paper text is not independent evidence.",
                },
            ]
            for claim_id, _text in _CLAIMS[1:]:
                candidates.extend(
                    [
                        {
                            "claim_id": claim_id,
                            "span_id": "S1",
                            "rank": 1,
                            "selected": True,
                            "reject_reason": None,
                        },
                        {
                            "claim_id": claim_id,
                            "span_id": "R1",
                            "rank": 2,
                            "selected": False,
                            "reject_reason": "The cohort does not test this claim.",
                        },
                    ]
                )
            payload = {
                "summary": (
                    "The synthetic paper supports one descriptive claim with a public "
                    "cohort; the other claims do not meet the policy standard."
                ),
                "claim_types": [],
                "evidence_candidates": candidates,
                "verdicts": verdicts,
                "data_code_plan": {
                    "files": [],
                    "tiers": [],
                    "checks": [],
                    "execution_status": "not_run",
                    "isolation_tier": "none",
                    "outcomes": ["catalog only"],
                },
                "vision_needs": [],
                "derived_values": [],
                "reporting_gaps": [],
                "questions": [],
                "recommendation": {
                    "decision": "Major revision",
                    "confidence_percent": 55,
                    "rationale": (
                        "One claim is verified; the remaining claims cannot be assessed."
                    ),
                    "basis_refs": ["C1"],
                },
            }
        call = LLMCall(
            call_id=f"{role.value}-{request.paper_id or 'none'}",
            run_id=request.run_id,
            paper_id=request.paper_id,
            role=role,
            provider_id="test",
            configured_model="test",
            provider_model_version="test",
            prompt_hash=prompt_hash(request, "test"),
            finish_reason="stop",
            latency_ms=0,
            created_at="2026-01-01T00:00:00+00:00",
        )
        return LLMResponse(
            text=json.dumps(payload, sort_keys=True),
            data=payload,
            provider_model_version="test",
            latency_ms=0,
            call=call,
        )


def test_mock_mode_never_opens_a_network_client(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    paper_dir = tmp_path / "paper"
    paper_dir.mkdir()
    _write_pdf(paper_dir / "paper.pdf", _PAGE_LINES)
    _ = (paper_dir / "sources.csv").write_text(
        "file,material_type\npaper.pdf,Article PDF\n", encoding="utf-8"
    )
    ingested = ingest_files(paper_dir, None)
    paper = ingested.papers[0]
    parsed = parse_folder(paper.files, paper.paper_id, paper.path)
    manifests = classify_pages(parsed)
    paths = prepare_run(tmp_path / "run", str(tmp_path / "data"), False)
    database = Database(paths.run_db)
    database.migrate()
    repository = Repository(database)
    repository.insert_run(_manifest(run_id=paths.run_id))
    service = ReviewService(
        AppConfig(data_root=str(tmp_path / "data")),
        mock=True,
        out=tmp_path / "run",
    )

    def boom(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("a mock run must not create a resolver client")

    monkeypatch.setattr("aivony.service.review_service.Resolver", boom)

    resolution = service._resolve_resources(  # pyright: ignore[reportPrivateUsage]
        repository,
        paths,
        paper,
        parsed,
        manifests,
        lambda _event, _payload: None,
    )

    assert resolution.identifiers
    assert resolution.fetches == []
    assert resolution.cards == []
    assert repository.get_fetches(paths.run_id) == []
    skipped = repository.get_event_record(paths.run_id, "resolution_skipped")
    assert skipped is not None
    assert skipped["reason"] == "mock_mode_has_no_network"
    database.close()


def test_full_pipeline_resolves_and_uses_an_independent_dataset(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if str(request.url).startswith("https://api.crossref.org/works/"):
            return httpx.Response(
                200,
                headers={"content-type": "application/json"},
                json=_crossref_dataset(),
            )
        if str(request.url).endswith("/cohort.csv"):
            return httpx.Response(200, headers={"content-type": "text/csv"}, content=_CSV)
        return httpx.Response(404)

    paper = tmp_path / "paper"
    paper.mkdir()
    _write_pdf(paper / "paper.pdf", _PAGE_LINES)
    _ = (paper / "sources.csv").write_text(
        "file,material_type\npaper.pdf,Article PDF\n", encoding="utf-8"
    )
    resolver = Resolver(cache_dir=tmp_path / "cache", client=_client(handler))
    service = ReviewService(
        AppConfig(data_root=str(tmp_path / "data")),
        out=tmp_path / "run",
        llm=_PipelineLLM(),
        resolve_enabled=True,
        resource_resolver=resolver,
    )

    result = service.start(paper)

    assert result.exit_code == 0
    assert result.errors == []
    assert result.papers[0].validation_status == "ok"
    dossier = json.loads(Path(result.papers[0].dossier_paths["json"]).read_text(encoding="utf-8"))
    assert dossier["metadata"]["resource_resolution"]["catalog_size"] == 1
    assert dossier["metadata"]["resource_resolution"]["evidence_cards"] == 1
    verdict = next(entry for entry in dossier["evidence_check"] if entry["claim_id"] == "C1")
    assert verdict["verdict"]["value"] == "Verified"
    assert verdict["verdict"]["evidence_refs"][0]["span_id"] == "R1"
    assert verdict["verdict"]["evidence_refs"][0]["tier"] == "independent_data"
    markdown = Path(result.papers[0].dossier_paths["markdown"]).read_text(encoding="utf-8")
    assert "## Resources" in markdown
    assert "1,control,10" not in markdown
    database = Database(tmp_path / "data" / "runs" / result.run_id / "run.sqlite")
    repository = Repository(database)
    fetches = repository.get_fetches(result.run_id, "paper")
    resources = repository.get_resources(result.run_id, "paper")
    assert len(fetches) == 1
    assert fetches[0].failure_class is None
    assert fetches[0].sha256 == _hash(_CSV.decode())
    assert len(resources) == 1
    assert resources[0].access_status is ResourceAccess.OPEN
    assert resources[0].independence is IndependenceStatus.INDEPENDENT
    database.close()
