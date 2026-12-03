from __future__ import annotations

import hashlib
import io
import json
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation
from threading import RLock
from typing import Literal
from uuid import uuid4

import pypdfium2 as pdfium
from PIL import Image, UnidentifiedImageError
from pydantic import BaseModel, Field
from pypdf import PdfReader

from policy_system.document_verification import (
    DocumentFactConflict,
    DocumentVerificationContext,
    EvidenceCandidate,
    EvidenceScope,
    compare_document_candidates,
)
from policy_system.staff_auth import StaffPrincipal

MAX_DOCUMENT_BYTES = 12 * 1024 * 1024
MAX_PDF_PAGES = 12
MAX_SESSION_DOCUMENTS = 25
MAX_ACTIVE_STAFF_SESSIONS = 100
MAX_EXTRACTED_CHARACTERS = 24_000
MAX_OCR_PAGE_PIXELS = 16_000_000
MAX_OCR_TOTAL_PIXELS = 60_000_000
SESSION_IDLE_TIMEOUT = timedelta(minutes=30)

DocumentType = str
ReviewState = str
ReviewAction = str


class DocumentExtractionQuality(BaseModel):
    status: Literal["TEXT_FOUND", "LIMITED_TEXT", "NO_TEXT"]
    character_count: int = Field(ge=0)
    guidance: str


class PayCandidate(BaseModel):
    gross_pay_cents: int | None = Field(default=None, ge=0)
    pay_frequency: Literal["weekly", "biweekly", "semimonthly", "monthly"] | None = None


class StaffIntakeSummary(BaseModel):
    intake_id: str
    label: str
    created_at: datetime


@dataclass
class ActiveStaffIntake:
    intake_id: str
    label: str
    created_by_subject: str
    created_at: datetime


class DocumentReviewRecord(BaseModel):
    document_id: str
    uploaded_by_subject: str
    evidence_scope: EvidenceScope | None = None
    document_type: DocumentType
    document_types: list[str] = Field(default_factory=list)
    extraction_method: str
    extracted_text: str
    extraction_quality: dict[str, object]
    pay_candidate: PayCandidate
    candidate_fields: dict[str, object] = field(default_factory=dict)
    verification_context: DocumentVerificationContext | None = None
    verification_assessment: dict[str, object] | None = None
    conflict_status: Literal[
        "NO_CONFLICT", "CONFLICT_REQUIRES_STAFF_REVIEW", "CONFLICT_REVIEWED_BY_STAFF",
    ] = "NO_CONFLICT"
    conflicts: list[DocumentFactConflict] = Field(default_factory=list)
    evidence_revision: str = ""
    conflict_reviewed_revision: str | None = None
    conflict_review_reason: str | None = None
    state: ReviewState
    uploaded_at: datetime
    worker_confirmed_by: str | None = None
    confirmed_pay: PayCandidate | None = None
    pay_conversion: dict[str, object] | None = None
    evaluation: dict[str, object] | None = None
    sampled_for_review: bool = False
    assigned_reviewer: str | None = None
    review_decision: ReviewAction | None = None
    reviewer_subject: str | None = None
    corrective_action: str | None = None


class CorrectiveActionRecord(BaseModel):
    document_id: str
    action: str = Field(min_length=1, max_length=2000)
    status: str = Field(default="open", pattern="^(open|resolved)$")


@dataclass
class ActiveStaffSession:
    session_id: str
    owner_subject: str
    organization_id: str | None
    created_at: datetime
    last_activity: datetime
    documents: dict[str, DocumentReviewRecord] = field(default_factory=dict)
    intakes: dict[str, ActiveStaffIntake] = field(default_factory=dict)
    corrective_actions: list[CorrectiveActionRecord] = field(default_factory=list)
    lock: RLock = field(default_factory=RLock, repr=False)


