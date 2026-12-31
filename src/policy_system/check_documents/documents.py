from __future__ import annotations

from typing import Literal

from policy_system.check_documents.document_extraction import (
    MultimodalExtractorProtocol,
    NativeZeroOcrMultimodalAdapter,
    _build_cure_notice,
    build_vlm_grounded_response_schema,
    inspect_upload_bytes_zero_ocr,
    mask_tin_to_last4,
    render_document_overlay_svg,
    synthesize_default_grounded_fields,
)
from policy_system.check_documents.document_ledger import DocumentSufficiencyLedger
from policy_system.check_documents.document_models import (
    DOCTYPE_CROSS_PROGRAM_MAP,
    DOCTYPE_DEFAULT_PROOF_TYPE,
    FTI_FORM_TYPES,
    BoundingBox2D,
    DeficiencyCureNotice,
    DocumentRequirementCard,
    DocumentSubmissionEvaluationResponse,
    DocumentSubmissionRecord,
    FieldDisposition,
    FTITaxExtractionRecord,
    GroundedExtractedField,
    IRCAuthorityCode,
    MappedCaseEvaluationResponse,
    OverrideRationaleCode,
    PreClassifiedDocument,
    RequiredDocumentChecklist,
    ReviewAction,
    SufficiencyTelemetryReport,
    ZeroOcrQualityReport,
)
from policy_system.decide_eligibility.rules.evaluator import (
    DwellingAndCaseFacts,
    MultiProgramEvaluation,
    MultiProgramEvaluator,
    resolve_scaled_fpl_monthly_cents,
)
from policy_system.decide_eligibility.rules.household_units import PersonFact
from policy_system.decide_eligibility.verification.prover_denial import (
    clone_case_with_updates,
    clone_person_with_updates,
)
from policy_system.decide_eligibility.verification.prover_models import ProofRequirementCategory
from policy_system.decide_eligibility.verification.prover_sufficiency import (
    prove_document_sufficiency,
)
from policy_system.stored_records.repository import PolicyRepositoryProtocol
from policy_system.work_a_case.notices.generator import lint_notice_text
from policy_system.work_a_case.quality_control.pre_issuance import convert_pay_to_monthly_cents


