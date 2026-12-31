from __future__ import annotations

import hashlib
import hmac
import json
import os
import uuid
from datetime import UTC, datetime
from typing import Any, cast

from fastapi.encoders import jsonable_encoder

from policy_system.check_documents.document_extraction import (
    MultimodalExtractorProtocol,
    NativeZeroOcrMultimodalAdapter,
    _build_cure_notice,
    inspect_upload_bytes_zero_ocr,
    mask_tin_to_last4,
    render_document_overlay_svg,
    synthesize_default_grounded_fields,
)
from policy_system.check_documents.document_models import (
    DOCTYPE_CROSS_PROGRAM_MAP,
    DOCTYPE_DEFAULT_PROOF_TYPE,
    EXTERNAL_AI_CONSENT_DISCLOSURE,
    FTI_FORM_TYPES,
    DocumentSubmissionEvaluationResponse,
    DocumentSubmissionRecord,
    FTITaxExtractionRecord,
    OverrideRationaleCode,
    PreClassifiedDocument,
    ReviewAction,
    SufficiencyTelemetryReport,
)
from policy_system.decide_eligibility.verification.prover_models import (
    DocumentSufficiencyProof,
    ProofRequirementCategory,
)
from policy_system.decide_eligibility.verification.prover_sufficiency import (
    prove_document_sufficiency,
)
from policy_system.settings import PolicySystemSettings
from policy_system.stored_records.repository import PolicyRepositoryProtocol, WorkflowRole
from policy_system.work_a_case.quality_control.pre_issuance import convert_pay_to_monthly_cents