class EphemeralStaffSessions:
    """Process-memory case workspace with idle expiry and explicit session clearing."""

    def __init__(self) -> None:
        self._sessions: dict[str, ActiveStaffSession] = {}
        self._sessions_by_org: dict[str, str] = {}
        self._lock = RLock()

    def _purge_expired(self, now: datetime) -> None:
        expired = [
            session_id
            for session_id, session in self._sessions.items()
            if now - session.last_activity > SESSION_IDLE_TIMEOUT
        ]
        for session_id in expired:
            session = self._sessions.pop(session_id, None)
            if session and session.organization_id:
                self._sessions_by_org.pop(session.organization_id, None)

    def start(self, principal: StaffPrincipal, session_id: str | None = None) -> ActiveStaffSession:
        now = datetime.now(UTC)
        with self._lock:
            self._purge_expired(now)
            if session_id:
                session = self._sessions.get(session_id)
                if session is not None and (
                    session.organization_id == principal.organization_id
                    if session.organization_id
                    else session.owner_subject == principal.subject
                ):
                    session.last_activity = now
                    return session
            if principal.organization_id:
                organization_session_id = self._sessions_by_org.get(principal.organization_id)
                organization_session = self._sessions.get(organization_session_id or "")
                if organization_session is not None:
                    organization_session.last_activity = now
                    return organization_session
            if len(self._sessions) >= MAX_ACTIVE_STAFF_SESSIONS:
                raise RuntimeError("The active staff session limit has been reached.")
            session = ActiveStaffSession(
                session_id=uuid4().hex,
                owner_subject=principal.subject,
                organization_id=principal.organization_id,
                created_at=now,
                last_activity=now,
            )
            self._sessions[session.session_id] = session
            if session.organization_id:
                self._sessions_by_org[session.organization_id] = session.session_id
            return session

    def purge_expired(self) -> int:
        with self._lock:
            before = len(self._sessions)
            self._purge_expired(datetime.now(UTC))
            return before - len(self._sessions)

    def get(self, session_id: str | None, principal: StaffPrincipal) -> ActiveStaffSession:
        if not session_id or not re.fullmatch(r"[0-9a-f]{32}", session_id):
            raise KeyError("An active staff session is required.")
        now = datetime.now(UTC)
        with self._lock:
            self._purge_expired(now)
            session = self._sessions.get(session_id)
            if session is None:
                raise KeyError("The staff session has ended or expired.")
            self._authorize(session, principal)
            session.last_activity = now
            return session

    def clear(self, session_id: str | None, principal: StaffPrincipal) -> None:
        session = self.get(session_id, principal)
        with self._lock:
            self._sessions.pop(session.session_id, None)
            if session.organization_id:
                self._sessions_by_org.pop(session.organization_id, None)

    @staticmethod
    def _authorize(session: ActiveStaffSession, principal: StaffPrincipal) -> None:
        if session.organization_id:
            allowed = principal.organization_id == session.organization_id
        else:
            allowed = principal.subject == session.owner_subject
        if not allowed:
            raise PermissionError("This staff session belongs to a different user or organization.")


def _require_tesseract() -> str:
    executable = shutil.which("tesseract")
    if executable is None:
        raise RuntimeError(
            "Local OCR is not installed. Install Tesseract OCR and restart the application."
        )
    return executable


