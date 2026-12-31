from __future__ import annotations

import io
import re
import uuid
import xml.etree.ElementTree as ET
import zipfile
from datetime import UTC, datetime
from typing import Literal

import defusedxml.ElementTree as DefusedET

from policy_system.work_a_case.quality_control.fns380_models import (
    ALLOWED_FINDING_TYPES,
    ALLOWED_REPORT_TYPES,
    ALLOWED_STATE_FIPS_CODES,
    ALLOWED_STATE_POSTAL_CODES,
    EXTENDED_PERSON_ELEMENT_PREFIXES,
    FNS_310_CITATIONS,
    NARRATIVE_MULTI_INSTANCE_FIELDS,
    FNS380CaseReviewRecord,
    FNS380ScopeBoundaryError,
    FNS380ValidationError,
    FNS380XmlSubmissionResult,
    SNAPQCSV1018SanityIssue,
    SNAPQCSV1018ValidationReport,
    resolve_snap_qc_state_fips,
)


def _xml_escape(val: str | None) -> str:
    if not val:
        return ""
    return (
        val.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
        .replace("'", "&apos;")
    )


def _cents_to_dec(cents: int) -> str:
    sign = "-" if cents < 0 else ""
    d, r = divmod(abs(cents), 100)
    return f"{sign}{d}.{r:02d}"


def validate_fns380_xml(xml_text: str) -> list[str]:
    """
    Validates generated FNS-380-1 XML well-formedness, required sections, E01-E22 taxonomy,
    in-scope FIPS 5-2 state codes, federal FY month alignment, and FindingType allow-list.
    """
    errors: list[str] = []
    try:
        root = DefusedET.fromstring(xml_text)
    except ET.ParseError as exc:
        return [f"XML is not well-formed: {exc}"]

    for req_sec in ("SubmissionHeader", "SummaryStatistics", "ErrorCodeTaxonomy", "CaseReviews"):
        if root.find(req_sec) is None:
            errors.append(f"Missing required section: <{req_sec}>")

    case_reviews_el = root.find("CaseReviews")
    review_els = case_reviews_el.findall("CaseReview") if case_reviews_el is not None else []
    if not review_els:
        errors.append("At least one <CaseReview> element is required for federal submission")

    tax_el = root.find("ErrorCodeTaxonomy")
    present_codes = {
        (c.findtext("Code") or "")
        for c in (tax_el.findall("ErrorCodeDefinition") if tax_el is not None else [])
    }
    for idx in range(1, 23):
        code = f"E{idx:02d}"
        if code not in present_codes:
            errors.append(f"Missing ErrorCodeTaxonomy entry: {code}")

    hdr = root.find("SubmissionHeader")
    if hdr is not None:
        st_code = hdr.findtext("StateCode") or ""
        if st_code not in ALLOWED_STATE_POSTAL_CODES:
            errors.append(f"StateCode '{st_code}' is not in the 7 in-scope SNAP Part 275 states.")
        fy_txt = hdr.findtext("FederalFiscalYear") or ""
        sm_txt = hdr.findtext("SampleMonth") or ""
        rep_type = hdr.findtext("ReportType") or ""
        if rep_type not in ALLOWED_REPORT_TYPES:
            errors.append(f"ReportType must be QC_ACTIVE or QC_NEGATIVE; got {rep_type!r}")
        if not re.match(r"^\d{4}$", fy_txt):
            errors.append(f"FederalFiscalYear must be 4 digits; got {fy_txt!r}")
        m_sm = re.match(r"^(\d{2})/(\d{4})$", sm_txt)
        if not m_sm:
            errors.append(f"SampleMonth must be MM/YYYY; got {sm_txt!r}")
        elif re.match(r"^\d{4}$", fy_txt):
            mm, sm_yr, fy = int(m_sm.group(1)), int(m_sm.group(2)), int(fy_txt)
            if not 1 <= mm <= 12:
                errors.append(f"SampleMonth month must be 01..12; got {sm_txt!r}")
            elif 1 <= mm <= 9 and sm_yr != fy:
                errors.append(f"SampleMonth {sm_txt}: months 01..09 must fall in {fy} for FY{fy}")
            elif 10 <= mm <= 12 and sm_yr != fy - 1:
                errors.append(f"SampleMonth {sm_txt}: months 10..12 must fall in {fy - 1} for FY{fy}")

    for rev in review_els:
        if rev.find(".//SSN") is not None:
            errors.append("Forbidden <SSN> element present; use <ContactEmail> per May 2026 FR update.")
        ft = rev.findtext("./FindingsSummary/FindingType") or ""
        if ft not in ALLOWED_FINDING_TYPES:
            errors.append(f"Invalid FindingType value: {ft!r}")

    return errors