def build_required_documents_checklist(
    repo: PolicyRepositoryProtocol,
    members: list[PersonFact],
    case: DwellingAndCaseFacts,
) -> RequiredDocumentChecklist:
    chain = repo.jurisdiction_chain(case.jurisdiction)
    if not chain:
        raise ValueError(f"Unknown jurisdiction '{case.jurisdiction}'.")

    cure_specs = [("doc_cure_window_initial_days", "default")]
    if case.application_stage == "renewal":
        cure_specs.append(("doc_cure_window_renewal_days", "default"))
    cure_res = repo.resolve_parameters(
        jurisdiction=case.jurisdiction,
        as_of=case.as_of_date,
        keys_and_dimensions=cure_specs,
    )
    if (
        case.application_stage == "renewal"
        and ("doc_cure_window_renewal_days", "default") in cure_res
    ):
        cure_rec = cure_res[("doc_cure_window_renewal_days", "default")]
    else:
        cure_rec = cure_res[("doc_cure_window_initial_days", "default")]

    rec_res = repo.resolve_parameters(
        jurisdiction=case.jurisdiction if case.jurisdiction != "pr" else "us",
        as_of=case.as_of_date,
        keys_and_dimensions=[("doc_pay_recency_max_days", "default")],
    )
    rec_days = rec_res[("doc_pay_recency_max_days", "default")].value_int
    rec_cite = rec_res[("doc_pay_recency_max_days", "default")].citation

    is_expedited = case.application_stage == "expedited"
    items: list[DocumentRequirementCard] = []

    items.append(
        DocumentRequirementCard(
            template_id="tpl_identity_flexible",
            proof_type="identity_verification",
            plain_language_title="Proof of Who You Are (Identity)",
            why_needed=(
                "Food help accepts any card or paper that shows your name, even an expired ID. "
                "Free tax prep needs a photo ID that is not expired."
            ),
            accepted_examples=[
                "Driver's license or state photo ID",
                "Work ID, school ID, or health card",
                "Voter card or birth record (if born in Puerto Rico, issued on or after July 1, 2010)",
            ],
            where_to_get="Your wallet, employer, school, or state motor vehicle office.",
            common_mistakes=[
                "Sending a blurry photo where your name cannot be read",
                "Using a pre-July 2010 Puerto Rico birth record",
            ],
            counts_for_programs=["SNAP", "Medicaid", "LIHEAP", "VITA"],
            status="REQUIRED",
            citation="7 CFR sec. 273.2(f)(1)(vii) & IRS Pub. 4012",
            source_url="https://www.ecfr.gov/current/title-7/subtitle-B/chapter-II/subchapter-C/part-273/subpart-A/section-273.2",
        )
    )

    total_wages = sum((m.monthly_wages_cents or 0) for m in members)
    med_jur = case.jurisdiction if case.jurisdiction != "pr" else "us"
    fpl_100, _, fpl_err = resolve_scaled_fpl_monthly_cents(
        repo, med_jur, case.as_of_date, max(1, len(members))
    )
    med_res = repo.resolve_parameters(
        jurisdiction=med_jur,
        as_of=case.as_of_date,
        keys_and_dimensions=[("medicaid_adult_magi_limit_bps", "default")],
    )
    lim_bps = (
        med_res[("medicaid_adult_magi_limit_bps", "default")].value_int
        if ("medicaid_adult_magi_limit_bps", "default") in med_res
        else 13_800
    )
    magi_cap = (
        (fpl_100 * lim_bps) // 10_000
        if (fpl_err is None and fpl_100 is not None and lim_bps > 0)
        else None
    )
    med_electronic_waived = (
        case.electronic_wage_match_monthly_cents is not None
        and magi_cap is not None
        and total_wages <= magi_cap
        and case.electronic_wage_match_monthly_cents <= magi_cap
    )
    inc_status: Literal[
        "REQUIRED", "WAIVED_ELECTRONIC", "WAIVED_NOT_QUESTIONABLE", "POSTPONED_EXPEDITED"
    ] = (
        "POSTPONED_EXPEDITED"
        if is_expedited
        else ("WAIVED_ELECTRONIC" if med_electronic_waived and total_wages == 0 else "REQUIRED")
    )
    items.append(
        DocumentRequirementCard(
            template_id="tpl_income_recency",
            proof_type="income_verification",
            plain_language_title=f"Proof of Pay From the Last {rec_days} Days",
            why_needed=(
                f"Send pay proof dated within the last {rec_days} days so we can count your pay right. "
                + (
                    "Health coverage already matched your pay online, so this is only for food or heat help."
                    if med_electronic_waived
                    else "One pay upload counts across food, health, and tax forgiveness checks."
                )
            ),
            accepted_examples=[
                f"Pay stubs from the last {rec_days} days showing gross pay before taxes",
                "Signed note from your boss with pay rate and hours",
                "Self-employment sales and cost log or Form 1099-NEC",
            ],
            where_to_get="Your payroll app, HR office, or boss.",
            common_mistakes=[
                f"Sending pay stubs older than {rec_days} days",
                "Cropping off the pay period dates or gross pay line",
            ],
            counts_for_programs=["SNAP", "Medicaid", "CHIP", "LIHEAP"],
            status=inc_status,
            citation=f"{rec_cite} & 42 CFR sec. 435.952(b)-(c)",
            source_url="https://www.ecfr.gov/current/title-7/subtitle-B/chapter-II/subchapter-C/part-273/subpart-A/section-273.2",
        )
    )

    pa_waived = ("pa" in chain) and not case.shelter_is_questionable
    shelter_cite = (
        "PA DHS SNAP Handbook sec. 578.32, 7 CFR sec. 273.2(f)(3)(ii) & P.L. 119-21 sec. 10104"
        if "pa" in chain
        else "7 CFR sec. 273.2(f)(3)(ii) & P.L. 119-21 sec. 10104"
    )
    shelter_url = (
        "https://services.dpw.state.pa.us/oimpolicymanuals/snap/578_Verification_Requirements/578_3_County_Assistance_Office_Responsibility.htm"
        if "pa" in chain
        else "https://www.ecfr.gov/current/title-7/subtitle-B/chapter-II/subchapter-C/part-273/subpart-A/section-273.2"
    )
    items.append(
        DocumentRequirementCard(
            template_id="tpl_shelter_and_heating",
            proof_type="shelter_expense",
            plain_language_title="Rent, Mortgage, or Heating Bill",
            why_needed=(
                "In Pennsylvania, you do not need to send rent or utility bills for food help unless we ask about a mismatch. "
                "Heating help (LIHEAP) still needs a recent fuel or utility bill."
                if pa_waived
                else "Helps lower your counted income for food help (internet fees do not count). Missing bills never block your whole food case."
            ),
            accepted_examples=[
                "Current lease, rent receipt, or mortgage bill",
                "Electric, gas, oil, or heating bill from the last 60 days",
            ],
            where_to_get="Your landlord, mortgage portal, or utility company account.",
            common_mistakes=[
                "Including home internet or cable bills as utility costs",
            ],
            counts_for_programs=["SNAP", "LIHEAP"],
            status="POSTPONED_EXPEDITED"
            if is_expedited
            else ("WAIVED_NOT_QUESTIONABLE" if pa_waived else "REQUIRED"),
            citation=shelter_cite,
            source_url=shelter_url,
        )
    )

    if "phl" in chain:
        items.append(
            DocumentRequirementCard(
                template_id="tpl_phl_w2_and_property",
                proof_type="tax_document",
                plain_language_title="Form W-2 (Boxes 18-20) or Philadelphia Property Proof",
                why_needed=(
                    "Form W-2 Box 18 and Box 19 show Philadelphia Wage Tax taken from your pay so you can claim the low-income refund down to the 1.5% reduced tax rate. "
                    "Homeowners can send a deed or OPA tax bill for Homestead or LOOP relief."
                ),
                accepted_examples=[
                    "Form W-2 showing Box 18 local wages and Box 19 Philadelphia tax withheld",
                    "Philadelphia deed, OPA Real Estate Tax bill, or utility bill at your home",
                ],
                where_to_get="Your employer payroll portal or the Philadelphia Department of Revenue.",
                common_mistakes=[
                    "Leaving off Box 19 local tax withheld on Form W-2",
                ],
                counts_for_programs=[
                    "Philadelphia Wage Tax Refund",
                    "PA Schedule SP Tax Forgiveness",
                    "Philadelphia Homestead Exemption",
                    "Philadelphia Longtime Owner Occupants Program",
                ],
                status="POSTPONED_EXPEDITED" if is_expedited else "REQUIRED",
                citation="Phila. Code secs. 19-1301.1 & 19-3903; 61 Pa. Code sec. 119.10",
                source_url="https://www.phila.gov/services/payments-assistance-taxes/taxes/business-taxes/business-taxes-by-type/wage-tax-employers/",
            )
        )

    if any((m.age is not None and m.age < 19) for m in members):
        child_cite = (
            "26 U.S.C. sec. 24(h)(7), 7 CFR sec. 273.2(f)(1)(v) & PA SNAP Handbook sec. 578.3"
            if "pa" in chain
            else "26 U.S.C. sec. 24(h)(7) & 7 CFR sec. 273.2(f)(1)(v)"
        )
        items.append(
            DocumentRequirementCard(
                template_id="tpl_child_ssn_and_birth",
                proof_type="citizenship_or_birth_record",
                plain_language_title="Child Birth Record and Social Security Card (For Tax Credits)",
                why_needed=(
                    "Food help will not wait on a Social Security card, but claiming the Child Tax Credit requires a work-eligible Social Security card for each child under 17."
                ),
                accepted_examples=[
                    "Social Security card for each claimed child",
                    "Birth certificate (issued on or after July 1, 2010 if from Puerto Rico)",
                ],
                where_to_get="Social Security Administration or state vital records office.",
                common_mistakes=[
                    "Delaying a food application while waiting for a replacement card",
                ],
                counts_for_programs=["Child Tax Credit", "Additional Child Tax Credit", "EITC", "CHIP"],
                status="POSTPONED_EXPEDITED" if is_expedited else "REQUIRED",
                citation=child_cite,
                source_url="https://www.irs.gov/pub/irs-pdf/p4012.pdf",
            )
        )

    resident_paragraphs = [
        f"You have at least {cure_rec.value_int} days from {case.as_of_date.isoformat()} to send required proof.",
        f"For pay proof, send papers from the last {rec_days} days. One clear photo can count for food, health, and tax help.",
        "If you cannot get a paper from a boss or landlord, tell us right away and we will help you get proof.",
    ]
    lint_rep = lint_notice_text(resident_paragraphs, jurisdiction=case.jurisdiction)
    if not lint_rep.passed:
        raise ValueError(
            "RequiredDocumentChecklist failed Glossary lint gate: "
            + "; ".join(f"{i.rule_id}:{i.message}" for i in lint_rep.issues)
        )

    return RequiredDocumentChecklist(
        jurisdiction=case.jurisdiction,
        as_of_date=case.as_of_date,
        application_stage=case.application_stage,
        cure_window_days=cure_rec.value_int,
        cure_citation=cure_rec.citation,
        resident_headline=(
            "Fast 7-day food help needs only proof of who you are today."
            if is_expedited
            else f"Proof checklist for your home ({cure_rec.value_int} days to send missing items)."
        ),
        resident_paragraphs=resident_paragraphs,
        items=items,
        lint_report=lint_rep,
    )


