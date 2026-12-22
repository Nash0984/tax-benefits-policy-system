from __future__ import annotations

import base64
import hashlib
import json
import os
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import patch

import httpx
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from fastapi.testclient import TestClient

from policy_system.interfaces.cli import create_default_service, reset_default_service
from policy_system.interfaces.http_api import (
    EvaluationRequest,
    PolicyService,
    create_app_and_mcp,
)
from policy_system.interfaces.policy_chat import ChatRequest, LLMClientProtocol
from policy_system.persistence.blob_storage import (
    GcsKmsPresignedStorageAdapter,
    build_object_storage_from_env,
)
from policy_system.persistence.seed_repository import SeedSqlMemoryRepository
from policy_system.rules.evaluator import DwellingAndCaseFacts
from policy_system.rules.household_units import PersonFact
from policy_system.verification.z3_session import (
    AmbiguityBranchSpec,
    ElectionOptionSpec,
    FactAssertion,
    verify_response_against_z3_proof,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
SEED_SQL_PATH = REPO_ROOT / "migrations" / "002_seed_programs.sql"


class _ContradictoryMockLLM(LLMClientProtocol):
    provider_name = "mock-contradict"

    def run_with_tools(
        self,
        *,
        system_prompt: str,
        messages: list[dict[str, Any]],
        tools_spec: list[dict[str, Any]],
        tool_executor: Any,
    ) -> str:
        return "Based on your household profile, your household is eligible for SNAP."


def _base_case(jurisdiction: str = "pa", as_of_date: date = date(2026, 12, 8)) -> DwellingAndCaseFacts:
    return DwellingAndCaseFacts(
        jurisdiction=jurisdiction,
        as_of_date=as_of_date,
        monthly_rent_or_mortgage_cents=95000,
        utility_allowance_tier="hcsua",
        has_hcsua_or_liheap_gt_20=True,
        countable_resources_cents=50000,
    )


def test_z3_session_accumulation_and_evaluate_household_pruning() -> None:
    repo = SeedSqlMemoryRepository(SEED_SQL_PATH)
    svc = PolicyService(repo)
    app, _ = create_app_and_mcp(lambda: svc)
    client = TestClient(app)

    members = [
        PersonFact(
            person_id="p1",
            age=34,
            monthly_wages_cents=None,
            monthly_unearned_income_cents=0,
        )
    ]
    case = _base_case()

    # 1. evaluate_household populates remaining_unknown_fields and pruned_irrelevant_count
    ev = svc.evaluate_household(EvaluationRequest(audience="caseworker", members=members, case=case))
    assert ev.pruned_irrelevant_count >= 1
    assert any(u.field_name == "wages_cents" for u in ev.remaining_unknown_fields)

    # 2. Multi-turn Z3 session API accumulates facts monotonically
    create_resp = client.post(
        "/api/v1/sessions/create",
        json={
            "agency_id": "pa-dhs-cao-phl",
            "members": [m.model_dump(mode="json") for m in members],
            "case": case.model_dump(mode="json"),
        },
    )
    assert create_resp.status_code == 200
    session_id = create_resp.json()["session_id"]

    turn1 = client.post(
        "/api/v1/sessions/turn",
        json={
            "session_id": session_id,
            "assertions": [
                FactAssertion(
                    field_name="monthly_wages_cents",
                    person_id="p1",
                    value=180000,
                    source="user_nl",
                ).model_dump(mode="json")
            ],
            "programs": ["SNAP"],
        },
    )
    assert turn1.status_code == 200
    t1_data = turn1.json()
    assert t1_data["turn_count"] == 1
    assert t1_data["requires_human_authorization"] is True
    assert "Calculation is not authorization" in t1_data["authorization_notice"]
    assert "SNAP" in t1_data["eligible_programs"]
    assert not any(u["field_name"] == "wages_cents" for u in t1_data["remaining_unknowns"])


def test_z3_ambiguity_branching_divergent_and_agreeing() -> None:
    repo = SeedSqlMemoryRepository(SEED_SQL_PATH)
    svc = PolicyService(repo)
    app, _ = create_app_and_mcp(lambda: svc)
    client = TestClient(app)

    members = [
        PersonFact(
            person_id="p1",
            age=31,
            monthly_wages_cents=150000,
            monthly_unearned_income_cents=0,
        )
    ]
    case = _base_case()

    # Divergent branches: $1,500/mo vs $5,000/mo
    div_resp = client.post(
        "/api/v1/sessions/ambiguity",
        json={
            "members": [m.model_dump(mode="json") for m in members],
            "case": case.model_dump(mode="json"),
            "branches": [
                AmbiguityBranchSpec(
                    branch_id="b_monthly",
                    label="$1,500 monthly wages",
                    person_updates={"p1": {"monthly_wages_cents": 150000}},
                ).model_dump(mode="json"),
                AmbiguityBranchSpec(
                    branch_id="b_high",
                    label="$5,000 monthly wages",
                    person_updates={"p1": {"monthly_wages_cents": 500000}},
                ).model_dump(mode="json"),
            ],
        },
    )
    assert div_resp.status_code == 200
    div_data = div_resp.json()
    assert div_data["branches_agree"] is False
    assert len(div_data["divergent_programs"]) >= 1
    assert any(d["program"] == "SNAP" and d["delta_cents"] > 0 for d in div_data["divergent_programs"])
    assert "Please clarify" in div_data["recommended_clarifying_question"]

    # Agreeing branches: identical economic outcome
    agree_resp = client.post(
        "/api/v1/sessions/ambiguity",
        json={
            "members": [m.model_dump(mode="json") for m in members],
            "case": case.model_dump(mode="json"),
            "branches": [
                AmbiguityBranchSpec(
                    branch_id="b1",
                    label="Interpretation A",
                    person_updates={"p1": {"monthly_wages_cents": 150000}},
                ).model_dump(mode="json"),
                AmbiguityBranchSpec(
                    branch_id="b2",
                    label="Interpretation B",
                    person_updates={"p1": {"monthly_wages_cents": 150000}},
                ).model_dump(mode="json"),
            ],
        },
    )
    assert agree_resp.status_code == 200
    assert agree_resp.json()["branches_agree"] is True
    assert agree_resp.json()["divergent_programs"] == []


def test_z3_optimize_cross_program_elections() -> None:
    repo = SeedSqlMemoryRepository(SEED_SQL_PATH)
    svc = PolicyService(repo)
    app, _ = create_app_and_mcp(lambda: svc)
    client = TestClient(app)

    members = [
        PersonFact(
            person_id="p1",
            age=32,
            monthly_wages_cents=220000,
            monthly_unearned_income_cents=0,
        ),
        PersonFact(
            person_id="c1",
            claimed_as_dependent_by="p1",
            age=6,
            monthly_wages_cents=0,
            monthly_unearned_income_cents=0,
        ),
    ]
    case = _base_case(jurisdiction="pa")

    opt_resp = client.post(
        "/api/v1/sessions/optimize",
        json={
            "members": [m.model_dump(mode="json") for m in members],
            "case": case.model_dump(mode="json"),
        },
    )
    assert opt_resp.status_code == 200
    opt_data = opt_resp.json()
    assert opt_data["z3_optimizer_status"] == "OPTIMAL"
    assert opt_data["optimal_option_id"] in {"single", "hoh"}
    assert opt_data["witness_model"]["feasible"] is True
    assert opt_data["requires_human_authorization"] is True

    # Verify infeasible options are never selected by z3.Optimize
    infeas_resp = client.post(
        "/api/v1/sessions/optimize",
        json={
            "members": [m.model_dump(mode="json") for m in members],
            "case": case.model_dump(mode="json"),
            "options": [
                ElectionOptionSpec(
                    option_id="valid_opt",
                    label="Valid Single Election",
                    case_updates={"filing_status": "single"},
                    feasible=True,
                ).model_dump(mode="json"),
                ElectionOptionSpec(
                    option_id="invalid_opt",
                    label="Infeasible Election",
                    case_updates={"filing_status": "mfj"},
                    feasible=False,
                    infeasibility_reason="Not married.",
                ).model_dump(mode="json"),
            ],
        },
    )
    assert infeas_resp.status_code == 200
    assert infeas_resp.json()["optimal_option_id"] == "valid_opt"


def test_proof_carrying_llm_verification_blocks_contradicted_claim() -> None:
    repo = SeedSqlMemoryRepository(SEED_SQL_PATH)
    svc = PolicyService(repo, llm_client=_ContradictoryMockLLM())

    high_income_members = [
        PersonFact(
            person_id="p1",
            age=35,
            monthly_wages_cents=800000,
            monthly_unearned_income_cents=0,
        )
    ]
    case = _base_case(jurisdiction="pa")

    snap = svc.z3_sessions.evaluate_snapshot(
        session_id="s_verify",
        turn_count=1,
        agency_id="pa-dhs-cao-phl",
        members=high_income_members,
        case=case,
        programs=["SNAP"],
    )
    assert "SNAP" in snap.ineligible_programs
    assert "SNAP" in snap.unsat_cores_by_program

    bad_check = verify_response_against_z3_proof("Your household is eligible for SNAP.", snap)
    assert bad_check.passed is False
    assert len(bad_check.violations) >= 1

    good_check = verify_response_against_z3_proof("Your household is not eligible for SNAP.", snap)
    assert good_check.passed is True

    chat_resp = svc._chat.run_turn(
        ChatRequest(
            message="Am I eligible for SNAP?",
            jurisdiction="pa",
            as_of_date=date(2026, 12, 8),
            members=high_income_members,
            case=case,
            require_llm=True,
        )
    )
    assert chat_resp.status == "ENTAILMENT_FAILED"
    assert chat_resp.z3_proof_verification is not None
    assert chat_resp.z3_proof_verification.passed is False


def test_gcs_kms_presigned_storage_adapter_segregation_and_worm(monkeypatch) -> None:
    monkeypatch.setenv("FTI_DATABASE_URL", "configured-for-test")
    adapter = GcsKmsPresignedStorageAdapter(
        operational_bucket="test-operational",
        fti_bucket="test-fti",
        operational_kms_key_name="projects/test/locations/us/keyRings/test/cryptoKeys/operational",
        fti_kms_key_name="projects/test/locations/us/keyRings/test/cryptoKeys/fti",
        service_account_email="storage@test.invalid",
    )
    payload = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF\n"
    sha = hashlib.sha256(payload).hexdigest()
    now = datetime(2026, 12, 8, 18, 0, tzinfo=UTC)

    op_ticket = adapter.create_upload_ticket(
        agency_id="pa-dhs-cao-phl",
        case_id="case-100",
        object_id="paystub.pdf",
        is_fti=False,
        expected_mime_type="application/pdf",
        expected_sha256=sha,
        now_utc=now,
    )
    assert op_ticket.storage_domain == "operational"
    assert op_ticket.bucket == adapter.operational_bucket
    assert op_ticket.upload_url.startswith("https://storage.googleapis.com/")
    assert "X-Goog-Algorithm=GOOG4-RSA-SHA256" in op_ticket.upload_url
    assert adapter.verify_v4_url_signature(
        url=op_ticket.upload_url,
        method="PUT",
        signed_headers=op_ticket.required_headers,
    )
    assert not adapter.verify_v4_url_signature(
        url=op_ticket.upload_url + "0",
        method="PUT",
        signed_headers=op_ticket.required_headers,
    )

    fti_ticket = adapter.create_upload_ticket(
        agency_id="pa-dhs-cao-phl",
        case_id="case-100",
        object_id="form1040.pdf",
        is_fti=True,
        expected_mime_type="application/pdf",
        expected_sha256=sha,
        irc_authority_code="7216_vita",
        now_utc=now,
    )
    assert fti_ticket.storage_domain == "fti"
    assert fti_ticket.bucket == adapter.fti_bucket
    assert fti_ticket.bucket != op_ticket.bucket
    assert fti_ticket.kms_key_arn != op_ticket.kms_key_arn

    meta = adapter.put_via_ticket(
        fti_ticket,
        payload,
        "application/pdf",
        provided_headers=fti_ticket.required_headers,
        now_utc=now,
    )
    assert meta.sha256_digest == sha
    assert adapter.head_object(is_fti=True, object_key=fti_ticket.object_key) is not None

    dl_ticket = adapter.create_download_ticket(
        is_fti=True,
        object_key=fti_ticket.object_key,
        now_utc=now,
    )
    assert adapter.get_via_ticket(dl_ticket, now_utc=now) == payload

    try:
        adapter.delete_object(is_fti=True, object_key=fti_ticket.object_key, now_utc=now)
        raise AssertionError("Expected Bucket Lock WORM PermissionError")
    except PermissionError:
        pass


def test_stateless_intake_sessions_across_container_restarts_and_rls_isolation() -> None:
    shared_repo = SeedSqlMemoryRepository(SEED_SQL_PATH)
    svc_container_a = PolicyService(shared_repo)
    app_a, _ = create_app_and_mcp(lambda: svc_container_a)
    client_a = TestClient(app_a)

    members = [
        PersonFact(
            person_id="p1",
            age=29,
            monthly_wages_cents=None,
            monthly_unearned_income_cents=0,
        )
    ]
    case = _base_case(jurisdiction="pa")

    created = client_a.post(
        "/api/v1/sessions/create",
        json={
            "agency_id": "pa-dhs-cao-phl",
            "members": [m.model_dump(mode="json") for m in members],
            "case": case.model_dump(mode="json"),
        },
    )
    assert created.status_code == 200
    sid = created.json()["session_id"]

    t1 = client_a.post(
        "/api/v1/sessions/turn",
        json={
            "session_id": sid,
            "agency_id": "pa-dhs-cao-phl",
            "assertions": [
                FactAssertion(
                    field_name="monthly_wages_cents",
                    person_id="p1",
                    value=140000,
                ).model_dump(mode="json")
            ],
            "programs": ["SNAP"],
        },
    )
    assert t1.status_code == 200
    assert t1.json()["turn_count"] == 1

    # Simulate Cloud Run scale-to-zero / fresh container instance B backed by shared repository
    svc_container_b = PolicyService(shared_repo)
    app_b, _ = create_app_and_mcp(lambda: svc_container_b)
    client_b = TestClient(app_b)

    t2 = client_b.post(
        "/api/v1/sessions/turn",
        json={
            "session_id": sid,
            "agency_id": "pa-dhs-cao-phl",
            "assertions": [
                FactAssertion(
                    field_name="monthly_rent_or_mortgage_cents",
                    value=110000,
                ).model_dump(mode="json")
            ],
            "programs": ["SNAP"],
        },
    )
    assert t2.status_code == 200
    assert t2.json()["turn_count"] == 2
    assert "SNAP" in t2.json()["eligible_programs"]

    # Cross-agency RLS isolation: tx-hhsc cannot read or mutate pa-dhs-cao-phl session
    cross_agency_turn = client_b.post(
        "/api/v1/sessions/turn",
        json={
            "session_id": sid,
            "agency_id": "tx-hhsc",
            "assertions": [],
            "programs": ["SNAP"],
        },
    )
    assert cross_agency_turn.status_code == 404

    cross_agency_overwrite = client_b.post(
        "/api/v1/sessions/create",
        json={
            "agency_id": "tx-hhsc",
            "session_id": sid,
            "members": [m.model_dump(mode="json") for m in members],
            "case": case.model_dump(mode="json"),
        },
    )
    assert cross_agency_overwrite.status_code == 403


def test_app_lifespan_singleton_service_lifecycle() -> None:
    reset_default_service()
    with patch.dict(os.environ, {"POLICY_SYSTEM_ALLOW_SEED_SQL_DEV": "1"}, clear=False):
        svc_first = create_default_service()
        svc_second = create_default_service()
        assert svc_first is svc_second
        reset_default_service()
        svc_after_reset = create_default_service()
        assert svc_after_reset is not svc_first
        reset_default_service()


def test_gcs_iam_signblob_live_http_transport_and_cloud_run_env_selector(monkeypatch) -> None:
    sa_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    sa_pub = sa_key.public_key()
    pem_str = sa_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode("utf-8")

    # 1. Explicit PEM RSA key verification
    monkeypatch.setenv("FTI_DATABASE_URL", "configured-for-test")
    pem_adapter = GcsKmsPresignedStorageAdapter(
        operational_bucket="test-operational",
        fti_bucket="test-fti",
        operational_kms_key_name="projects/test/locations/us/keyRings/test/cryptoKeys/operational",
        fti_kms_key_name="projects/test/locations/us/keyRings/test/cryptoKeys/fti",
        service_account_email="storage@test.invalid",
        rsa_private_key_pem=pem_str,
    )
    payload = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF\n"
    sha = hashlib.sha256(payload).hexdigest()
    now = datetime(2026, 12, 8, 19, 0, tzinfo=UTC)
    pem_tkt = pem_adapter.create_upload_ticket(
        agency_id="pa-dhs",
        case_id="c-200",
        object_id="lease.pdf",
        is_fti=False,
        expected_mime_type="application/pdf",
        expected_sha256=sha,
        now_utc=now,
    )
    assert pem_adapter.verify_v4_url_signature(
        url=pem_tkt.upload_url,
        method="PUT",
        signed_headers=pem_tkt.required_headers,
        public_key=sa_pub,
    )

    # 2. Keyless Cloud Run IAM signBlob + live HTTP PUT/HEAD/GET/DELETE transport
    remote_bucket_store: dict[str, tuple[bytes, dict[str, str]]] = {}

    def _mock_gcp_handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "metadata.google.internal":
            assert request.headers.get("Metadata-Flavor") == "Google"
            return httpx.Response(200, json={"access_token": "ya29.mock-cloud-run-token"})
        if request.url.host == "iamcredentials.googleapis.com":
            assert request.headers.get("Authorization") == "Bearer ya29.mock-cloud-run-token"
            req_body = json.loads(request.content.decode("utf-8"))
            raw_to_sign = base64.b64decode(req_body["payload"])
            sig = sa_key.sign(raw_to_sign, padding.PKCS1v15(), hashes.SHA256())
            return httpx.Response(
                200,
                json={"signedBlob": base64.b64encode(sig).decode("ascii")},
            )
        if request.url.host == "storage.googleapis.com":
            path_key = request.url.path
            if request.method == "PUT":
                remote_bucket_store[path_key] = (
                    request.content,
                    {k.lower(): v for k, v in request.headers.items()},
                )
                return httpx.Response(200, headers={"etag": '"gcs-live-etag"'})
            if request.method == "HEAD":
                if path_key not in remote_bucket_store:
                    return httpx.Response(404)
                body_b, hdrs = remote_bucket_store[path_key]
                return httpx.Response(
                    200,
                    headers={
                        "content-length": str(len(body_b)),
                        "content-type": hdrs.get("content-type", "application/pdf"),
                        "etag": '"gcs-live-etag"',
                        **{k: v for k, v in hdrs.items() if k.startswith("x-goog-")},
                    },
                )
            if request.method == "GET":
                if path_key not in remote_bucket_store:
                    return httpx.Response(404)
                return httpx.Response(200, content=remote_bucket_store[path_key][0])
            if request.method == "DELETE":
                remote_bucket_store.pop(path_key, None)
                return httpx.Response(204)
        return httpx.Response(500)

    mock_client = httpx.Client(transport=httpx.MockTransport(_mock_gcp_handler))
    iam_adapter = GcsKmsPresignedStorageAdapter(
        operational_bucket="test-operational",
        fti_bucket="test-fti",
        operational_kms_key_name="projects/test/locations/us/keyRings/test/cryptoKeys/operational",
        fti_kms_key_name="projects/test/locations/us/keyRings/test/cryptoKeys/fti",
        service_account_email="storage@test.invalid",
        use_iam_signblob=True,
        live_http=True,
        http_client=mock_client,
    )
    iam_ticket = iam_adapter.create_upload_ticket(
        agency_id="pa-dhs",
        case_id="c-201",
        object_id="w2.pdf",
        is_fti=True,
        expected_mime_type="application/pdf",
        expected_sha256=sha,
        irc_authority_code="7216_vita",
        now_utc=now,
    )
    assert iam_adapter.verify_v4_url_signature(
        url=iam_ticket.upload_url,
        method="PUT",
        signed_headers=iam_ticket.required_headers,
        public_key=sa_pub,
    )

    stored_meta = iam_adapter.put_via_ticket(
        iam_ticket,
        payload,
        "application/pdf",
        provided_headers=iam_ticket.required_headers,
        now_utc=now,
    )
    assert stored_meta.etag == '"gcs-live-etag"'
    head_meta = iam_adapter.head_object(is_fti=True, object_key=iam_ticket.object_key)
    assert head_meta is not None
    assert head_meta.byte_length == len(payload)

    dl = iam_adapter.create_download_ticket(
        is_fti=True,
        object_key=iam_ticket.object_key,
        now_utc=now,
    )
    assert iam_adapter.get_via_ticket(dl, now_utc=now) == payload

    try:
        iam_adapter.delete_object(is_fti=True, object_key=iam_ticket.object_key, now_utc=now)
        raise AssertionError("Expected WORM Bucket Lock PermissionError")
    except PermissionError:
        pass

    iam_adapter.delete_object(
        is_fti=True,
        object_key=iam_ticket.object_key,
        now_utc=now + timedelta(days=1100),
    )
    assert iam_adapter.head_object(is_fti=True, object_key=iam_ticket.object_key) is None

    # 3. Cloud Run K_SERVICE environment auto-selection and fail-closed local disk block
    with patch.dict(
        os.environ,
        {
            "K_SERVICE": "tax-benefits-policy-system",
            "GCS_USE_IAM_SIGNBLOB": "1",
            "GCS_BUCKET_OPERATIONAL_PROOFS": "test-operational",
            "GCS_KMS_KEY_OPERATIONAL": "projects/test/locations/us/keyRings/test/cryptoKeys/operational",
            "GCS_SERVICE_ACCOUNT_EMAIL": "storage@test.invalid",
        },
        clear=True,
    ):
        auto_storage = build_object_storage_from_env()
        assert isinstance(auto_storage, GcsKmsPresignedStorageAdapter)
        assert auto_storage.use_iam_signblob is True
        assert auto_storage.live_http is True

    with patch.dict(
        os.environ,
        {"K_SERVICE": "tax-benefits-policy-system", "POLICY_SYSTEM_STORAGE_BACKEND": "local"},
        clear=False,
    ):
        try:
            build_object_storage_from_env()
            raise AssertionError("Expected Cloud Run ephemeral local storage RuntimeError")
        except RuntimeError:
            pass