def build_fns380_xml_from_reviews(
    jurisdiction_code: str,
    federal_fiscal_year: int,
    sample_month: str,
    reviews: list[FNS380CaseReviewRecord],
    report_type: Literal["QC_ACTIVE", "QC_NEGATIVE"] = "QC_ACTIVE",
) -> FNS380XmlSubmissionResult:
    state_postal, state_fips, _state_name = resolve_snap_qc_state_fips(jurisdiction_code)
    if not reviews:
        raise FNS380ValidationError([f"No QC reviews found for sample month {sample_month}"], no_data=True)

    sub_id = f"FNS380-{uuid.uuid4().hex[:10].upper()}"
    gen_at = datetime.now(UTC).isoformat()
    pay_errors = sum(1 for r in reviews if r.is_payment_error)
    total_var_cents = sum(r.variance_cents for r in reviews)

    tax_xml = "\n".join(
        f"    <ErrorCodeDefinition>\n"
        f"      <Code>{code}</Code>\n"
        f"      <Section>{_xml_escape(meta['section'])}</Section>\n"
        f"      <Title>{_xml_escape(meta['title'])}</Title>\n"
        f"      <CFRReference>{_xml_escape(meta['cfrReference'])}</CFRReference>\n"
        f"    </ErrorCodeDefinition>"
        for code, meta in FNS_310_CITATIONS.items()
    )

    rev_blocks: list[str] = []
    for r in reviews:
        inc_lines = "\n".join(
            f"        <IncomeEntry>\n"
            f"          <ElementCode>{_xml_escape(ie.element_code)}</ElementCode>\n"
            f"          <FNS310ErrorCode>{_xml_escape(ie.fns310_error_code)}</FNS310ErrorCode>\n"
            f"          <ElementDescription>{_xml_escape(ie.element_description)}</ElementDescription>\n"
            f"          <IncomeCategory>{_xml_escape(ie.income_category)}</IncomeCategory>\n"
            f"          <NatureCode>{_xml_escape(ie.nature_code)}</NatureCode>\n"
            f"          <LocalAgencyAmount>{_cents_to_dec(ie.local_agency_amount_cents)}</LocalAgencyAmount>\n"
            f"          <CorrectedAmount>{_cents_to_dec(ie.corrected_amount_cents)}</CorrectedAmount>\n"
            f"          <IsDiscrepant>{'Y' if ie.is_discrepant else 'N'}</IsDiscrepant>\n"
            f"        </IncomeEntry>"
            for ie in r.income_entries
        )
        q_lines = "\n".join(
            f"      <DataQuestion>\n"
            f"        <QuestionCode>{_xml_escape(dq.question_code)}</QuestionCode>\n"
            f"        <QuestionText>{_xml_escape(dq.question_text)}</QuestionText>\n"
            f"        <LocalAgencyResponse>{_xml_escape(dq.local_agency_response)}</LocalAgencyResponse>\n"
            f"        <CorrectedResponse>{_xml_escape(dq.corrected_response)}</CorrectedResponse>\n"
            f"        <IsCorrect>{'U' if dq.is_correct is None else ('Y' if dq.is_correct else 'N')}</IsCorrect>\n"
            f"      </DataQuestion>"
            for dq in r.data_questions
        )
        rev_blocks.append(
            f"    <CaseReview>\n"
            f"      <ReviewHeader>\n"
            f"        <ReviewId>{_xml_escape(r.review_id)}</ReviewId>\n"
            f"        <ReviewNumber>{_xml_escape(r.review_number)}</ReviewNumber>\n"
            f"        <SampleMonth>{_xml_escape(r.sample_month)}</SampleMonth>\n"
            f"        <ProjectAreaCode>{_xml_escape(r.project_area_code)}</ProjectAreaCode>\n"
            f"        <CaseId>{r.case_id}</CaseId>\n"
            f"        <HOHName>{_xml_escape(r.hoh_name)}</HOHName>\n"
            f"        <HouseholdSize>{r.household_size}</HouseholdSize>\n"
            f"        <SNAPResult>{_xml_escape(r.snap_result)}</SNAPResult>\n"
            f"        <ContactEmail>{_xml_escape(r.contact_email)}</ContactEmail>\n"
            f"        <DispositionDeadlineDate>{r.disposition_clock.disposition_deadline_date.isoformat()}</DispositionDeadlineDate>\n"
            f"      </ReviewHeader>\n"
            f"      <FindingsSummary>\n"
            f"        <FindingType>{_xml_escape(r.finding_type)}</FindingType>\n"
            f"        <IsPaymentError>{'Y' if r.is_payment_error else 'N'}</IsPaymentError>\n"
            f"        <ErrorAmount>{_cents_to_dec(r.error_amount_cents)}</ErrorAmount>\n"
            f"        <LocalAgencyAllotment>{_cents_to_dec(r.agency_allotment_cents)}</LocalAgencyAllotment>\n"
            f"        <CorrectAllotment>{_cents_to_dec(r.correct_allotment_cents)}</CorrectAllotment>\n"
            f"        <VarianceAmount>{_cents_to_dec(r.variance_cents)}</VarianceAmount>\n"
            f"        <QCToleranceThreshold>{_cents_to_dec(r.tolerance_cents)}</QCToleranceThreshold>\n"
            f"      </FindingsSummary>\n"
            f"      <IncomeSection>\n"
            f"        <LocalAgencyGrossIncome>{_cents_to_dec(r.agency_gross_income_cents)}</LocalAgencyGrossIncome>\n"
            f"        <CorrectedGrossIncome>{_cents_to_dec(r.corrected_gross_income_cents)}</CorrectedGrossIncome>\n"
            f"        <LocalAgencyNetIncome>{_cents_to_dec(r.agency_net_income_cents)}</LocalAgencyNetIncome>\n"
            f"        <CorrectedNetIncome>{_cents_to_dec(r.corrected_net_income_cents)}</CorrectedNetIncome>\n"
            f"        <IncomeEntries>\n{inc_lines}\n        </IncomeEntries>\n"
            f"      </IncomeSection>\n"
            f"      <DataQuestions>\n{q_lines}\n      </DataQuestions>\n"
            f"      <SectionE>\n"
            f"        <CaseReviewNarrative>{_xml_escape(r.section_e_case_narrative)}</CaseReviewNarrative>\n"
            f"      </SectionE>\n"
            f"      <SectionF>\n"
            f"        <WorksheetNarrative>{_xml_escape(r.section_f_worksheet_narrative)}</WorksheetNarrative>\n"
            f"      </SectionF>\n"
            f"    </CaseReview>"
        )

    xml_doc = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        f'<FNS380Submission xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
        f'submissionId="{_xml_escape(sub_id)}" specVersion="FNS-380-1" system="FNS-388-QC">\n'
        f"  <SubmissionHeader>\n"
        f"    <StateCode>{state_postal}</StateCode>\n"
        f"    <StateFips>{state_fips}</StateFips>\n"
        f"    <FederalFiscalYear>{federal_fiscal_year}</FederalFiscalYear>\n"
        f"    <SampleMonth>{_xml_escape(sample_month)}</SampleMonth>\n"
        f"    <Program>SNAP</Program>\n"
        f"    <ReportType>{report_type}</ReportType>\n"
        f"    <GeneratedAt>{_xml_escape(gen_at)}</GeneratedAt>\n"
        f"    <SubmissionId>{_xml_escape(sub_id)}</SubmissionId>\n"
        f"    <ComplianceCitation>7 CFR 275.12; 7 CFR 275.14(d); 7 CFR 275.21; FNS Handbook 310</ComplianceCitation>\n"
        f"  </SubmissionHeader>\n"
        f"  <SummaryStatistics>\n"
        f"    <TotalReviewsSubmitted>{len(reviews)}</TotalReviewsSubmitted>\n"
        f"    <PaymentErrorCount>{pay_errors}</PaymentErrorCount>\n"
        f"    <NonPaymentErrorCount>{len(reviews) - pay_errors}</NonPaymentErrorCount>\n"
        f"    <TotalVarianceDollars>{_cents_to_dec(total_var_cents)}</TotalVarianceDollars>\n"
        f"  </SummaryStatistics>\n"
        f"  <ErrorCodeTaxonomy>\n{tax_xml}\n  </ErrorCodeTaxonomy>\n"
        f"  <CaseReviews>\n{chr(10).join(rev_blocks)}\n  </CaseReviews>\n"
        f"</FNS380Submission>"
    )

    val_errs = validate_fns380_xml(xml_doc)
    if val_errs:
        raise FNS380ValidationError(val_errs)

    return FNS380XmlSubmissionResult(
        xml=xml_doc,
        review_count=len(reviews),
        payment_error_count=pay_errors,
        state_postal_code=state_postal,
        state_fips_code=state_fips,
        federal_fiscal_year=federal_fiscal_year,
        sample_month=sample_month,
        generated_at=gen_at,
        submission_receipt_id=sub_id,
    )