class DocumentSufficiencyLedger:
    def __init__(
        self,
        repo: PolicyRepositoryProtocol,
        extractor: MultimodalExtractorProtocol | None = None,
        settings: PolicySystemSettings | None = None,
    ) -> None:
        self._repo = repo
        self._extractor = extractor or NativeZeroOcrMultimodalAdapter(settings=settings)
        raw_secret = os.environ.get("POLICY_OVERRIDE_HMAC_SECRET", "").strip()
        self._override_secret = raw_secret.encode("utf-8") or None

    @property
    def submissions(self) -> list[DocumentSubmissionRecord]:
        return [
            DocumentSubmissionRecord.model_validate(row)
            for row in self._repo.list_document_submissions()
        ]

    @property
    def fti_extractions(self) -> list[FTITaxExtractionRecord]:
        return [
            FTITaxExtractionRecord.model_validate(row)
            for row in self._repo.list_fti_extractions()
        ]

    def _save_submission(self, sub: DocumentSubmissionRecord) -> None:
        self._repo.upsert_document_submission(
            submission_id=sub.submission_id,
            agency_id=sub.agency_id,
            owner_sub=sub.owner_sub,
            jurisdiction_code=sub.jurisdiction_code,
            record_payload=cast(dict[str, Any], jsonable_encoder(sub)),
        )

    def _save_fti_extraction(self, fti: FTITaxExtractionRecord) -> None:
        self._repo.upsert_fti_extraction(
            fti_extraction_id=fti.fti_extraction_id,
            agency_id=fti.agency_id,
            owner_sub=fti.owner_sub,
            jurisdiction_code=fti.jurisdiction_code,
            record_payload=cast(dict[str, Any], jsonable_encoder(fti)),
        )

    def evaluate_and_record(
        self,
        doc: PreClassifiedDocument,
        raw_bytes: bytes | None = None,
        mime_type: str = "application/json",
        *,
        agency_id: str | None = None,
        owner_sub: str | None = None,
        storage_bucket: str | None = None,
        storage_object_key: str | None = None,
        worm_retain_until: datetime | None = None,
        target_fields: list[str] | None = None,
        vita_preparer_sub: str | None = None,
    ) -> DocumentSubmissionEvaluationResponse:
        external_model_requested = (
            raw_bytes is not None
            and mime_type != "application/json"
            and doc.extraction_mode == "multimodal_zero_ocr"
        )
        if external_model_requested and not doc.external_ai_consent:
            raise ValueError(
                "External-model extraction requires explicit external_ai_consent=true."
            )
        payload_bytes = (
            raw_bytes
            if raw_bytes is not None
            else json.dumps(jsonable_encoder(doc), sort_keys=True).encode("utf-8")
        )
        q_rep = inspect_upload_bytes_zero_ocr(payload_bytes, mime_type)

        eff_doc = doc
        external_ai_authorization_checked_at: datetime | None = None
        external_ai_consent_event_id: str | None = None
        if (
            external_model_requested
            and q_rep.passed
        ):
            assert raw_bytes is not None
            external_ai_authorization_checked_at = datetime.now(UTC)
            external_ai_consent_event_id = self._repo.record_audit_event(
                workflow_role=doc.confirmed_by_role,
                jurisdiction=doc.jurisdiction,
                as_of_date=doc.as_of_date,
                as_of_recorded=external_ai_authorization_checked_at,
                input_payload={
                    "event_type": "EXTERNAL_DOCUMENT_EXTRACTION_CONSENT",
                    "document_sha256": q_rep.sha256_digest,
                    "mime_type": mime_type,
                    "consent_notice_sha256": hashlib.sha256(
                        EXTERNAL_AI_CONSENT_DISCLOSURE.encode("utf-8")
                    ).hexdigest(),
                },
                decision_output={"status": "CONSENT_VERIFIED_BEFORE_EXTERNAL_CALL"},
                citations_used=[],
            ) or None
            cand = self._extractor.extract_candidate(
                raw_bytes=raw_bytes,
                mime_type=mime_type,
                hint_document_type=doc.document_type,
                target_fields=target_fields,
            )
            merged = dict(jsonable_encoder(doc))
            for k in (
                "document_type",
                "confidence_bps",
                "has_applicant_name",
                "document_effective_date",
                "expiration_date",
                "gross_pay_cents",
                "pay_frequency",
                "w2_box1_wages_cents",
                "w2_box18_local_wages_cents",
                "w2_box19_local_tax_cents",
                "w2_box20_locality",
            ):
                if k in cand and cand[k] is not None:
                    merged[k] = cand[k]
            if "grounded_fields" in cand and isinstance(cand["grounded_fields"], list):
                parsed_gf: list[dict[str, Any]] = []
                for gf_item in cand["grounded_fields"]:
                    if isinstance(gf_item, dict) and "box_2d" in gf_item:
                        b2d = gf_item["box_2d"]
                        box_obj = (
                            {
                                "page_number": 1,
                                "ymin": int(b2d[0]),
                                "xmin": int(b2d[1]),
                                "ymax": int(b2d[2]),
                                "xmax": int(b2d[3]),
                            }
                            if isinstance(b2d, list) and len(b2d) == 4
                            else b2d
                        )
                        parsed_gf.append(
                            {
                                "field_name": str(gf_item.get("field_name", "field")),
                                "raw_display_text": str(gf_item.get("raw_display_text", "")),
                                "normalized_int_or_iso": gf_item.get("normalized_int_or_iso", ""),
                                "confidence_bps": int(gf_item.get("confidence_bps", 9200)),
                                "box_2d": box_obj,
                            }
                        )
                merged["grounded_fields"] = parsed_gf
            merged["human_confirmed"] = False
            eff_doc = PreClassifiedDocument(**merged)

        # Per-field calibrated abstention: min confidence across document and required grounded fields
        eff_conf_bps = min(
            [eff_doc.confidence_bps]
            + [gf.confidence_bps for gf in eff_doc.grounded_fields]
        )

        proof_cat: ProofRequirementCategory = (
            eff_doc.proof_type
            or DOCTYPE_DEFAULT_PROOF_TYPE.get(eff_doc.document_type, "income_verification")
        )
        counts_for = list(
            eff_doc.target_programs
            or DOCTYPE_CROSS_PROGRAM_MAP.get(eff_doc.document_type, ["SNAP"])
        )
        last4, masked_disp = mask_tin_to_last4(eff_doc.tin_or_last4)
        is_fti = eff_doc.document_type in FTI_FORM_TYPES or eff_doc.document_type == "ssn_card"

        reported_monthly = eff_doc.reported_monthly_income_cents
        if reported_monthly is None and eff_doc.gross_pay_cents is not None:
            conv = convert_pay_to_monthly_cents(
                raw_pay_cents=eff_doc.gross_pay_cents,
                frequency=eff_doc.pay_frequency,
                repo=self._repo,
                jurisdiction=eff_doc.jurisdiction if eff_doc.jurisdiction != "pr" else "us",
                as_of_date=eff_doc.as_of_date,
                conversion_mode="federal_273_10_default",
            )
            reported_monthly = conv.monthly_converted_cents

        suff = prove_document_sufficiency(
            repo=self._repo,
            jurisdiction=eff_doc.jurisdiction,
            as_of_date=eff_doc.as_of_date,
            proof_type=proof_cat,
            document_type=eff_doc.document_type,
            target_programs=counts_for,
            confidence_bps=eff_conf_bps,
            human_confirmed=eff_doc.human_confirmed,
            quality_passed=q_rep.passed,
            quality_issues=q_rep.issues,
            document_effective_date=eff_doc.document_effective_date,
            expiration_date=eff_doc.expiration_date,
            application_stage=eff_doc.application_stage,
            has_applicant_name=eff_doc.has_applicant_name,
            verified_monthly_hours=eff_doc.verified_monthly_hours,
            has_abawd_exemption_code=eff_doc.has_abawd_exemption_code,
            reported_monthly_income_cents=reported_monthly,
            electronic_wage_match_cents=eff_doc.electronic_wage_match_cents,
            prior_verified_amount_cents=eff_doc.prior_verified_amount_cents,
            income_source_changed=eff_doc.income_source_changed,
            shelter_is_questionable=eff_doc.shelter_is_questionable,
            claiming_actual_utilities_above_sua=eff_doc.claiming_actual_utilities_above_sua,
            masked_tin_present=(len(last4) == 4),
        )

        grounded_list = synthesize_default_grounded_fields(eff_doc, suff)
        cure_notice = _build_cure_notice(
            jurisdiction=eff_doc.jurisdiction,
            as_of_date=eff_doc.as_of_date,
            document_type=eff_doc.document_type,
            sufficiency=suff,
        )
        now_utc = datetime.now(UTC)
        cites_used = sorted(set(suff.accepted_citations) | {suff.cure_citation})
        eff_agency = agency_id or eff_doc.agency_id
        eff_owner = owner_sub or eff_doc.owner_sub

        if is_fti:
            rec_id = f"fti-{uuid.uuid4().hex[:10]}"
            svg_markup = render_document_overlay_svg(
                grounded_list, record_id=rec_id, document_type=eff_doc.document_type
            )
            audit_in: dict[str, Any] = {
                "record_id": rec_id,
                "agency_id": eff_agency,
                "case_id": eff_doc.case_id,
                "person_id": eff_doc.person_id,
                "fti_form_type": eff_doc.document_type,
                "external_ai_consent": eff_doc.external_ai_consent,
                "external_ai_authorization_checked_at": external_ai_authorization_checked_at,
                "external_ai_consent_event_id": external_ai_consent_event_id,
                "masked_tin_last4": last4,
                "irc_7216_consent_signed": eff_doc.irc_7216_consent_signed,
                "w2_box1_wages_cents": eff_doc.w2_box1_wages_cents,
                "w2_box2_fed_withheld_cents": eff_doc.w2_box2_fed_withheld_cents,
                "w2_box16_state_wages_cents": eff_doc.w2_box16_state_wages_cents,
                "w2_box17_state_tax_cents": eff_doc.w2_box17_state_tax_cents,
                "w2_box18_local_wages_cents": eff_doc.w2_box18_local_wages_cents,
                "w2_box19_local_tax_cents": eff_doc.w2_box19_local_tax_cents,
                "f1095a_slcsp_annual_cents": eff_doc.f1095a_slcsp_annual_cents,
                "f1095a_aptc_annual_cents": eff_doc.f1095a_aptc_annual_cents,
            }
            audit_id = self._repo.record_audit_event(
                workflow_role=eff_doc.confirmed_by_role,
                jurisdiction=eff_doc.jurisdiction,
                as_of_date=eff_doc.as_of_date,
                as_of_recorded=now_utc,
                input_payload=audit_in,
                decision_output=cast(dict[str, Any], jsonable_encoder(suff)),
                citations_used=cites_used,
            )
            fti_rec = FTITaxExtractionRecord(
                fti_extraction_id=rec_id,
                agency_id=eff_agency,
                owner_sub=eff_owner,
                case_id=eff_doc.case_id,
                person_id=eff_doc.person_id,
                jurisdiction_code=eff_doc.jurisdiction,
                form_type=eff_doc.document_type,
                counts_for_programs=counts_for,
                tax_year=eff_doc.tax_year,
                masked_tin_last4=last4 or "0000",
                masked_tin_display=masked_disp,
                irc_authority_code=eff_doc.irc_authority_code,
                irc_7216_consent_signed=eff_doc.irc_7216_consent_signed,
                external_ai_consent=eff_doc.external_ai_consent,
                external_ai_authorization_checked_at=external_ai_authorization_checked_at,
                external_ai_consent_event_id=external_ai_consent_event_id,
                confidence_bps=eff_conf_bps,
                w2_box1_wages_cents=eff_doc.w2_box1_wages_cents,
                w2_box2_fed_withheld_cents=eff_doc.w2_box2_fed_withheld_cents,
                w2_box16_state_wages_cents=eff_doc.w2_box16_state_wages_cents,
                w2_box17_state_tax_cents=eff_doc.w2_box17_state_tax_cents,
                w2_box18_local_wages_cents=eff_doc.w2_box18_local_wages_cents,
                w2_box19_local_tax_cents=eff_doc.w2_box19_local_tax_cents,
                w2_box20_locality=eff_doc.w2_box20_locality,
                nonemployee_comp_cents=eff_doc.nonemployee_comp_cents,
                unemployment_or_ssa_cents=eff_doc.unemployment_or_ssa_cents,
                schedule_c_net_cents=eff_doc.schedule_c_net_cents,
                schedule_c_expenses_cents=eff_doc.schedule_c_expenses_cents,
                f1095a_slcsp_annual_cents=eff_doc.f1095a_slcsp_annual_cents,
                f1095a_aptc_annual_cents=eff_doc.f1095a_aptc_annual_cents,
                grounded_fields=grounded_list,
                overlay_svg=svg_markup,
                storage_bucket=storage_bucket,
                storage_object_key=storage_object_key,
                worm_retain_until=worm_retain_until,
                vita_preparer_sub=vita_preparer_sub,
                human_confirmed=eff_doc.human_confirmed,
                confirmed_by_role=eff_doc.confirmed_by_role if eff_doc.human_confirmed else None,
                review_decision="approve" if suff.overall_verdict == "SAT" else "pending",
                audit_event_id=audit_id,
                quality_report=q_rep,
                sufficiency=suff,
                created_at=now_utc,
            )
            self._save_fti_extraction(fti_rec)
            return DocumentSubmissionEvaluationResponse(
                is_fti_record=True,
                record_id=rec_id,
                counts_for_programs=counts_for,
                quality_report=q_rep,
                sufficiency=suff,
                cure_notice=cure_notice,
                fti_extraction=fti_rec,
            )

        sub_id = f"doc-{uuid.uuid4().hex[:10]}"
        svg_markup = render_document_overlay_svg(
            grounded_list, record_id=sub_id, document_type=eff_doc.document_type
        )
        op_fields: dict[str, Any] = {
            "gross_pay_cents": eff_doc.gross_pay_cents,
            "pay_frequency": eff_doc.pay_frequency,
            "reported_monthly_income_cents": reported_monthly,
            "verified_monthly_hours": eff_doc.verified_monthly_hours,
            "expense_amount_cents": eff_doc.expense_amount_cents,
            "internet_fee_cents": eff_doc.internet_fee_cents,
        }
        audit_id = self._repo.record_audit_event(
            workflow_role=eff_doc.confirmed_by_role,
            jurisdiction=eff_doc.jurisdiction,
            as_of_date=eff_doc.as_of_date,
            as_of_recorded=now_utc,
            input_payload={
                "submission_id": sub_id,
                "agency_id": eff_agency,
                "case_id": eff_doc.case_id,
                "person_id": eff_doc.person_id,
                "document_type": eff_doc.document_type,
                "proof_type": proof_cat,
                "external_ai_consent": eff_doc.external_ai_consent,
                "external_ai_authorization_checked_at": external_ai_authorization_checked_at,
                "external_ai_consent_event_id": external_ai_consent_event_id,
                "extracted_fields": op_fields,
            },
            decision_output=cast(dict[str, Any], jsonable_encoder(suff)),
            citations_used=cites_used,
        )
        sub_rec = DocumentSubmissionRecord(
            submission_id=sub_id,
            agency_id=eff_agency,
            owner_sub=eff_owner,
            case_id=eff_doc.case_id,
            person_id=eff_doc.person_id,
            jurisdiction_code=eff_doc.jurisdiction,
            document_type=eff_doc.document_type,
            proof_type=proof_cat,
            counts_for_programs=counts_for,
            sha256_digest=q_rep.sha256_digest,
            mime_type=mime_type,
            extraction_mode=eff_doc.extraction_mode,
            external_ai_consent=eff_doc.external_ai_consent,
            external_ai_authorization_checked_at=external_ai_authorization_checked_at,
            external_ai_consent_event_id=external_ai_consent_event_id,
            quality_report=q_rep,
            confidence_bps=eff_conf_bps,
            document_effective_date=eff_doc.document_effective_date,
            expiration_date=eff_doc.expiration_date,
            extracted_fields=op_fields,
            grounded_fields=grounded_list,
            overlay_svg=svg_markup,
            storage_bucket=storage_bucket,
            storage_object_key=storage_object_key,
            worm_retain_until=worm_retain_until,
            human_confirmed=eff_doc.human_confirmed,
            confirmed_by_role=eff_doc.confirmed_by_role if eff_doc.human_confirmed else None,
            review_decision="approve" if suff.overall_verdict == "SAT" else "pending",
            audit_event_id=audit_id,
            sufficiency=suff,
            created_at=now_utc,
        )
        self._save_submission(sub_rec)
        return DocumentSubmissionEvaluationResponse(
            is_fti_record=False,
            record_id=sub_id,
            counts_for_programs=counts_for,
            quality_report=q_rep,
            sufficiency=suff,
            cure_notice=cure_notice,
            submission=sub_rec,
        )

    def apply_worker_review(
        self,
        record_id: str,
        action: ReviewAction,
        reviewer_role: WorkflowRole = "caseworker",
        *,
        principal_sub: str | None = None,
        override_rationale_code: OverrideRationaleCode | None = None,
        is_vita_quality_review: bool = False,
    ) -> dict[str, Any]:
        now_utc = datetime.now(UTC)
        hmac_sig: str | None = None
        if override_rationale_code is not None:
            if self._override_secret is None:
                raise RuntimeError(
                    "POLICY_OVERRIDE_HMAC_SECRET is not configured; override attestations are disabled."
                )
            sub_tag = principal_sub or f"staff:{reviewer_role}"
            canonical = f"{record_id}|{sub_tag}|{reviewer_role}|{override_rationale_code}|{now_utc.date().isoformat()}"
            hmac_sig = hmac.new(
                self._override_secret, canonical.encode("utf-8"), hashlib.sha256
            ).hexdigest()

        for sub in self.submissions:
            if sub.submission_id == record_id:
                if sub.sufficiency.overall_verdict == "UNSAT" and action == "approve" and override_rationale_code is None:
                    raise ValueError(
                        "Overriding an UNSAT solver verdict requires an explicit override_rationale_code."
                    )
                sub.review_decision = action
                sub.confirmed_by_sub = principal_sub
                if override_rationale_code is not None:
                    sub.override_rationale_code = override_rationale_code
                    sub.override_hmac_sha256 = hmac_sig
                if action == "approve":
                    sub.human_confirmed = True
                    sub.confirmed_by_role = reviewer_role
                    sub.sufficiency.overall_verdict = "SAT"
                    sub.sufficiency.gate_code = None
                    for gf in sub.grounded_fields:
                        gf.disposition = "CORRECTED" if override_rationale_code else "CONFIRMED"
                        gf.verdict_status = "SAT"
                    sub.overlay_svg = render_document_overlay_svg(
                        sub.grounded_fields,
                        record_id=sub.submission_id,
                        document_type=sub.document_type,
                    )
                elif action == "reject":
                    sub.sufficiency.overall_verdict = "UNSAT"
                else:
                    sub.sufficiency.overall_verdict = "NEEDS_REVIEW"

                if override_rationale_code is not None:
                    self._repo.record_audit_event(
                        workflow_role=reviewer_role,
                        jurisdiction=sub.jurisdiction_code,
                        as_of_date=now_utc.date(),
                        as_of_recorded=now_utc,
                        input_payload={
                            "event_type": "CASEWORKER_VERDICT_OVERRIDE",
                            "record_id": record_id,
                            "principal_sub": principal_sub or reviewer_role,
                            "override_rationale_code": override_rationale_code,
                            "override_hmac_sha256": hmac_sig,
                        },
                        decision_output={"action": action, "overall_verdict": sub.sufficiency.overall_verdict},
                        citations_used=["7 CFR sec. 273.2(f)(4)", "POAM-IEE-03"],
                    )
                self._save_submission(sub)
                return cast(dict[str, Any], jsonable_encoder(sub))

        for fti in self.fti_extractions:
            if fti.fti_extraction_id == record_id:
                if is_vita_quality_review and principal_sub and fti.vita_preparer_sub:
                    if hmac.compare_digest(principal_sub, fti.vita_preparer_sub):
                        raise PermissionError(
                            "IRS Pub. 4012 SoD violation: VITA quality reviewer cannot equal preparer."
                        )
                    fti.vita_quality_reviewer_sub = principal_sub
                elif principal_sub and fti.vita_preparer_sub is None:
                    fti.vita_preparer_sub = principal_sub

                fti.review_decision = action
                if override_rationale_code is not None:
                    fti.override_rationale_code = override_rationale_code
                    fti.override_hmac_sha256 = hmac_sig
                if action == "approve":
                    fti.human_confirmed = True
                    fti.confirmed_by_role = reviewer_role
                    fti.sufficiency.overall_verdict = "SAT"
                    fti.sufficiency.gate_code = None
                    for gf in fti.grounded_fields:
                        gf.disposition = "CONFIRMED"
                        gf.verdict_status = "SAT"
                    fti.overlay_svg = render_document_overlay_svg(
                        fti.grounded_fields,
                        record_id=fti.fti_extraction_id,
                        document_type=fti.form_type,
                    )
                elif action == "reject":
                    fti.sufficiency.overall_verdict = "UNSAT"
                else:
                    fti.sufficiency.overall_verdict = "NEEDS_REVIEW"
                self._save_fti_extraction(fti)
                return cast(dict[str, Any], jsonable_encoder(fti))

        raise KeyError(f"Unknown document or FTI record ID '{record_id}'.")

    def compute_telemetry(
        self,
        *,
        agency_id: str | None = None,
    ) -> SufficiencyTelemetryReport:
        all_items: list[tuple[str, str, DocumentSufficiencyProof, bool]] = [
            (s.document_type, s.jurisdiction_code, s.sufficiency, False)
            for s in self.submissions
            if agency_id is None or s.agency_id == agency_id
        ] + [
            (f.form_type, f.jurisdiction_code, f.sufficiency, True)
            for f in self.fti_extractions
            if agency_id is None or f.agency_id == agency_id
        ]
        total = len(all_items)
        sat_cnt = sum(1 for _, _, p, _ in all_items if p.overall_verdict == "SAT")
        rev_cnt = sum(1 for _, _, p, _ in all_items if p.overall_verdict == "NEEDS_REVIEW")
        unsat_cnt = sum(1 for _, _, p, _ in all_items if p.overall_verdict == "UNSAT")
        fti_cnt = sum(1 for _, _, _, is_f in all_items if is_f)
        op_cnt = total - fti_cnt
        rate_bps = 0 if total == 0 else (sat_cnt * 10_000) // total

        by_doc: dict[str, dict[str, int]] = {}
        by_jur: dict[str, dict[str, int]] = {}
        rule_counts: dict[str, int] = {}

        for dtype, jur, proof, _ in all_items:
            d_bucket = by_doc.setdefault(dtype, {"total": 0, "SAT": 0, "NEEDS_REVIEW": 0, "UNSAT": 0})
            d_bucket["total"] += 1
            d_bucket[proof.overall_verdict] += 1

            j_bucket = by_jur.setdefault(jur, {"total": 0, "SAT": 0, "NEEDS_REVIEW": 0, "UNSAT": 0})
            j_bucket["total"] += 1
            j_bucket[proof.overall_verdict] += 1

            for rid in proof.unsat_core:
                rule_counts[rid] = rule_counts.get(rid, 0) + 1

        top_rules = sorted(rule_counts.items(), key=lambda kv: (-kv[1], kv[0]))[:10]
        return SufficiencyTelemetryReport(
            total_evaluated=total,
            first_pass_sat_count=sat_cnt,
            needs_review_count=rev_cnt,
            unsat_count=unsat_cnt,
            fti_segregated_count=fti_cnt,
            operational_submissions_count=op_cnt,
            first_pass_sufficiency_rate_bps=rate_bps,
            first_pass_sufficiency_rate_display=f"{rate_bps / 100:.1f}%",
            by_document_type=by_doc,
            by_jurisdiction=by_jur,
            top_unsat_rule_ids=top_rules,
        )