def map_confirmed_documents_to_case(
    repo: PolicyRepositoryProtocol,
    members: list[PersonFact],
    case: DwellingAndCaseFacts,
    documents: list[PreClassifiedDocument],
) -> MappedCaseEvaluationResponse:
    applied_ids: list[str] = []
    skipped_unconfirmed: list[str] = []
    pay_notes: list[str] = []
    fti_docs_used: list[str] = []
    fti_blocked = False

    by_id: dict[str, PersonFact] = {m.person_id: clone_person_with_updates(m) for m in members}
    benefits_case = clone_case_with_updates(case)
    tax_by_id: dict[str, PersonFact] = {m.person_id: clone_person_with_updates(m) for m in members}
    tax_case = clone_case_with_updates(case)

    for idx, doc in enumerate(documents, start=1):
        rec_tag = f"{doc.document_type}#{idx}"
        if not doc.human_confirmed:
            skipped_unconfirmed.append(rec_tag)
            continue

        proof_cat: ProofRequirementCategory = (
            doc.proof_type
            or DOCTYPE_DEFAULT_PROOF_TYPE.get(doc.document_type, "income_verification")
        )
        counts_for = list(
            doc.target_programs or DOCTYPE_CROSS_PROGRAM_MAP.get(doc.document_type, ["SNAP"])
        )
        last4, _ = mask_tin_to_last4(doc.tin_or_last4)
        eff_conf_bps = min([doc.confidence_bps] + [gf.confidence_bps for gf in doc.grounded_fields])
        suff = prove_document_sufficiency(
            repo=repo,
            jurisdiction=case.jurisdiction,
            as_of_date=case.as_of_date,
            proof_type=proof_cat,
            document_type=doc.document_type,
            target_programs=counts_for,
            confidence_bps=eff_conf_bps,
            human_confirmed=doc.human_confirmed,
            document_effective_date=doc.document_effective_date,
            expiration_date=doc.expiration_date,
            application_stage=case.application_stage,
            has_applicant_name=doc.has_applicant_name,
            verified_monthly_hours=doc.verified_monthly_hours,
            has_abawd_exemption_code=doc.has_abawd_exemption_code,
            reported_monthly_income_cents=doc.reported_monthly_income_cents,
            electronic_wage_match_cents=doc.electronic_wage_match_cents,
            shelter_is_questionable=case.shelter_is_questionable or doc.shelter_is_questionable,
            claiming_actual_utilities_above_sua=doc.claiming_actual_utilities_above_sua,
            masked_tin_present=(len(last4) == 4),
        )

        target_pid = doc.person_id if doc.person_id in by_id else members[0].person_id

        if doc.document_type in FTI_FORM_TYPES:
            if suff.overall_verdict != "SAT":
                continue
            applied_ids.append(rec_tag)
            fti_docs_used.append(doc.document_type)
            consent_ok = bool(case.irc_7216_consent_signed or doc.irc_7216_consent_signed)

            if doc.document_type == "W-2":
                annual_wages = (
                    doc.w2_box18_local_wages_cents
                    if (
                        doc.w2_box20_locality.upper() == "PHL"
                        and doc.w2_box18_local_wages_cents > 0
                        and doc.w2_box1_wages_cents == 0
                    )
                    else doc.w2_box1_wages_cents
                )
                monthly_from_w2 = annual_wages // 12
                tax_by_id[target_pid] = clone_person_with_updates(
                    tax_by_id[target_pid],
                    monthly_wages_cents=monthly_from_w2,
                )
                if doc.w2_box19_local_tax_cents > 0:
                    tax_case = clone_case_with_updates(
                        tax_case,
                        phl_wage_tax_withheld_cents=doc.w2_box19_local_tax_cents,
                        irc_7216_consent_signed=consent_ok,
                    )
                if consent_ok:
                    by_id[target_pid] = clone_person_with_updates(
                        by_id[target_pid],
                        monthly_wages_cents=monthly_from_w2,
                    )
                    benefits_case = clone_case_with_updates(
                        benefits_case,
                        phl_wage_tax_withheld_cents=(
                            doc.w2_box19_local_tax_cents
                            if doc.w2_box19_local_tax_cents > 0
                            else benefits_case.phl_wage_tax_withheld_cents
                        ),
                        irc_7216_consent_signed=True,
                    )
                else:
                    fti_blocked = True
            elif doc.document_type in {"1099-NEC", "Schedule_C"}:
                net_se = doc.schedule_c_net_cents or doc.nonemployee_comp_cents
                tax_by_id[target_pid] = clone_person_with_updates(
                    tax_by_id[target_pid],
                    schedule_c_net_profit_cents=net_se,
                    schedule_c_expenses_cents=doc.schedule_c_expenses_cents,
                )
                if consent_ok:
                    by_id[target_pid] = clone_person_with_updates(
                        by_id[target_pid],
                        monthly_wages_cents=max(0, net_se) // 12,
                        schedule_c_net_profit_cents=net_se,
                        schedule_c_expenses_cents=doc.schedule_c_expenses_cents,
                    )
                else:
                    fti_blocked = True
            elif doc.document_type == "1095-A":
                if doc.f1095a_slcsp_annual_cents > 0:
                    slcsp_monthly = doc.f1095a_slcsp_annual_cents // 12
                    tax_case = clone_case_with_updates(
                        tax_case,
                        aca_rating_area_age21_slcsp_monthly_cents=slcsp_monthly,
                        irc_7216_consent_signed=consent_ok,
                    )
                    if consent_ok:
                        benefits_case = clone_case_with_updates(
                            benefits_case,
                            aca_rating_area_age21_slcsp_monthly_cents=slcsp_monthly,
                            irc_7216_consent_signed=True,
                        )
                        pay_notes.append(
                            f"1095-A SLCSP annual=${doc.f1095a_slcsp_annual_cents / 100:.2f} -> monthly=${slcsp_monthly / 100:.2f}, APTC=${doc.f1095a_aptc_annual_cents / 100:.2f}"
                        )
                    else:
                        fti_blocked = True
            elif doc.document_type == "1098-T":
                tax_by_id[target_pid] = clone_person_with_updates(
                    tax_by_id[target_pid],
                    is_student=True,
                    is_higher_ed_half_time_or_more=doc.f1098t_half_time_student,
                )
                if consent_ok:
                    by_id[target_pid] = clone_person_with_updates(
                        by_id[target_pid],
                        is_student=True,
                        is_higher_ed_half_time_or_more=doc.f1098t_half_time_student,
                    )
                    pay_notes.append(
                        f"1098-T tuition=${doc.f1098t_payments_received_cents / 100:.2f}, half_time={doc.f1098t_half_time_student}"
                    )
                else:
                    fti_blocked = True
            elif doc.document_type == "13614-C":
                dep_care_monthly = (
                    doc.f13614c_dependent_care_annual_cents // 12
                    if doc.f13614c_dependent_care_annual_cents > 0
                    else tax_by_id[target_pid].monthly_dependent_care_cents
                )
                tax_by_id[target_pid] = clone_person_with_updates(
                    tax_by_id[target_pid],
                    is_student=tax_by_id[target_pid].is_student or doc.f13614c_is_student,
                    is_permanently_totally_disabled=(
                        tax_by_id[target_pid].is_permanently_totally_disabled or doc.f13614c_is_disabled
                    ),
                    is_elderly_or_disabled=(
                        tax_by_id[target_pid].is_elderly_or_disabled or doc.f13614c_is_disabled
                    ),
                    monthly_dependent_care_cents=dep_care_monthly,
                )
                if doc.f13614c_retirement_contribution_cents > 0:
                    tax_case = clone_case_with_updates(
                        tax_case,
                        annual_retirement_contribution_cents=doc.f13614c_retirement_contribution_cents,
                        irc_7216_consent_signed=consent_ok,
                    )
                if consent_ok:
                    by_id[target_pid] = clone_person_with_updates(
                        by_id[target_pid],
                        is_student=by_id[target_pid].is_student or doc.f13614c_is_student,
                        is_permanently_totally_disabled=(
                            by_id[target_pid].is_permanently_totally_disabled or doc.f13614c_is_disabled
                        ),
                        is_elderly_or_disabled=(
                            by_id[target_pid].is_elderly_or_disabled or doc.f13614c_is_disabled
                        ),
                        monthly_dependent_care_cents=(
                            doc.f13614c_dependent_care_annual_cents // 12
                            if doc.f13614c_dependent_care_annual_cents > 0
                            else by_id[target_pid].monthly_dependent_care_cents
                        ),
                    )
                    if doc.f13614c_retirement_contribution_cents > 0:
                        benefits_case = clone_case_with_updates(
                            benefits_case,
                            annual_retirement_contribution_cents=doc.f13614c_retirement_contribution_cents,
                            irc_7216_consent_signed=True,
                        )
                    pay_notes.append(
                        f"13614-C intake mapped: student={doc.f13614c_is_student}, disabled={doc.f13614c_is_disabled}, dep_care_yr=${doc.f13614c_dependent_care_annual_cents / 100:.2f}, retirement=${doc.f13614c_retirement_contribution_cents / 100:.2f}"
                    )
                else:
                    fti_blocked = True
            continue

        if proof_cat == "income_verification" and suff.overall_verdict == "SAT":
            applied_ids.append(rec_tag)
            if doc.gross_pay_cents is not None:
                conv = convert_pay_to_monthly_cents(
                    raw_pay_cents=doc.gross_pay_cents,
                    frequency=doc.pay_frequency,
                    repo=repo,
                    jurisdiction=case.jurisdiction if case.jurisdiction != "pr" else "us",
                    as_of_date=case.as_of_date,
                    conversion_mode="federal_273_10_default",
                )
                monthly_val = conv.monthly_converted_cents
                pay_notes.append(
                    f"Converted {doc.document_type} ${doc.gross_pay_cents / 100:,.2f} ({doc.pay_frequency}, "
                    f"{conv.multiplier_display}) -> ${monthly_val / 100:,.2f}/mo [{conv.citation}]."
                )
            else:
                monthly_val = doc.reported_monthly_income_cents or 0
            by_id[target_pid] = clone_person_with_updates(
                by_id[target_pid], monthly_wages_cents=monthly_val
            )
            tax_by_id[target_pid] = clone_person_with_updates(
                tax_by_id[target_pid], monthly_wages_cents=monthly_val
            )
            if doc.electronic_wage_match_cents is not None:
                benefits_case = clone_case_with_updates(
                    benefits_case,
                    electronic_wage_match_monthly_cents=doc.electronic_wage_match_cents,
                )
        elif proof_cat in {"shelter_expense", "utility_expense", "medical_expense", "dependent_care_expense"}:
            applied_ids.append(rec_tag)
            snap_v = suff.per_program_verdicts.get("SNAP")
            if doc.internet_fee_cents > 0:
                benefits_case = clone_case_with_updates(
                    benefits_case,
                    internet_fee_included_in_utility_cents=(
                        benefits_case.internet_fee_included_in_utility_cents + doc.internet_fee_cents
                    ),
                )
            if snap_v and snap_v.status == "DEDUCTION_DISALLOWED_NON_DENIAL":
                amt = doc.expense_amount_cents or 0
                if proof_cat in {"shelter_expense", "utility_expense"}:
                    benefits_case = clone_case_with_updates(
                        benefits_case,
                        unverified_shelter_expense_cents=(
                            benefits_case.unverified_shelter_expense_cents + amt
                        ),
                    )
                elif proof_cat == "medical_expense":
                    benefits_case = clone_case_with_updates(
                        benefits_case,
                        unverified_medical_expense_cents=(
                            benefits_case.unverified_medical_expense_cents + amt
                        ),
                    )
                elif proof_cat == "dependent_care_expense":
                    benefits_case = clone_case_with_updates(
                        benefits_case,
                        unverified_dependent_care_cents=(
                            benefits_case.unverified_dependent_care_cents + amt
                        ),
                    )
            elif suff.overall_verdict == "SAT" and doc.expense_amount_cents is not None:
                if proof_cat == "shelter_expense":
                    benefits_case = clone_case_with_updates(
                        benefits_case,
                        monthly_rent_or_mortgage_cents=doc.expense_amount_cents,
                    )
                elif proof_cat == "medical_expense":
                    by_id[target_pid] = clone_person_with_updates(
                        by_id[target_pid],
                        monthly_medical_expenses_cents=doc.expense_amount_cents,
                    )

    evaluator = MultiProgramEvaluator(repo)
    benefits_members = [by_id[m.person_id] for m in members]
    tax_members = [tax_by_id[m.person_id] for m in members]

    if not fti_blocked:
        merged_eval = evaluator.evaluate_all(benefits_members, benefits_case)
        if fti_docs_used:
            docs_label = ", ".join(sorted(set(fti_docs_used)))
            fti_msg = (
                f"IRC sec. 7216 taxpayer consent signed: confirmed tax-form facts ({docs_label}) "
                "applied across eligible tax and benefit programs."
            )
        else:
            fti_msg = (
                "No federal tax information (FTI) documents were applied: confirmed non-tax "
                "facts applied across eligible programs."
            )
        final_members = benefits_members
        final_case = benefits_case
    else:
        ben_eval = evaluator.evaluate_all(benefits_members, benefits_case)
        tax_eval = evaluator.evaluate_all(tax_members, tax_case)
        tax_prog_names = {
            "EITC",
            "Child Tax Credit",
            "Additional Child Tax Credit",
            "VITA",
            "State Earned Income Tax Credit",
            "PA Schedule SP Tax Forgiveness",
            "Philadelphia Wage Tax Refund",
        }
        tax_map = {r.program: r for r in tax_eval.results if r.program in tax_prog_names}
        combined_results = [tax_map.get(r.program, r) for r in ben_eval.results]
        merged_eval = MultiProgramEvaluation(
            jurisdiction=ben_eval.jurisdiction,
            jurisdiction_chain=ben_eval.jurisdiction_chain,
            as_of_date=ben_eval.as_of_date,
            units=ben_eval.units,
            results=combined_results,
        )
        docs_label = ", ".join(sorted(set(fti_docs_used)))
        fti_msg = (
            f"IRC sec. 7216 consent is NOT signed: confirmed tax-form facts ({docs_label}) "
            "populated tax-credit checks only and were blocked from non-tax benefit programs "
            "(such as SNAP, Medicaid, CHIP, and LIHEAP) per 26 U.S.C. secs. 6103 & 7216."
        )
        final_members = benefits_members
        final_case = benefits_case

    return MappedCaseEvaluationResponse(
        applied_record_ids=applied_ids,
        skipped_unconfirmed_ids=skipped_unconfirmed,
        fti_blocked_from_benefits=fti_blocked,
        fti_gate_explanation=fti_msg,
        pay_conversion_notes=pay_notes,
        updated_members=final_members,
        updated_case=final_case,
        evaluation=merged_eval,
    )


__all__ = [
    "BoundingBox2D",
    "DOCTYPE_CROSS_PROGRAM_MAP",
    "DOCTYPE_DEFAULT_PROOF_TYPE",
    "DeficiencyCureNotice",
    "DocumentRequirementCard",
    "DocumentSubmissionEvaluationResponse",
    "DocumentSubmissionRecord",
    "DocumentSufficiencyLedger",
    "FTITaxExtractionRecord",
    "FTI_FORM_TYPES",
    "FieldDisposition",
    "GroundedExtractedField",
    "IRCAuthorityCode",
    "MappedCaseEvaluationResponse",
    "MultimodalExtractorProtocol",
    "NativeZeroOcrMultimodalAdapter",
    "OverrideRationaleCode",
    "PreClassifiedDocument",
    "RequiredDocumentChecklist",
    "ReviewAction",
    "SufficiencyTelemetryReport",
    "ZeroOcrQualityReport",
    "_build_cure_notice",
    "build_required_documents_checklist",
    "build_vlm_grounded_response_schema",
    "inspect_upload_bytes_zero_ocr",
    "map_confirmed_documents_to_case",
    "mask_tin_to_last4",
    "render_document_overlay_svg",
    "synthesize_default_grounded_fields",
]