def generate_fns380_fy_batch_zip(
    jurisdiction_code: str,
    federal_fiscal_year: int,
    reviews_by_sample_month: dict[str, list[FNS380CaseReviewRecord]],
    start_fy_month: int = 1,
    end_fy_month: int = 12,
) -> bytes:
    """
    Generates a 12-month federal fiscal year ZIP archive (Oct of FY-1 through Sep of FY).
    Months with zero reviews (no_data=True) are omitted silently; months failing FNS-388
    validation emit a .error.txt diagnostic entry matching fns380XmlService.ts.
    """
    state_postal, _fips, _name = resolve_snap_qc_state_fips(jurisdiction_code)
    fy_months = [
        ("10", federal_fiscal_year - 1),
        ("11", federal_fiscal_year - 1),
        ("12", federal_fiscal_year - 1),
        ("01", federal_fiscal_year),
        ("02", federal_fiscal_year),
        ("03", federal_fiscal_year),
        ("04", federal_fiscal_year),
        ("05", federal_fiscal_year),
        ("06", federal_fiscal_year),
        ("07", federal_fiscal_year),
        ("08", federal_fiscal_year),
        ("09", federal_fiscal_year),
    ]
    selected = fy_months[max(0, start_fy_month - 1) : min(12, end_fy_month)]
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        for mm, yyyy in selected:
            sm = f"{mm}/{yyyy}"
            month_reviews = reviews_by_sample_month.get(sm, [])
            if not month_reviews:
                continue
            safe_month = sm.replace("/", "-")
            try:
                res = build_fns380_xml_from_reviews(
                    jurisdiction_code=jurisdiction_code,
                    federal_fiscal_year=federal_fiscal_year,
                    sample_month=sm,
                    reviews=month_reviews,
                )
                zf.writestr(f"FNS-380-1-{state_postal}-{safe_month}.xml", res.xml)
            except FNS380ValidationError as exc:
                if exc.no_data:
                    continue
                err_body = "\n".join(
                    [
                        "FNS-380-1 Field-Level Validation Error Report",
                        "=============================================",
                        f"State Code  : {state_postal}",
                        f"Fiscal Year : {federal_fiscal_year}",
                        f"Sample Month: {sm}",
                        "Compliance  : FNS-388 QC Data Collection System spec; 7 CFR 275.12",
                        "",
                        f"Validation errors ({len(exc.validation_errors)}):",
                        *[f"  {i + 1}. {e}" for i, e in enumerate(exc.validation_errors)],
                    ]
                )
                zf.writestr(f"FNS-380-1-{state_postal}-{safe_month}.error.txt", err_body)
    return buf.getvalue()


