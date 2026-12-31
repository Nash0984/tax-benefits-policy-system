from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from policy_system.connect_software.http_api import PolicyService, create_app_and_mcp
from policy_system.stored_records.seed_repository import SeedSqlMemoryRepository
from policy_system.work_a_case.quality_control.snap_qcs_upload_file import (
    QCExportRequest,
    QCExportValidationError,
    build_snap_qcs_export,
    snap_qcs_schema,
)


def active_review(*extra_fields: dict[str, object]) -> dict[str, object]:
    return {
        "review_number": "000123",
        "fields": [
            {"field_id": "380.A.CaseNumber", "value": "CASE000001"},
            {"field_id": "380.A.LAC", "value": "001"},
            {"field_id": "380.A.SampleMonth", "value": "202609"},
            {"field_id": "380.D.Disposition", "value": "1"},
            {"field_id": "380.D. Allotment", "value": "1000"},
            {"field_id": "380.D.Finding", "value": "1"},
            *extra_fields,
        ],
    }


def negative_review(disposition: str = "2") -> dict[str, object]:
    fields = [
        {"field_id": "245.2", "value": "CASE000001"},
        {"field_id": "245.3", "value": "001"},
        {"field_id": "245.4", "value": "202609"},
        {"field_id": "245.7", "value": "09/30/2026"},
        {"field_id": "245.8", "value": "1"},
        {"field_id": "245.9", "value": "1"},
        {"field_id": "245.10a", "value": disposition},
    ]
    if disposition == "2":
        fields.append({"field_id": "245.10b", "value": "01"})
    return {"review_number": "000123", "fields": fields}


def make_request(case_type: str, review: dict[str, object]) -> QCExportRequest:
    return QCExportRequest.model_validate(
        {
            "case_type": case_type,
            "fiscal_year": "2026",
            "state_fips": "42",
            "state_name": "Pennsylvania",
            "reviews": [review],
        }
    )


def test_current_usda_schema_keeps_owner_resolved_length_conflict() -> None:
    schema = snap_qcs_schema("Active")
    fields = {field["id"]: field for field in schema["fields"]}

    assert schema["database_version"] == "10.18"
    assert fields["380.365F.ExpType"]["source_max_lengths"] == [2, 100]
    assert fields["380.365F.ExpType"]["max_length"] == 100
    assert fields["380.365F.ExpType"]["validation_basis"] == "owner_selected_100_character_limit"


def test_active_export_uses_schema_fields_and_owner_selected_100_limit() -> None:
    export = build_snap_qcs_export(
        make_request(
            "Active",
            active_review({
                "field_id": "380.365F.ExpType",
                "value": "x" * 100,
                "row_index": 0,
            }),
        )
    )

    assert export.startswith("$Active\r\n000123\r\n")
    assert "{380.365F.ExpType:0}" + ("x" * 100) in export
    assert export.rstrip().splitlines()[-1] == "$TRAIL$2026$42$Pennsylvania$1$10"


def test_negative_export_escapes_text_and_counts_physical_rows() -> None:
    review = negative_review()
    review["fields"].append({
        "field_id": "245.C",
        "value": "A\\B{C}\nUnit 2",
    })
    export = build_snap_qcs_export(make_request("Negative", review))

    assert export.startswith("$Negative\r\n000123\r\n")
    assert "{245.C}A\\\\B\\{C\\}\\\r\nUnit 2" in export
    assert export.rstrip().splitlines()[-1] == "$TRAIL$2026$42$Pennsylvania$1$13"


def test_narrative_instances_can_repeat_and_join_in_order() -> None:
    export = build_snap_qcs_export(
        make_request(
            "Active",
            active_review(
                {"field_id": "380.D.Narrative", "value": "First part."},
                {"field_id": "380.D.Narrative", "value": "Second part."},
            ),
        )
    )

    assert export.count("{380.D.Narrative}") == 2
    assert export.index("First part.") < export.index("Second part.")


def test_fns245_checks_official_disposition_codes_and_prior_approval() -> None:
    nstr_review = negative_review()
    nstr_review["fields"][-1] = {"field_id": "245.10b", "value": "11"}
    with pytest.raises(QCExportValidationError) as missing_approval:
        build_snap_qcs_export(make_request("Negative", nstr_review))
    assert any("prior FNS approval" in issue for issue in missing_approval.value.issues)

    nstr_review["prior_fns_approval_confirmed"] = True
    build_snap_qcs_export(make_request("Negative", nstr_review))

    incomplete_review = negative_review("3")
    incomplete_review["prior_fns_approval_confirmed"] = True
    build_snap_qcs_export(make_request("Negative", incomplete_review))

    invalid_code = negative_review()
    invalid_code["fields"][6] = {"field_id": "245.10a", "value": "5"}
    with pytest.raises(QCExportValidationError) as invalid:
        build_snap_qcs_export(make_request("Negative", invalid_code))
    assert any("unsupported USDA code" in issue for issue in invalid.value.issues)


