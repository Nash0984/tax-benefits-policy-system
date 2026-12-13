from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    import psycopg


from policy_system.persistence.repository_models import (
    compute_sha256_hex,
    segregate_fti_payload,
)


class RepositoryIntakeMixin:
    _fti_conn: Any
    _allow_single_db_dev: bool

    @contextmanager
    def _checkout(self, *, use_fti: bool = False) -> Iterator[psycopg.Connection[Any]]:
        raise NotImplementedError

    def _apply_session_rls_gucs(
        self,
        cur: Any,
        *,
        agency_id: str,
        owner_sub: str,
        role_code: str = "eligibility_worker",
        aal_level: str = "AAL2",
        irc_authority: str = "",
    ) -> None:
        cur.execute("SELECT set_config('app.agency_id', %s, true);", (agency_id,))
        cur.execute("SELECT set_config('app.principal_sub', %s, true);", (owner_sub,))
        cur.execute("SELECT set_config('app.role_code', %s, true);", (role_code,))
        cur.execute("SELECT set_config('app.aal_level', %s, true);", (aal_level,))
        if irc_authority:
            cur.execute("SELECT set_config('app.irc_authority', %s, true);", (irc_authority,))

    def upsert_intake_session(
        self,
        *,
        session_id: str,
        agency_id: str,
        jurisdiction_code: str,
        as_of_date: date,
        turn_count: int,
        session_payload: dict[str, Any],
        owner_sub: str = "anonymous_applicant",
    ) -> None:
        op_payload, fti_payload, has_fti = segregate_fti_payload(session_payload)
        if has_fti and self._fti_conn is None and not self._allow_single_db_dev:
            raise RuntimeError(
                "FTI_DATABASE_URL is required to persist Federal Tax Information intake sessions "
                "(ARCH-04), or pass --single-db-dev explicitly for non-production single-DB runs."
            )
        sql = """
        INSERT INTO intake_sessions (
            session_id,
            agency_id,
            owner_sub,
            jurisdiction_code,
            as_of_date,
            turn_count,
            contains_fti,
            session_state_json,
            updated_at
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s::jsonb, now())
        ON CONFLICT (session_id) DO UPDATE SET
            turn_count = EXCLUDED.turn_count,
            contains_fti = EXCLUDED.contains_fti,
            session_state_json = EXCLUDED.session_state_json,
            updated_at = now()
        WHERE intake_sessions.agency_id = EXCLUDED.agency_id
        RETURNING session_id;
        """
        op_to_store = session_payload if (has_fti and self._fti_conn is None) else op_payload
        with self._checkout(use_fti=False) as op_conn:
            with op_conn.transaction():
                with op_conn.cursor() as cur:
                    self._apply_session_rls_gucs(cur, agency_id=agency_id, owner_sub=owner_sub)
                    cur.execute(
                        sql,
                        (
                            session_id,
                            agency_id,
                            owner_sub,
                            jurisdiction_code,
                            as_of_date,
                            turn_count,
                            has_fti,
                            json.dumps(op_to_store, sort_keys=True, default=str),
                        ),
                    )
                    if cur.fetchone() is None:
                        raise PermissionError(
                            "Cross-agency intake_session mutation denied by agency_id RLS policy."
                        )
        if has_fti and self._fti_conn is not None and fti_payload is not None:
            with self._checkout(use_fti=True) as fti_conn:
                with fti_conn.transaction():
                    with fti_conn.cursor() as fcur:
                        self._apply_session_rls_gucs(fcur, agency_id=agency_id, owner_sub=owner_sub)
                        fcur.execute(
                            sql,
                            (
                                session_id,
                                agency_id,
                                owner_sub,
                                jurisdiction_code,
                                as_of_date,
                                turn_count,
                                True,
                                json.dumps(fti_payload, sort_keys=True, default=str),
                            ),
                        )
                        if fcur.fetchone() is None:
                            raise PermissionError(
                                "Cross-agency FTI intake_session mutation denied by agency_id RLS policy."
                            )

    def get_intake_session(
        self,
        session_id: str,
        *,
        agency_id: str | None = None,
        owner_sub: str | None = None,
    ) -> dict[str, Any] | None:
        from psycopg.rows import dict_row

        sql_with_agency = """
        SELECT agency_id, contains_fti, session_state_json
        FROM intake_sessions
        WHERE session_id = %s AND agency_id = %s;
        """
        sql_lookup_agency = """
        SELECT agency_id FROM intake_sessions WHERE session_id = %s;
        """
        eff_agency = agency_id
        with self._checkout(use_fti=False) as op_conn:
            with op_conn.transaction():
                with op_conn.cursor(row_factory=dict_row) as cur:
                    if eff_agency is None:
                        self._apply_session_rls_gucs(
                            cur,
                            agency_id="aps-policy-core",
                            owner_sub=owner_sub or "system_lookup",
                            role_code="platform_admin",
                            aal_level="AAL3",
                        )
                        cur.execute(sql_lookup_agency, (session_id,))
                        ag_row = cur.fetchone()
                        if ag_row is None:
                            return None
                        eff_agency = str(ag_row["agency_id"])
                    self._apply_session_rls_gucs(
                        cur,
                        agency_id=eff_agency,
                        owner_sub=owner_sub or "anonymous_applicant",
                    )
                    cur.execute(sql_with_agency, (session_id, eff_agency))
                    row = cur.fetchone()
                    if row is None:
                        return None
                    state_data = row["session_state_json"]
                    base_dict: dict[str, Any] = (
                        json.loads(state_data) if isinstance(state_data, str) else dict(state_data)
                    )
                    has_fti = bool(row["contains_fti"])

        if has_fti and self._fti_conn is not None and eff_agency is not None:
            with self._checkout(use_fti=True) as fti_conn:
                with fti_conn.transaction():
                    with fti_conn.cursor(row_factory=dict_row) as fcur:
                        self._apply_session_rls_gucs(
                            fcur,
                            agency_id=eff_agency,
                            owner_sub=owner_sub or "anonymous_applicant",
                        )
                        fcur.execute(sql_with_agency, (session_id, eff_agency))
                        frow = fcur.fetchone()
                        if frow is not None:
                            fdata = frow["session_state_json"]
                            fti_dict: dict[str, Any] = (
                                json.loads(fdata) if isinstance(fdata, str) else dict(fdata)
                            )
                            if "case" in fti_dict and isinstance(base_dict.get("case"), dict):
                                base_dict["case"] = {**base_dict["case"], **fti_dict["case"]}
                            if "members" in fti_dict and isinstance(base_dict.get("members"), list):
                                fti_by_pid = {
                                    m.get("person_id"): m
                                    for m in fti_dict["members"]
                                    if isinstance(m, dict)
                                }
                                merged_members: list[dict[str, Any]] = []
                                for m in base_dict["members"]:
                                    if isinstance(m, dict) and m.get("person_id") in fti_by_pid:
                                        merged_members.append({**m, **fti_by_pid[m.get("person_id")]})
                                    else:
                                        merged_members.append(m)
                                base_dict["members"] = merged_members
        return base_dict

    def upsert_document_submission(
        self,
        *,
        submission_id: str,
        agency_id: str,
        owner_sub: str,
        jurisdiction_code: str,
        record_payload: dict[str, Any],
    ) -> None:
        q_rep = record_payload.get("quality_report") or {}
        sql = """
        INSERT INTO document_submissions (
            submission_id, agency_id, owner_sub, confirmed_by_sub, case_id, person_id,
            jurisdiction_code, document_type, proof_type, sha256_digest, mime_type,
            extraction_mode, quality_passed, quality_issues, confidence_bps,
            document_effective_date, expiration_date, extracted_fields, grounded_fields,
            storage_bucket, storage_object_key, worm_retain_until,
            override_rationale_code, override_hmac_sha256, human_confirmed,
            confirmed_by_role, review_decision, record_payload
        ) VALUES (
            %s, %s, %s, %s, %s, %s,
            %s, %s, %s, %s, %s,
            %s, %s, %s::text[], %s,
            %s, %s, %s::jsonb, %s::jsonb,
            %s, %s, %s,
            %s, %s, %s,
            %s, %s, %s::jsonb
        )
        ON CONFLICT (submission_id) DO UPDATE SET
            confirmed_by_sub = EXCLUDED.confirmed_by_sub,
            override_rationale_code = EXCLUDED.override_rationale_code,
            override_hmac_sha256 = EXCLUDED.override_hmac_sha256,
            human_confirmed = EXCLUDED.human_confirmed,
            confirmed_by_role = EXCLUDED.confirmed_by_role,
            review_decision = EXCLUDED.review_decision,
            grounded_fields = EXCLUDED.grounded_fields,
            record_payload = EXCLUDED.record_payload
        WHERE document_submissions.agency_id = EXCLUDED.agency_id
        RETURNING submission_id;
        """
        mime_val = str(record_payload.get("mime_type") or "application/json")
        if mime_val not in {"application/pdf", "image/png", "image/jpeg", "image/webp", "application/json"}:
            mime_val = "application/json"
        sha_val = str(record_payload.get("sha256_digest") or "")
        if len(sha_val) != 64:
            sha_val = compute_sha256_hex(submission_id)
        with self._checkout(use_fti=False) as conn, conn.transaction(), conn.cursor() as cur:
            self._apply_session_rls_gucs(
                cur,
                agency_id=agency_id,
                owner_sub=owner_sub,
                role_code="eligibility_worker",
                aal_level="AAL2",
            )
            cur.execute(
                sql,
                (
                    submission_id,
                    agency_id,
                    owner_sub,
                    record_payload.get("confirmed_by_sub"),
                    str(record_payload.get("case_id") or "case-1"),
                    str(record_payload.get("person_id") or "p1"),
                    jurisdiction_code,
                    str(record_payload.get("document_type") or "paystub"),
                    str(record_payload.get("proof_type") or "income_verification"),
                    sha_val,
                    mime_val,
                    str(record_payload.get("extraction_mode") or "pre_classified"),
                    bool(q_rep.get("passed", True)),
                    list(q_rep.get("issues") or []),
                    int(record_payload.get("confidence_bps") or 10000),
                    record_payload.get("document_effective_date"),
                    record_payload.get("expiration_date"),
                    json.dumps(record_payload.get("extracted_fields") or {}, sort_keys=True, default=str),
                    json.dumps(record_payload.get("grounded_fields") or [], sort_keys=True, default=str),
                    record_payload.get("storage_bucket"),
                    record_payload.get("storage_object_key"),
                    record_payload.get("worm_retain_until"),
                    record_payload.get("override_rationale_code"),
                    record_payload.get("override_hmac_sha256"),
                    bool(record_payload.get("human_confirmed", False)),
                    record_payload.get("confirmed_by_role"),
                    record_payload.get("review_decision") or "pending",
                    json.dumps(record_payload, sort_keys=True, default=str),
                ),
            )
            if cur.fetchone() is None:
                raise PermissionError("Cross-agency document_submissions mutation denied by agency_id RLS.")

    def list_document_submissions(
        self,
        *,
        agency_id: str | None = None,
    ) -> list[dict[str, Any]]:
        from psycopg.rows import dict_row

        sql = (
            "SELECT record_payload FROM document_submissions WHERE (%s::text IS NULL OR agency_id = %s) "
            "ORDER BY created_at ASC;"
        )
        with self._checkout(use_fti=False) as conn, conn.transaction(), conn.cursor(row_factory=dict_row) as cur:
            if agency_id is not None:
                self._apply_session_rls_gucs(
                    cur,
                    agency_id=agency_id,
                    owner_sub="staff_reader",
                    role_code="eligibility_worker",
                    aal_level="AAL2",
                )
            else:
                self._apply_session_rls_gucs(
                    cur,
                    agency_id="aps-policy-core",
                    owner_sub="platform_reader",
                    role_code="platform_admin",
                    aal_level="AAL3",
                )
            cur.execute(sql, (agency_id, agency_id))
            out: list[dict[str, Any]] = []
            for r in cur.fetchall():
                raw = r["record_payload"]
                out.append(json.loads(raw) if isinstance(raw, str) else dict(raw))
            return out

    def upsert_fti_extraction(
        self,
        *,
        fti_extraction_id: str,
        agency_id: str,
        owner_sub: str,
        jurisdiction_code: str,
        record_payload: dict[str, Any],
    ) -> None:
        if self._fti_conn is None and not self._allow_single_db_dev:
            raise RuntimeError(
                "FTI_DATABASE_URL is required to persist Federal Tax Information extractions "
                "(ARCH-04), or pass --single-db-dev explicitly for non-production single-DB runs."
            )
        irc_auth = str(record_payload.get("irc_authority_code") or "7216_vita")
        tin4 = str(record_payload.get("masked_tin_last4") or "0000")
        if len(tin4) != 4 or not tin4.isdigit():
            tin4 = "0000"
        sql = """
        INSERT INTO fti_tax_extractions (
            fti_extraction_id, agency_id, owner_sub, case_id, person_id,
            jurisdiction_code, form_type, tax_year, masked_tin_last4,
            irc_authority_code, irc_7216_consent_signed, confidence_bps,
            w2_box1_wages_cents, w2_box2_fed_withheld_cents,
            w2_box16_state_wages_cents, w2_box17_state_tax_cents,
            w2_box18_local_wages_cents, w2_box19_local_tax_cents, w2_box20_locality,
            nonemployee_comp_cents, unemployment_or_ssa_cents,
            schedule_c_net_cents, schedule_c_expenses_cents,
            f1095a_slcsp_annual_cents, f1095a_aptc_annual_cents,
            grounded_fields, storage_bucket, storage_object_key, worm_retain_until,
            vita_preparer_sub, vita_quality_reviewer_sub,
            override_rationale_code, override_hmac_sha256,
            human_confirmed, confirmed_by_role, audit_event_id, record_payload
        ) VALUES (
            %s, %s, %s, %s, %s,
            %s, %s, %s, %s,
            %s, %s, %s,
            %s, %s,
            %s, %s,
            %s, %s, %s,
            %s, %s,
            %s, %s,
            %s, %s,
            %s::jsonb, %s, %s, %s,
            %s, %s,
            %s, %s,
            %s, %s, %s, %s::jsonb
        )
        ON CONFLICT (fti_extraction_id) DO UPDATE SET
            vita_preparer_sub = EXCLUDED.vita_preparer_sub,
            vita_quality_reviewer_sub = EXCLUDED.vita_quality_reviewer_sub,
            override_rationale_code = EXCLUDED.override_rationale_code,
            override_hmac_sha256 = EXCLUDED.override_hmac_sha256,
            human_confirmed = EXCLUDED.human_confirmed,
            confirmed_by_role = EXCLUDED.confirmed_by_role,
            grounded_fields = EXCLUDED.grounded_fields,
            record_payload = EXCLUDED.record_payload
        WHERE fti_tax_extractions.agency_id = EXCLUDED.agency_id
        RETURNING fti_extraction_id;
        """
        use_fti = self._fti_conn is not None
        with self._checkout(use_fti=use_fti) as conn, conn.transaction(), conn.cursor() as cur:
            self._apply_session_rls_gucs(
                cur,
                agency_id=agency_id,
                owner_sub=owner_sub,
                role_code="vita_preparer",
                aal_level="AAL2",
                irc_authority=irc_auth,
            )
            cur.execute(
                sql,
                (
                    fti_extraction_id,
                    agency_id,
                    owner_sub,
                    str(record_payload.get("case_id") or "case-1"),
                    str(record_payload.get("person_id") or "p1"),
                    jurisdiction_code,
                    str(record_payload.get("form_type") or "W-2"),
                    int(record_payload.get("tax_year") or 2026),
                    tin4,
                    irc_auth,
                    bool(record_payload.get("irc_7216_consent_signed", False)),
                    int(record_payload.get("confidence_bps") or 10000),
                    int(record_payload.get("w2_box1_wages_cents") or 0),
                    int(record_payload.get("w2_box2_fed_withheld_cents") or 0),
                    int(record_payload.get("w2_box16_state_wages_cents") or 0),
                    int(record_payload.get("w2_box17_state_tax_cents") or 0),
                    int(record_payload.get("w2_box18_local_wages_cents") or 0),
                    int(record_payload.get("w2_box19_local_tax_cents") or 0),
                    str(record_payload.get("w2_box20_locality") or ""),
                    int(record_payload.get("nonemployee_comp_cents") or 0),
                    int(record_payload.get("unemployment_or_ssa_cents") or 0),
                    int(record_payload.get("schedule_c_net_cents") or 0),
                    int(record_payload.get("schedule_c_expenses_cents") or 0),
                    int(record_payload.get("f1095a_slcsp_annual_cents") or 0),
                    int(record_payload.get("f1095a_aptc_annual_cents") or 0),
                    json.dumps(record_payload.get("grounded_fields") or [], sort_keys=True, default=str),
                    record_payload.get("storage_bucket"),
                    record_payload.get("storage_object_key"),
                    record_payload.get("worm_retain_until"),
                    record_payload.get("vita_preparer_sub"),
                    record_payload.get("vita_quality_reviewer_sub"),
                    record_payload.get("override_rationale_code"),
                    record_payload.get("override_hmac_sha256"),
                    bool(record_payload.get("human_confirmed", False)),
                    record_payload.get("confirmed_by_role"),
                    record_payload.get("audit_event_id"),
                    json.dumps(record_payload, sort_keys=True, default=str),
                ),
            )
            if cur.fetchone() is None:
                raise PermissionError("Cross-agency fti_tax_extractions mutation denied by agency_id RLS.")

    def list_fti_extractions(
        self,
        *,
        agency_id: str | None = None,
    ) -> list[dict[str, Any]]:
        from psycopg.rows import dict_row

        if self._fti_conn is None and not self._allow_single_db_dev:
            return []
        sql = (
            "SELECT record_payload FROM fti_tax_extractions WHERE (%s::text IS NULL OR agency_id = %s) "
            "ORDER BY created_at ASC;"
        )
        use_fti = self._fti_conn is not None
        with self._checkout(use_fti=use_fti) as conn, conn.transaction(), conn.cursor(row_factory=dict_row) as cur:
            if agency_id is not None:
                self._apply_session_rls_gucs(
                    cur,
                    agency_id=agency_id,
                    owner_sub="fti_reader",
                    role_code="vita_quality_reviewer",
                    aal_level="AAL3",
                    irc_authority="6103_l_7,6103_l_21,7216_vita",
                )
            else:
                self._apply_session_rls_gucs(
                    cur,
                    agency_id="aps-policy-core",
                    owner_sub="platform_reader",
                    role_code="platform_admin",
                    aal_level="AAL3",
                    irc_authority="6103_l_7,6103_l_21,7216_vita",
                )
            cur.execute(sql, (agency_id, agency_id))
            out: list[dict[str, Any]] = []
            for r in cur.fetchall():
                raw = r["record_payload"]
                out.append(json.loads(raw) if isinstance(raw, str) else dict(raw))
            return out

    def upsert_qc_review(
        self,
        *,
        review_id: str,
        agency_id: str,
        jurisdiction_code: str,
        record_payload: dict[str, Any],
    ) -> None:
        sql = """
        INSERT INTO qc_case_reviews (
            review_id, agency_id, review_number, sample_month, federal_fiscal_year,
            jurisdiction_code, state_postal_code, state_fips_code, project_area_code,
            report_type, case_id, hoh_name, household_size, contact_email,
            original_caseworker_sub, qc_reviewer_sub,
            agency_gross_income_cents, corrected_gross_income_cents,
            agency_net_income_cents, corrected_net_income_cents,
            agency_allotment_cents, correct_allotment_cents,
            variance_cents, tolerance_cents, error_amount_cents,
            finding_type, is_payment_error, disposition_deadline_date,
            completed_date, section_b_members, income_entries, data_questions,
            section_e_case_narrative, section_f_worksheet_narrative, record_payload
        ) VALUES (
            %s, %s, %s, %s, %s,
            %s, %s, %s, %s,
            %s, %s, %s, %s, %s,
            %s, %s,
            %s, %s,
            %s, %s,
            %s, %s,
            %s, %s, %s,
            %s, %s, %s,
            %s, %s::jsonb, %s::jsonb, %s::jsonb,
            %s, %s, %s::jsonb
        )
        ON CONFLICT (review_id) DO UPDATE SET
            completed_date = EXCLUDED.completed_date,
            record_payload = EXCLUDED.record_payload
        WHERE qc_case_reviews.agency_id = EXCLUDED.agency_id
        RETURNING review_id;
        """
        with self._checkout(use_fti=False) as conn, conn.transaction(), conn.cursor() as cur:
            self._apply_session_rls_gucs(
                cur,
                agency_id=agency_id,
                owner_sub=str(record_payload.get("qc_reviewer_sub") or "qc_reviewer_1"),
                role_code="qc_reviewer",
                aal_level="AAL2",
            )
            cur.execute(
                sql,
                (
                    review_id,
                    agency_id,
                    str(record_payload.get("review_number") or "000001"),
                    str(record_payload.get("sample_month") or "10/2026"),
                    int(record_payload.get("federal_fiscal_year") or 2027),
                    jurisdiction_code,
                    str(record_payload.get("state_postal_code") or "PA"),
                    str(record_payload.get("state_fips_code") or "42"),
                    str(record_payload.get("project_area_code") or "001"),
                    str(record_payload.get("report_type") or "QC_ACTIVE"),
                    int(record_payload.get("case_id") or 1),
                    record_payload.get("hoh_name"),
                    int(record_payload.get("household_size") or 1),
                    record_payload.get("contact_email"),
                    str(record_payload.get("original_caseworker_sub") or "worker_1"),
                    str(record_payload.get("qc_reviewer_sub") or "qc_reviewer_1"),
                    int(record_payload.get("agency_gross_income_cents") or 0),
                    int(record_payload.get("corrected_gross_income_cents") or 0),
                    int(record_payload.get("agency_net_income_cents") or 0),
                    int(record_payload.get("corrected_net_income_cents") or 0),
                    int(record_payload.get("agency_allotment_cents") or 0),
                    int(record_payload.get("correct_allotment_cents") or 0),
                    int(record_payload.get("variance_cents") or 0),
                    int(record_payload.get("tolerance_cents") or 5900),
                    int(record_payload.get("error_amount_cents") or 0),
                    str(record_payload.get("finding_type") or "no_error"),
                    bool(record_payload.get("is_payment_error", False)),
                    record_payload.get("disposition_deadline_date") or "2027-01-31",
                    record_payload.get("completed_date"),
                    json.dumps(record_payload.get("section_b_members") or [], sort_keys=True, default=str),
                    json.dumps(record_payload.get("income_entries") or [], sort_keys=True, default=str),
                    json.dumps(record_payload.get("data_questions") or [], sort_keys=True, default=str),
                    record_payload.get("section_e_case_narrative"),
                    record_payload.get("section_f_worksheet_narrative"),
                    json.dumps(record_payload, sort_keys=True, default=str),
                ),
            )
            if cur.fetchone() is None:
                raise PermissionError("Cross-agency qc_case_reviews mutation denied by agency_id RLS.")

    def list_qc_reviews(
        self,
        *,
        agency_id: str | None = None,
    ) -> list[dict[str, Any]]:
        from psycopg.rows import dict_row

        sql = (
            "SELECT record_payload FROM qc_case_reviews WHERE (%s::text IS NULL OR agency_id = %s) "
            "ORDER BY created_at ASC;"
        )
        with self._checkout(use_fti=False) as conn, conn.transaction(), conn.cursor(row_factory=dict_row) as cur:
            if agency_id is not None:
                self._apply_session_rls_gucs(
                    cur,
                    agency_id=agency_id,
                    owner_sub="qc_reader",
                    role_code="qc_reviewer",
                    aal_level="AAL2",
                )
            else:
                self._apply_session_rls_gucs(
                    cur,
                    agency_id="aps-policy-core",
                    owner_sub="platform_reader",
                    role_code="platform_admin",
                    aal_level="AAL3",
                )
            cur.execute(sql, (agency_id, agency_id))
            out: list[dict[str, Any]] = []
            for r in cur.fetchall():
                raw = r["record_payload"]
                out.append(json.loads(raw) if isinstance(raw, str) else dict(raw))
            return out

    def upsert_agency_submission(
        self,
        *,
        submission_id: str,
        agency_id: str,
        owner_sub: str,
        case_id: str,
        jurisdiction_code: str,
        portal_id: str,
        adapter_protocol: str,
        idempotency_key: str,
        payload_sha256: str,
        signature_kid: str,
        hmac_signature_sha256: str | None,
        ed25519_sig_b64u: str,
        target_endpoint_url: str,
        status: str,
        http_status: int | None,
        agency_receipt_id: str | None,
        contains_fti: bool,
        attempt_count: int,
        last_error: str | None,
        record_payload: dict[str, Any],
    ) -> None:
        sql = """
        INSERT INTO agency_submissions (
            submission_id, agency_id, owner_sub, case_id, jurisdiction_code,
            portal_id, adapter_protocol, idempotency_key, payload_sha256,
            signature_kid, hmac_signature_sha256, ed25519_sig_b64u,
            target_endpoint_url, status, http_status, agency_receipt_id,
            contains_fti, attempt_count, last_error, record_payload, updated_at
        ) VALUES (
            %s, %s, %s, %s, %s,
            %s, %s, %s, %s,
            %s, %s, %s,
            %s, %s, %s, %s,
            %s, %s, %s, %s::jsonb, now()
        )
        ON CONFLICT (submission_id) DO UPDATE SET
            status = EXCLUDED.status,
            http_status = EXCLUDED.http_status,
            agency_receipt_id = EXCLUDED.agency_receipt_id,
            attempt_count = EXCLUDED.attempt_count,
            last_error = EXCLUDED.last_error,
            record_payload = EXCLUDED.record_payload,
            updated_at = now()
        WHERE agency_submissions.agency_id = EXCLUDED.agency_id
        RETURNING submission_id;
        """
        with self._checkout(use_fti=False) as conn, conn.transaction(), conn.cursor() as cur:
            self._apply_session_rls_gucs(
                cur,
                agency_id=agency_id,
                owner_sub=owner_sub,
                role_code="case_specialist",
                aal_level="AAL2",
            )
            cur.execute(
                sql,
                (
                    submission_id,
                    agency_id,
                    owner_sub,
                    case_id,
                    jurisdiction_code,
                    portal_id,
                    adapter_protocol,
                    idempotency_key,
                    payload_sha256,
                    signature_kid,
                    hmac_signature_sha256,
                    ed25519_sig_b64u,
                    target_endpoint_url,
                    status,
                    http_status,
                    agency_receipt_id,
                    contains_fti,
                    attempt_count,
                    last_error,
                    json.dumps(record_payload, sort_keys=True, default=str),
                ),
            )
            if cur.fetchone() is None:
                raise PermissionError("Cross-agency agency_submissions mutation denied by agency_id RLS.")

    def get_agency_submission(
        self,
        submission_id: str,
        *,
        agency_id: str | None = None,
    ) -> dict[str, Any] | None:
        from psycopg.rows import dict_row

        sql = (
            "SELECT record_payload FROM agency_submissions "
            "WHERE submission_id = %s AND (%s::text IS NULL OR agency_id = %s);"
        )
        with self._checkout(use_fti=False) as conn, conn.transaction(), conn.cursor(row_factory=dict_row) as cur:
            if agency_id is not None:
                self._apply_session_rls_gucs(
                    cur,
                    agency_id=agency_id,
                    owner_sub="submission_reader",
                    role_code="case_specialist",
                    aal_level="AAL2",
                )
            else:
                self._apply_session_rls_gucs(
                    cur,
                    agency_id="aps-policy-core",
                    owner_sub="platform_reader",
                    role_code="platform_admin",
                    aal_level="AAL3",
                )
            cur.execute(sql, (submission_id, agency_id, agency_id))
            row = cur.fetchone()
            if row is None:
                return None
            raw = row["record_payload"]
            return json.loads(raw) if isinstance(raw, str) else dict(raw)

    def get_agency_submission_by_idempotency(
        self,
        agency_id: str,
        idempotency_key: str,
    ) -> dict[str, Any] | None:
        from psycopg.rows import dict_row

        sql = (
            "SELECT record_payload FROM agency_submissions "
            "WHERE agency_id = %s AND idempotency_key = %s;"
        )
        with self._checkout(use_fti=False) as conn, conn.transaction(), conn.cursor(row_factory=dict_row) as cur:
            self._apply_session_rls_gucs(
                cur,
                agency_id=agency_id,
                owner_sub="submission_reader",
                role_code="case_specialist",
                aal_level="AAL2",
            )
            cur.execute(sql, (agency_id, idempotency_key))
            row = cur.fetchone()
            if row is None:
                return None
            raw = row["record_payload"]
            return json.loads(raw) if isinstance(raw, str) else dict(raw)

    def list_agency_submissions(
        self,
        *,
        agency_id: str | None = None,
        jurisdiction_code: str | None = None,
    ) -> list[dict[str, Any]]:
        from psycopg.rows import dict_row

        sql = (
            "SELECT record_payload FROM agency_submissions "
            "WHERE (%s::text IS NULL OR agency_id = %s) "
            "AND (%s::text IS NULL OR jurisdiction_code = %s) "
            "ORDER BY created_at ASC;"
        )
        with self._checkout(use_fti=False) as conn, conn.transaction(), conn.cursor(row_factory=dict_row) as cur:
            if agency_id is not None:
                self._apply_session_rls_gucs(
                    cur,
                    agency_id=agency_id,
                    owner_sub="submission_reader",
                    role_code="case_specialist",
                    aal_level="AAL2",
                )
            else:
                self._apply_session_rls_gucs(
                    cur,
                    agency_id="aps-policy-core",
                    owner_sub="platform_reader",
                    role_code="platform_admin",
                    aal_level="AAL3",
                )
            cur.execute(sql, (agency_id, agency_id, jurisdiction_code, jurisdiction_code))
            out: list[dict[str, Any]] = []
            for r in cur.fetchall():
                raw = r["record_payload"]
                out.append(json.loads(raw) if isinstance(raw, str) else dict(raw))
            return out

    def upsert_document_ingestion_job(self, job_payload: dict[str, Any]) -> None:
        sql = """
        INSERT INTO document_ingestion_jobs (
            job_id, agency_id, case_id, person_id, owner_sub, jurisdiction_code,
            document_type, is_fti, irc_authority_code, storage_bucket, storage_object_key,
            expected_mime_type, expected_sha256, max_bytes, kms_key_arn, kms_encryption_context,
            worm_retain_until, status, priority, attempt_count, max_attempts, next_attempt_at,
            locked_by_worker, visibility_expires_at, target_fields, result_record_id,
            last_error, created_at, updated_at
        ) VALUES (
            %s::uuid, %s, %s, %s, %s, %s,
            %s, %s, %s, %s, %s,
            %s, %s, %s, %s, %s::jsonb,
            %s::timestamptz, %s, %s, %s, %s, %s::timestamptz,
            %s, %s::timestamptz, %s::text[], %s,
            %s, %s::timestamptz, %s::timestamptz
        )
        ON CONFLICT (job_id) DO UPDATE SET
            status = EXCLUDED.status,
            priority = EXCLUDED.priority,
            attempt_count = EXCLUDED.attempt_count,
            max_attempts = EXCLUDED.max_attempts,
            next_attempt_at = EXCLUDED.next_attempt_at,
            locked_by_worker = EXCLUDED.locked_by_worker,
            visibility_expires_at = EXCLUDED.visibility_expires_at,
            target_fields = EXCLUDED.target_fields,
            result_record_id = EXCLUDED.result_record_id,
            last_error = EXCLUDED.last_error,
            updated_at = EXCLUDED.updated_at;
        """
        agency_id = str(job_payload["agency_id"])
        owner_sub = str(job_payload.get("owner_sub") or "ingestion_worker")
        with self._checkout(use_fti=False) as conn, conn.transaction(), conn.cursor() as cur:
            self._apply_session_rls_gucs(
                cur,
                agency_id=agency_id,
                owner_sub=owner_sub,
                role_code="platform_admin",
                aal_level="AAL3",
            )
            cur.execute(
                sql,
                (
                    str(job_payload["job_id"]),
                    agency_id,
                    str(job_payload["case_id"]),
                    str(job_payload["person_id"]),
                    owner_sub,
                    str(job_payload["jurisdiction_code"]),
                    str(job_payload["document_type"]),
                    bool(job_payload["is_fti"]),
                    job_payload.get("irc_authority_code"),
                    str(job_payload["storage_bucket"]),
                    str(job_payload["storage_object_key"]),
                    str(job_payload["expected_mime_type"]),
                    str(job_payload["expected_sha256"]),
                    int(job_payload["max_bytes"]),
                    str(job_payload["kms_key_arn"]),
                    json.dumps(job_payload.get("kms_encryption_context") or {}, sort_keys=True),
                    job_payload["worm_retain_until"],
                    str(job_payload["status"]),
                    int(job_payload.get("priority", 100)),
                    int(job_payload.get("attempt_count", 0)),
                    int(job_payload.get("max_attempts", 3)),
                    job_payload["next_attempt_at"],
                    job_payload.get("locked_by_worker"),
                    job_payload.get("visibility_expires_at"),
                    list(job_payload.get("target_fields") or []),
                    job_payload.get("result_record_id"),
                    job_payload.get("last_error"),
                    job_payload["created_at"],
                    job_payload["updated_at"],
                ),
            )

    @staticmethod
    def _row_to_ingestion_job_dict(row: dict[str, Any]) -> dict[str, Any]:
        ctx = row.get("kms_encryption_context")
        created_at = row["created_at"]
        return {
            "job_id": str(row["job_id"]),
            "agency_id": str(row["agency_id"]),
            "case_id": str(row["case_id"]),
            "person_id": str(row["person_id"]),
            "owner_sub": str(row["owner_sub"]),
            "jurisdiction_code": str(row["jurisdiction_code"]),
            "as_of_date": created_at.date(),
            "document_type": str(row["document_type"]),
            "is_fti": bool(row["is_fti"]),
            "irc_authority_code": row.get("irc_authority_code"),
            "irc_7216_consent_signed": False,
            "storage_bucket": str(row["storage_bucket"]),
            "storage_object_key": str(row["storage_object_key"]),
            "expected_mime_type": str(row["expected_mime_type"]),
            "expected_sha256": str(row["expected_sha256"]),
            "max_bytes": int(row["max_bytes"]),
            "kms_key_arn": str(row["kms_key_arn"]),
            "kms_encryption_context": json.loads(ctx) if isinstance(ctx, str) else dict(ctx or {}),
            "worm_retain_until": row["worm_retain_until"],
            "status": str(row["status"]),
            "priority": int(row["priority"]),
            "attempt_count": int(row["attempt_count"]),
            "max_attempts": int(row["max_attempts"]),
            "next_attempt_at": row["next_attempt_at"],
            "locked_by_worker": row.get("locked_by_worker"),
            "visibility_expires_at": row.get("visibility_expires_at"),
            "target_fields": list(row.get("target_fields") or []),
            "result_record_id": row.get("result_record_id"),
            "last_error": row.get("last_error"),
            "state_history": [str(row["status"])],
            "created_at": created_at,
            "updated_at": row["updated_at"],
        }

    def get_document_ingestion_job(self, job_id: str) -> dict[str, Any] | None:
        from psycopg.rows import dict_row

        sql = "SELECT * FROM document_ingestion_jobs WHERE job_id = %s::uuid;"
        with self._checkout(use_fti=False) as conn, conn.transaction(), conn.cursor(row_factory=dict_row) as cur:
            self._apply_session_rls_gucs(
                cur,
                agency_id="aps-policy-core",
                owner_sub="platform_reader",
                role_code="platform_admin",
                aal_level="AAL3",
            )
            cur.execute(sql, (job_id,))
            row = cur.fetchone()
            if row is None:
                return None
            return self._row_to_ingestion_job_dict(row)

    def list_document_ingestion_jobs(
        self,
        *,
        agency_id: str | None = None,
    ) -> list[dict[str, Any]]:
        from psycopg.rows import dict_row

        sql = (
            "SELECT * FROM document_ingestion_jobs "
            "WHERE (%s::text IS NULL OR agency_id = %s) "
            "ORDER BY priority ASC, created_at ASC;"
        )
        with self._checkout(use_fti=False) as conn, conn.transaction(), conn.cursor(row_factory=dict_row) as cur:
            self._apply_session_rls_gucs(
                cur,
                agency_id=agency_id or "aps-policy-core",
                owner_sub="platform_reader",
                role_code="platform_admin",
                aal_level="AAL3",
            )
            cur.execute(sql, (agency_id, agency_id))
            return [self._row_to_ingestion_job_dict(r) for r in cur.fetchall()]