def _escape_snapqcs_free_text(val: str) -> str:
    return val.replace("\\", "\\\\").replace("{", "\\{").replace("\n", "\\n")


def serialize_snapqcs_v10_18(
    jurisdiction_code: str,
    federal_fiscal_year: int,
    reviews: list[FNS380CaseReviewRecord],
    case_type: Literal["$Active", "$Negative"] = "$Active",
    *,
    allow_non_official_sandbox_preview: bool = False,
) -> str:
    """
    Serializes QC reviews to the USDA SNAPQCS Database v10.18 Variable-Length Upload format
    ($Active / $Negative header, 6-digit reviewNo, {fieldId} and {fieldId:rowIdx} pairs,
    and $TRAIL$fiscalYear$stateFips$stateName$reviewCount footer) and runs SC010..SC160 validation.
    """
    if not allow_non_official_sandbox_preview:
        raise FNS380ScopeBoundaryError(
            "Direct USDA SNAPQCS v10.18 upload generation is outside the Tax and Benefits "
            "Policy Navigator runtime boundary; official SNAPQCS v10.18 serialization runs "
            "exclusively in the dedicated SNAP Quality Control Platform. Pass "
            "allow_non_official_sandbox_preview=True only for internal non-upload testing."
        )
    _postal, state_fips, state_name = resolve_snap_qc_state_fips(jurisdiction_code)
    if not reviews:
        raise FNS380ValidationError(["At least one review is required for SNAPQCS upload"], no_data=True)

    lines: list[str] = [case_type]
    for rev in reviews:
        lines.append(rev.review_number)
        mm, yyyy = rev.sample_month.split("/")
        disp_code = "1"
        finding_code = (
            "2" if rev.finding_type == "overissuance"
            else "3" if rev.finding_type == "underissuance"
            else "1"
        )
        row_main = (
            f"{{380-1.SampleMonth}}{yyyy}{mm}"
            f"{{380-1.ProjectArea}}{rev.project_area_code}"
            f"{{380-1.Disposition}}{disp_code}"
            f"{{380-1.Finding}}{finding_code}"
            f"{{380-1.AllotmentIssued}}{rev.agency_allotment_cents // 100}"
            f"{{380-1.CorrectAllotment}}{rev.correct_allotment_cents // 100}"
            f"{{380-1.ErrorDollars}}{rev.error_amount_cents // 100}"
            f"{{380-1.HouseholdSize}}{rev.household_size}"
        )
        if rev.contact_email:
            row_main += f"{{380.ContactEmail}}{_escape_snapqcs_free_text(rev.contact_email)}"
        lines.append(row_main)

        if rev.section_b_members:
            b_tokens = "".join(
                f"{{380.B.PersonNumber:{m.row_idx}}}{m.person_number}"
                f"{{380.B.Age:{m.row_idx}}}{m.age}"
                f"{{380.B.RelCode:{m.row_idx}}}{m.relationship_code}"
                for m in rev.section_b_members
            )
            lines.append(b_tokens)

        if rev.extended_fields:
            ext_tokens = "".join(
                (
                    f"{{{ef.field_id}:{ef.row_idx}}}{ef.value}"
                    if ef.row_idx is not None
                    else f"{{{ef.field_id}}}{ef.value}"
                )
                for ef in rev.extended_fields
            )
            lines.append(ext_tokens)

        discrepant = [ie for ie in rev.income_entries if ie.is_discrepant]
        if discrepant:
            err_tokens = "".join(
                f"{{380-1.Sec2.Element:{idx}}}{ie.element_code}"
                f"{{380-1.Sec2.Nature:{idx}}}{ie.nature_code or '99'}"
                f"{{380-1.Sec2.AgencyAmt:{idx}}}{ie.local_agency_amount_cents // 100}"
                f"{{380-1.Sec2.CorrectAmt:{idx}}}{ie.corrected_amount_cents // 100}"
                for idx, ie in enumerate(discrepant)
            )
            lines.append(err_tokens)

        if rev.section_e_case_narrative:
            lines.append(f"{{380.SectionE}}{_escape_snapqcs_free_text(rev.section_e_case_narrative)}")
        if rev.section_f_worksheet_narrative:
            lines.append(f"{{380.SectionF}}{_escape_snapqcs_free_text(rev.section_f_worksheet_narrative)}")

    lines.append(f"$TRAIL${federal_fiscal_year}${state_fips}${state_name}${len(reviews)}")
    payload = "\n".join(lines)
    rep = validate_snapqcs_v10_18_upload(payload, authorized_state_fips=state_fips)
    if not rep.passed:
        raise FNS380ValidationError([f"{i.code}: {i.message}" for i in rep.issues])
    return payload