def _ocr_image(image: Image.Image) -> str:
    executable = _require_tesseract()
    image_buffer = io.BytesIO()
    image.convert("RGB").save(image_buffer, format="PNG")
    try:
        result = subprocess.run(
            [executable, "stdin", "stdout", "-l", "eng", "--psm", "6"],
            input=image_buffer.getvalue(),
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=30,
            check=False,
            shell=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError("Local OCR did not finish processing the document.") from exc
    if result.returncode != 0:
        raise RuntimeError("Local OCR could not read the uploaded document.")
    return result.stdout.decode("utf-8", errors="replace")


def _pdf_text(raw_bytes: bytes) -> str:
    reader = PdfReader(io.BytesIO(raw_bytes), strict=True)
    if len(reader.pages) > MAX_PDF_PAGES:
        raise ValueError(f"PDFs may contain no more than {MAX_PDF_PAGES} pages.")
    return "\n".join(page.extract_text() or "" for page in reader.pages)


def _ocr_pdf(raw_bytes: bytes) -> str:
    pdf = pdfium.PdfDocument(raw_bytes)
    try:
        page_count = len(pdf)
        if page_count > MAX_PDF_PAGES:
            raise ValueError(f"PDFs may contain no more than {MAX_PDF_PAGES} pages.")
        if page_count == 0:
            raise ValueError("The PDF does not contain readable pages.")
        extracted: list[str] = []
        total_pixels = 0
        for page_number in range(page_count):
            page = pdf[page_number]
            try:
                width, height = page.get_size()
                pixel_count = int(width * 1.6) * int(height * 1.6)
                total_pixels += pixel_count
                if pixel_count > MAX_OCR_PAGE_PIXELS or total_pixels > MAX_OCR_TOTAL_PIXELS:
                    raise ValueError("The PDF pages exceed the local OCR processing limit.")
                bitmap = page.render(scale=1.6)
                try:
                    image = bitmap.to_pil()
                    try:
                        extracted.append(_ocr_image(image))
                    finally:
                        image.close()
                finally:
                    bitmap.close()
            finally:
                page.close()
        return "\n".join(extracted)
    finally:
        pdf.close()


def _redact_sensitive_patterns(text: str) -> str:
    # Full tax identifiers are not needed to evaluate the policy facts supported here.
    return re.sub(r"(?<!\d)\d{3}[- ]?\d{2}[- ]?\d{4}(?!\d)", "[redacted identifier]", text)


def _classify_document(text: str) -> str:
    document_types = _classify_document_types(text)
    legacy_priority = (
        "paystub",
        "award_notice",
        "utility_bill",
        "lease_or_rent_receipt",
        "medical_expense",
        "relationship_document",
        "identity_document",
        "tax_document",
    )
    return next((item for item in legacy_priority if item in document_types), document_types[0])


def _classify_document_types(text: str) -> list[str]:
    normalized = text.lower()
    document_types: list[str] = []

    def add(document_type: str) -> None:
        if document_type not in document_types:
            document_types.append(document_type)

    if any(term in normalized for term in ("gross pay", "pay period", "paystub", "pay stub")):
        add("paystub")
    if any(term in normalized for term in ("benefit award", "award notice", "benefit amount")):
        add("award_notice")
    if any(term in normalized for term in ("utility bill", "electric service", "gas service")):
        add("utility_bill")
    if any(
        term in normalized
        for term in ("property tax bill", "real estate tax bill", "taxes paid", "tax collector")
    ):
        add("property_tax_record")
    if any(term in normalized for term in ("rent certificate", "pa-1000 rc", "landlord's oath")):
        add("rent_certificate")
    if any(term in normalized for term in (
        "lease agreement", "rental agreement", "rent receipt", "rent payment"
    )):
        add("lease_or_rent_receipt")
    if any(term in normalized for term in (
        "medical bill", "medical expense", "hospital bill", "pharmacy receipt",
        "patient responsibility"
    )):
        add("medical_expense")
    if any(term in normalized for term in (
        "birth certificate", "marriage certificate", "custody order"
    )):
        add("relationship_document")
    if any(
        term in normalized
        for term in (
            "birth certificate", "hospital birth record", "passport", "driver license",
            "driver's license", "medicare card", "baptismal record", "date of birth",
        )
    ):
        add("age_record")
    if any(
        term in normalized
        for term in (
            "social security card", "driver license", "driver's license", "birth certificate",
            "passport", "picture id", "photo id",
        )
    ):
        add("identity_document")
    if any(
        term in normalized
        for term in (
            "itin letter", "individual taxpayer identification number",
            "certificate of citizenship", "naturalization certificate",
            "consular report of birth", "permanent resident card",
            "employment authorization", "form i-94", "form i-551",
        )
    ):
        add("citizenship_immigration_document")
    if any(
        term in normalized
        for term in (
            "disability award", "permanently disabled", "permanent disability",
            "physician's statement of permanent disability",
        )
    ):
        add("disability_record")
    if any(
        term in normalized
        for term in (
            "business records",
            "business ledger",
            "gross receipts",
            "bank statement",
            "cash register receipts",
            "cash register receipt",
            "deposit slips",
            "deposit slip",
            "canceled checks",
            "cancelled checks",
            "credit card sales slips",
            "credit card sales slip",
            "business expenses",
        )
    ):
        add("business_income_record")
    if "death certificate" in normalized:
        add("death_certificate")
    if any(
        term in normalized
        for term in (
            "employer statement", "employer letter", "employer verification",
            "date and location worksheet", "work location worksheet",
        )
    ):
        add("employer_work_location_record")
    if any(
        term in normalized
        for term in (
            "community service hours", "volunteer hours", "timesheet",
            "time sheet", "work hours", "employment hours", "job training",
        )
    ):
        add("community_engagement_record")
    if any(
        term in normalized
        for term in ("school enrollment", "student enrollment", "training program enrollment")
    ):
        add("school_enrollment_record")
    if any(
        term in normalized
        for term in (
            "form w-2", "w-2", "form 1099", "1099-", "irs", "tax return",
            "form 1040", "pa-40", "schedule c", "schedule e", "schedule d",
        )
    ):
        add("tax_document")
    if not document_types:
        return ["unknown"]
    return document_types


def _parse_money_cents(value: str) -> int | None:
    try:
        amount = Decimal(value.replace(",", "").replace("$", "")).quantize(Decimal("0.01"))
    except InvalidOperation:
        return None
    if amount < 0 or amount > Decimal("100000000"):
        return None
    return int(amount * 100)


def _extract_pay_candidate(text: str, document_type: str) -> PayCandidate:
    if document_type != "paystub":
        return PayCandidate()
    match = re.search(
        r"\bgross\s+(?:pay|earnings|wages)\b[^\d$]{0,50}\$?\s*([\d,]+(?:\.\d{1,2})?)",
        text,
        flags=re.IGNORECASE,
    )
    gross_pay = _parse_money_cents(match.group(1)) if match else None
    normalized = text.lower().replace("-", "")
    frequencies: tuple[
        tuple[Literal["weekly", "biweekly", "semimonthly", "monthly"], str], ...
    ] = (
        ("weekly", r"\bweekly\b|\bper week\b"),
        ("biweekly", r"\bbiweekly\b|\bevery two weeks\b|\bevery other week\b"),
        ("semimonthly", r"\bsemimonthly\b|\btwice a month\b"),
        ("monthly", r"\bmonthly\b|\bper month\b"),
    )
    frequency = next(
        (name for name, pattern in frequencies if re.search(pattern, normalized)),
        None,
    )
    return PayCandidate(gross_pay_cents=gross_pay, pay_frequency=frequency)


def extract_document(
    raw_bytes: bytes, content_type: str
) -> tuple[str, str, PayCandidate, str, list[str]]:
    """Extract text in memory; never write the upload or OCR output to disk."""
    if not raw_bytes or len(raw_bytes) > MAX_DOCUMENT_BYTES:
        raise ValueError(f"Documents must be between 1 byte and {MAX_DOCUMENT_BYTES} bytes.")
    if raw_bytes.startswith(b"%PDF-"):
        try:
            text = _pdf_text(raw_bytes)
            method = "pdf_text"
        except ValueError:
            raise
        except Exception as exc:
            raise ValueError("The PDF could not be read.") from exc
        if len(text.strip()) < 40:
            try:
                text = _ocr_pdf(raw_bytes)
                method = "local_ocr"
            except (RuntimeError, ValueError):
                raise
            except Exception as exc:
                raise ValueError("The scanned PDF could not be processed locally.") from exc
    elif raw_bytes.startswith((b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff", b"II*\x00", b"MM\x00*")):
        if content_type not in {"image/png", "image/jpeg", "image/tiff"}:
            raise ValueError("The declared image type does not match an accepted image.")
        try:
            image = Image.open(io.BytesIO(raw_bytes))
            image.verify()
            image = Image.open(io.BytesIO(raw_bytes))
            if image.width * image.height > 30_000_000:
                raise ValueError("Images may not exceed 30 megapixels.")
            text = _ocr_image(image)
            image.close()
            method = "local_ocr"
        except (UnidentifiedImageError, OSError) as exc:
            raise ValueError("The image could not be read.") from exc
    else:
        raise ValueError("Only PDF, PNG, JPEG, or TIFF documents are accepted.")

    clean_text = _redact_sensitive_patterns(text)[:MAX_EXTRACTED_CHARACTERS]
    document_types = _classify_document_types(clean_text)
    document_type = _classify_document(clean_text)
    return (
        document_type,
        clean_text,
        _extract_pay_candidate(clean_text, document_type),
        method,
        document_types,
    )


def assess_extraction_quality(text: str) -> DocumentExtractionQuality:
    """Reports text volume without treating OCR length as proof of document quality."""
    character_count = len(text.strip())
    if character_count == 0:
        return DocumentExtractionQuality(
            status="NO_TEXT",
            character_count=0,
            guidance="No text was recognized. Try a clearer image or check the document manually.",
        )
    if character_count < 40:
        return DocumentExtractionQuality(
            status="LIMITED_TEXT",
            character_count=character_count,
            guidance=(
                "Only a small amount of text was recognized. This can happen with short "
                "documents; check the original before relying on the scan."
            ),
        )
    return DocumentExtractionQuality(
        status="TEXT_FOUND",
        character_count=character_count,
        guidance="Text was recognized. Check the original because OCR can misread content.",
    )


def add_document(
    session: ActiveStaffSession,
    uploaded_by_subject: str,
    document_type: str,
    extracted_text: str,
    pay_candidate: PayCandidate,
    extraction_method: str,
    document_types: list[str] | None = None,
    verification_context: DocumentVerificationContext | None = None,
    evidence_scope: EvidenceScope | None = None,
) -> DocumentReviewRecord:
    with session.lock:
        if len(session.documents) >= MAX_SESSION_DOCUMENTS:
            raise ValueError(
                f"This session reached its limit of {MAX_SESSION_DOCUMENTS} documents. "
                "End it before starting another."
            )
        record = DocumentReviewRecord(
            document_id=uuid4().hex,
            uploaded_by_subject=uploaded_by_subject,
            evidence_scope=evidence_scope,
            document_type=document_type,
            document_types=document_types or [document_type],
            extraction_method=extraction_method,
            extracted_text=extracted_text,
            extraction_quality=assess_extraction_quality(
                extracted_text
            ).model_dump(),
            pay_candidate=pay_candidate,
            candidate_fields=(
                {"gross_pay_cents": pay_candidate.gross_pay_cents}
                if pay_candidate.gross_pay_cents is not None else {}
            ),
            verification_context=verification_context,
            state="needs_worker_confirmation",
            uploaded_at=datetime.now(UTC),
        )
        session.documents[record.document_id] = record
        refresh_document_conflicts(session)
        return record


def create_intake(
    session: ActiveStaffSession,
    subject: str,
) -> StaffIntakeSummary:
    with session.lock:
        if len(session.intakes) >= 25:
            raise ValueError("This session reached its limit of 25 intake groups.")
        intake_id = uuid4().hex
        intake = ActiveStaffIntake(
            intake_id=intake_id,
            label=f"Intake {len(session.intakes) + 1}",
            created_by_subject=subject,
            created_at=datetime.now(UTC),
        )
        session.intakes[intake_id] = intake
        return StaffIntakeSummary(
            intake_id=intake.intake_id,
            label=intake.label,
            created_at=intake.created_at,
        )


def visible_intakes(
    session: ActiveStaffSession,
    principal: StaffPrincipal,
) -> list[StaffIntakeSummary]:
    with session.lock:
        intakes = list(session.intakes.values())
    if principal.role == "caseworker":
        intakes = [
            intake for intake in intakes
            if intake.created_by_subject == principal.subject
        ]
    elif principal.role not in {"owner", "supervisor"}:
        return []
    return [
        StaffIntakeSummary(
            intake_id=intake.intake_id,
            label=intake.label,
            created_at=intake.created_at,
        )
        for intake in sorted(intakes, key=lambda item: item.created_at)
    ]


def require_intake_owner(
    session: ActiveStaffSession,
    intake_id: str,
    principal: StaffPrincipal,
) -> None:
    with session.lock:
        intake = session.intakes.get(intake_id)
    if intake is None:
        raise KeyError("The intake group was not found in this active session.")
    if principal.role not in {"owner", "supervisor"} and (
        principal.role != "caseworker"
        or intake.created_by_subject != principal.subject
    ):
        raise PermissionError("This intake group belongs to another staff member.")


def refresh_document_conflicts(session: ActiveStaffSession) -> None:
    """Rebuild exact-scope candidate mismatches from transient session documents."""
    with session.lock:
        candidates = [
            EvidenceCandidate.model_validate({
                "document_id": record.document_id,
                "document_type": record.document_type,
                "evidence_scope": record.evidence_scope,
                "candidate_fields": {
                    key: value for key, value in record.candidate_fields.items()
                    if key != "pay_frequency"
                },
                "pay_frequency": record.pay_candidate.pay_frequency,
            })
            for record in session.documents.values()
            if record.evidence_scope is not None
        ]
        comparison = compare_document_candidates(candidates, staff=True)
        conflicts_by_document: dict[str, list[DocumentFactConflict]] = {
            document_id: [] for document_id in session.documents
        }
        for conflict in comparison.conflicts:
            for source in conflict.sources:
                conflicts_by_document[source.document_id].append(conflict)

        for document_id, record in session.documents.items():
            record.conflicts = conflicts_by_document[document_id]
            related = [
                item.model_dump(mode="json") for item in candidates
                if record.evidence_scope is not None
                and item.evidence_scope == record.evidence_scope
            ]
            revision = hashlib.sha256(
                json.dumps(related, sort_keys=True, separators=(",", ":")).encode()
            ).hexdigest()
            changed = record.evidence_revision != revision
            record.evidence_revision = revision
            if changed:
                record.conflict_reviewed_revision = None
                record.conflict_review_reason = None
                if record.review_decision == "accepted":
                    record.review_decision = None
                    record.reviewer_subject = None
                    record.corrective_action = None
                    record.state = "needs_worker_confirmation"
            record.conflict_status = (
                (
                    "CONFLICT_REVIEWED_BY_STAFF"
                    if record.conflict_reviewed_revision == revision
                    else "CONFLICT_REQUIRES_STAFF_REVIEW"
                )
                if record.conflicts
                else "NO_CONFLICT"
            )
            if changed or (
                record.conflicts and record.conflict_reviewed_revision != revision
            ):
                record.worker_confirmed_by = None
                record.confirmed_pay = None
                record.pay_conversion = None
                record.evaluation = None
                if not record.sampled_for_review and record.review_decision is None:
                    record.state = "needs_worker_confirmation"


def visible_documents(
    session: ActiveStaffSession,
    principal: StaffPrincipal,
) -> list[DocumentReviewRecord]:
    with session.lock:
        refresh_document_conflicts(session)
        records = [item.model_copy(deep=True) for item in session.documents.values()]
    if principal.role == "reviewer":
        visible = [
            item
            for item in records
            if item.sampled_for_review
            and (item.assigned_reviewer is None or item.assigned_reviewer == principal.subject)
        ]
    elif principal.role == "caseworker":
        visible = [item for item in records if item.uploaded_by_subject == principal.subject]
    elif principal.role in {"owner", "supervisor"}:
        visible = records
    else:
        raise PermissionError("This role cannot view staff documents.")
    visible_ids = {record.document_id for record in visible}
    for record in visible:
        for conflict in record.conflicts:
            original_count = len(conflict.sources)
            conflict.sources = [
                source for source in conflict.sources if source.document_id in visible_ids
            ]
            conflict.restricted_source_count = original_count - len(conflict.sources)
    return visible


def require_document_owner(
    record: DocumentReviewRecord,
    principal: StaffPrincipal,
) -> None:
    if principal.role not in {"owner", "supervisor"} and (
        principal.role != "caseworker" or record.uploaded_by_subject != principal.subject
    ):
        raise PermissionError(
            "Only the uploading caseworker, a supervisor, or the Owner may change this document."
        )


def get_document(session: ActiveStaffSession, document_id: str) -> DocumentReviewRecord:
    with session.lock:
        record = session.documents.get(document_id)
        if record is None:
            raise KeyError("Document was not found in this active session.")
        return record