def test_fns245_completed_review_enforces_notice_and_finding_consistency() -> None:
    fields = [
        {"field_id": "245.2", "value": "CASE000001"},
        {"field_id": "245.3", "value": "001"},
        {"field_id": "245.4", "value": "202609"},
        {"field_id": "245.6", "value": "09/30/2026"},
        {"field_id": "245.7", "value": "09/30/2026"},
        {"field_id": "245.8", "value": "1"},
        {"field_id": "245.9", "value": "1"},
        {"field_id": "245.10a", "value": "1"},
        {"field_id": "245.11", "value": "1"},
        {"field_id": "245.12a", "value": "11"},
        {"field_id": "245.12b", "value": "1"},
        {"field_id": "245.13", "value": "1"},
        {"field_id": "245.14a", "value": "1"},
        {"field_id": "245.14b", "value": "1"},
        {"field_id": "245.14c", "value": "11"},
        {"field_id": "245.14d", "value": "11"},
        {"field_id": "245.15a", "value": "3"},
        {"field_id": "245.15b", "value": "3"},
        {"field_id": "245.15c", "value": "3"},
        {"field_id": "245.15d", "value": "3"},
        {"field_id": "245.16a", "value": "1"},
        {"field_id": "245.16c", "value": "1"},
        {"field_id": "245.19.1", "value": "01"},
        {"field_id": "245.20.1", "value": "01"},
        {"field_id": "245.V", "value": "The action and notice were reviewed."},
    ]
    review = {"review_number": "000123", "fields": fields}

    build_snap_qcs_export(make_request("Negative", review))

    fields[10] = {"field_id": "245.12b", "value": "2"}
    with pytest.raises(QCExportValidationError) as inconsistent:
        build_snap_qcs_export(make_request("Negative", review))
    assert any("inaccurate recorded reason requires finding 2"
               in issue for issue in inconsistent.value.issues)


def test_export_rejects_missing_required_fields_and_overlength_conflicting_field() -> None:
    with pytest.raises(QCExportValidationError) as missing:
        build_snap_qcs_export(make_request("Active", {
            "review_number": "000123",
            "fields": [{"field_id": "380.A.CaseNumber", "value": "CASE000001"}],
        }))
    assert any("missing required field" in issue for issue in missing.value.issues)

    with pytest.raises(QCExportValidationError) as overlength:
        build_snap_qcs_export(
            make_request(
                "Active",
                active_review({
                    "field_id": "380.365F.ExpType",
                    "value": "x" * 101,
                    "row_index": 0,
                }),
            )
        )
    assert any("100-character limit" in issue for issue in overlength.value.issues)


def test_export_rejects_fields_from_wrong_form_and_invalid_list_rows() -> None:
    with pytest.raises(QCExportValidationError) as wrong_form:
        build_snap_qcs_export(
            make_request(
                "Negative",
                {
                    "review_number": "000123",
                    "fields": [
                        *negative_review()["fields"],
                        {"field_id": "380.A.LAC", "value": "001"},
                    ],
                },
            )
        )
    assert any("not supported for Negative" in issue for issue in wrong_form.value.issues)

    with pytest.raises(ValueError):
        QCExportRequest.model_validate(
            {
                "case_type": "Active",
                "fiscal_year": "2026",
                "state_fips": "42",
                "state_name": "Pennsylvania",
                "reviews": [
                    active_review({
                        "field_id": "380.365F.ExpType",
                        "value": "Food",
                        "row_index": 100,
                    })
                ],
            }
        )


def test_staff_routes_serve_the_schema_and_a_validated_download() -> None:
    from policy_system.work_a_case.staff_access import StaffPrincipal, require_staff_principal

    service = PolicyService(SeedSqlMemoryRepository())
    app, _ = create_app_and_mcp(lambda: service)
    reviewer = StaffPrincipal(subject="reviewer-a", role="reviewer", organization_id="org-a")
    app.dependency_overrides[require_staff_principal] = lambda: reviewer
    payload = make_request("Active", active_review()).model_dump(mode="json")
    with TestClient(app, base_url="https://testserver") as client:
        schema = client.get("/api/v1/staff/qc-exports/schema", params={"case_type": "Negative"})
        assert schema.status_code == 200
        assert {field["form"] for field in schema.json()["fields"]} == {"245"}
        download = client.post("/api/v1/staff/qc-exports/download", json=payload)
        assert download.status_code == 200, download.text
        assert download.text.startswith("$Active\r\n000123\r\n")
        assert download.headers["content-disposition"] == (
            'attachment; filename="snap-qcs-active-2026-42.txt"'
        )
        assert download.headers["Cache-Control"] == "no-store, private"
        not_json = client.post(
            "/api/v1/staff/qc-exports/download", content=b"{}",
            headers={"Content-Type": "text/plain"},
        )
        assert not_json.status_code == 415
        missing = make_request("Active", active_review()).model_dump(mode="json")
        missing["reviews"][0]["fields"] = missing["reviews"][0]["fields"][:2]
        rejected = client.post("/api/v1/staff/qc-exports/download", json=missing)
        assert rejected.status_code == 422
        assert any("missing required field" in issue for issue in rejected.json()["detail"]["issues"])
        too_big = client.post(
            "/api/v1/staff/qc-exports/download", content=b" " * (1_048_576 + 1),
            headers={"Content-Type": "application/json"},
        )
        assert too_big.status_code == 413


def test_partner_role_cannot_build_qc_files() -> None:
    from policy_system.work_a_case.staff_access import StaffPrincipal, require_staff_principal

    service = PolicyService(SeedSqlMemoryRepository())
    app, _ = create_app_and_mcp(lambda: service)
    partner = StaffPrincipal(subject="partner-a", role="partner", organization_id="org-a")
    app.dependency_overrides[require_staff_principal] = lambda: partner
    with TestClient(app, base_url="https://testserver") as client:
        response = client.get("/api/v1/staff/qc-exports/schema", params={"case_type": "Active"})
    assert response.status_code == 403