_SNAPQCS_PAIR_RX = re.compile(r"\{([^{}:]+)(?::(\d+))?\}((?:\\\{|\\\\|[^{])*)")


def validate_snapqcs_v10_18_upload(
    upload_text: str,
    authorized_state_fips: str | None = None,
) -> SNAPQCSV1018ValidationReport:
    """
    Runs USDA SNAPQCS v10.18 Variable-Length Upload Guide sanity checks SC010 through SC160,
    including Section B master-to-extended person rowIdx referential integrity (SC160).
    """
    issues: list[SNAPQCSV1018SanityIssue] = []
    raw_lines = [ln.strip() for ln in upload_text.splitlines() if ln.strip()]
    if len(raw_lines) < 3:
        issues.append(SNAPQCSV1018SanityIssue(code="SC060", message="Upload file missing header, body, or trailer."))
        return SNAPQCSV1018ValidationReport(passed=False, case_type="", issues=issues)

    header = raw_lines[0]
    if header not in {"$Active", "$Negative"}:
        issues.append(
            SNAPQCSV1018SanityIssue(code="SC060", message=f"Header must be $Active or $Negative; got {header!r}")
        )

    trailer = raw_lines[-1]
    m_trail = re.match(r"^\$TRAIL\$(\d{4})\$(\d{2})\$([^$]+)\$(\d+)$", trailer)
    fy_val: int | None = None
    st_fips: str | None = None
    st_name: str | None = None
    declared_count = 0
    if not m_trail:
        issues.append(
            SNAPQCSV1018SanityIssue(code="SC070", message=f"Trailer not properly formatted: {trailer!r}")
        )
    else:
        fy_val = int(m_trail.group(1))
        st_fips = m_trail.group(2)
        st_name = m_trail.group(3)
        declared_count = int(m_trail.group(4))
        if st_fips not in ALLOWED_STATE_FIPS_CODES:
            issues.append(
                SNAPQCSV1018SanityIssue(code="SC080", message=f"State FIPS {st_fips!r} not in authorized scope.")
            )
        if authorized_state_fips and st_fips != authorized_state_fips:
            issues.append(
                SNAPQCSV1018SanityIssue(
                    code="SC040",
                    message=f"State FIPS {st_fips} does not match authorized state {authorized_state_fips}.",
                )
            )

    seen_reviews: set[str] = set()
    current_rev: str | None = None
    seen_fields_per_rev: dict[str, set[str]] = {}
    sec_b_rows_per_rev: dict[str, set[int]] = {}
    ext_rows_per_rev: dict[str, list[tuple[str, int]]] = {}
    sec2_findings_per_rev: dict[str, set[int]] = {}

    for line in raw_lines[1:-1]:
        if not line.startswith("{"):
            if not re.match(r"^\d{6}$", line):
                issues.append(
                    SNAPQCSV1018SanityIssue(code="SC010", message=f"Review Number must be 6 digits; got {line!r}")
                )
                current_rev = line
            else:
                current_rev = line
                if current_rev in seen_reviews:
                    issues.append(
                        SNAPQCSV1018SanityIssue(code="SC020", message=f"Duplicated Review Number {current_rev}")
                    )
                seen_reviews.add(current_rev)
                seen_fields_per_rev.setdefault(current_rev, set())
                sec_b_rows_per_rev.setdefault(current_rev, set())
                ext_rows_per_rev.setdefault(current_rev, [])
                sec2_findings_per_rev.setdefault(current_rev, set())
            continue

        if current_rev is None:
            issues.append(
                SNAPQCSV1018SanityIssue(code="SC010", message="Field row encountered before 6-digit Review Number.")
            )
            continue

        for m_pair in _SNAPQCS_PAIR_RX.finditer(line):
            fid = m_pair.group(1)
            r_idx_str = m_pair.group(2)
            val = m_pair.group(3)
            r_idx = int(r_idx_str) if r_idx_str is not None else None
            composite_key = f"{fid}:{r_idx}" if r_idx is not None else fid

            if fid not in NARRATIVE_MULTI_INSTANCE_FIELDS:
                if composite_key in seen_fields_per_rev[current_rev]:
                    issues.append(
                        SNAPQCSV1018SanityIssue(
                            code="SC030",
                            message=f"Duplicated Field ID {composite_key} in review {current_rev}",
                        )
                    )
                seen_fields_per_rev[current_rev].add(composite_key)

            if fid == "380-1.SampleMonth" and fy_val is not None:
                if not re.match(r"^\d{6}$", val):
                    issues.append(SNAPQCSV1018SanityIssue(code="SC100", message=f"Invalid SampleMonth {val!r}"))
                else:
                    sm_yr, sm_mo = int(val[:4]), int(val[4:])
                    exp_fy = sm_yr + 1 if sm_mo >= 10 else sm_yr
                    if exp_fy != fy_val:
                        issues.append(
                            SNAPQCSV1018SanityIssue(
                                code="SC050",
                                message=f"SampleMonth {val} does not match trailer FY {fy_val}",
                            )
                        )

            if fid == "380.B.PersonNumber" and r_idx is not None:
                sec_b_rows_per_rev[current_rev].add(r_idx)

            if fid.startswith("380-1.Sec2.Element") and r_idx is not None:
                sec2_findings_per_rev[current_rev].add(r_idx)

            if r_idx is not None and any(fid.startswith(pref) for pref in EXTENDED_PERSON_ELEMENT_PREFIXES):
                ext_rows_per_rev[current_rev].append((fid, r_idx))

    if m_trail and len(seen_reviews) != declared_count:
        issues.append(
            SNAPQCSV1018SanityIssue(
                code="SC090",
                message=f"Trailer reviewCount {declared_count} != actual review count {len(seen_reviews)}",
            )
        )

    for rev_no in seen_reviews:
        if len(sec2_findings_per_rev.get(rev_no, set())) > 8:
            issues.append(
                SNAPQCSV1018SanityIssue(code="SC120", message=f"More than 8 Section 2 error findings in {rev_no}")
            )
        b_rows = sec_b_rows_per_rev.get(rev_no, set())
        if len(b_rows) > 16:
            issues.append(
                SNAPQCSV1018SanityIssue(code="SC130", message=f"More than 16 persons in Section B for {rev_no}")
            )
        for fid, r_idx in ext_rows_per_rev.get(rev_no, []):
            if r_idx not in b_rows:
                issues.append(
                    SNAPQCSV1018SanityIssue(
                        code="SC160",
                        message=f"Extended field {{{fid}:{r_idx}}} in review {rev_no} has no matching Section B rowIdx",
                    )
                )

    return SNAPQCSV1018ValidationReport(
        passed=(len(issues) == 0),
        case_type=header,
        fiscal_year=fy_val,
        state_fips=st_fips,
        state_name=st_name,
        review_count=len(seen_reviews),
        issues=issues,
    )
