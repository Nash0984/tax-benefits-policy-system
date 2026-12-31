"""Reads uploaded documents in memory with local tools only: pypdf, pypdfium2 and Tesseract.

Nothing is written to disk and nothing is sent to an outside service. Full tax identifiers
are redacted from the recognized text before anything else sees it.

This is GitHub main's document reader, used by the staff workspace and the public document
check. The 4.4.0 "zero OCR" reader in `policy_system.check_documents.document_extraction` is a
different path: when a key is set it sends the document bytes to an outside AI model
(Anthropic or Gemini) for field-level extraction.
"""

from __future__ import annotations

import io
import os
import re
import shutil
import subprocess
from decimal import Decimal, InvalidOperation
from typing import Literal

import pypdfium2 as pdfium
from PIL import Image, UnidentifiedImageError
from pydantic import BaseModel, Field
from pypdf import PdfReader

MAX_DOCUMENT_BYTES = 12 * 1024 * 1024
MAX_PDF_PAGES = 12
MAX_EXTRACTED_CHARACTERS = 24_000
MAX_OCR_PAGE_PIXELS = 16_000_000
MAX_OCR_TOTAL_PIXELS = 60_000_000
MAX_IMAGE_PIXELS = 30_000_000

ExtractionStatus = Literal["TEXT_FOUND", "LIMITED_TEXT", "NO_TEXT"]
PayFrequencyValue = Literal["weekly", "biweekly", "semimonthly", "monthly"]


class DocumentExtractionQuality(BaseModel):
    status: ExtractionStatus
    character_count: int = Field(ge=0)
    guidance: str


class PayCandidate(BaseModel):
    gross_pay_cents: int | None = Field(default=None, ge=0)
    pay_frequency: PayFrequencyValue | None = None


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
            # One OpenMP thread: Tesseract 5 busy-waits across threads on small pages; a
            # one-line pay stub took 17 s with the default and 0.13 s with this setting.
            env={**os.environ, "OMP_THREAD_LIMIT": "1"},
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


def classify_document(text: str) -> str:
    document_types = classify_document_types(text)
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


def classify_document_types(text: str) -> list[str]:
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
        tuple[PayFrequencyValue, str], ...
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
            if image.width * image.height > MAX_IMAGE_PIXELS:
                raise ValueError("Images may not exceed 30 megapixels.")
            text = _ocr_image(image)
            image.close()
            method = "local_ocr"
        except (UnidentifiedImageError, OSError) as exc:
            raise ValueError("The image could not be read.") from exc
    else:
        raise ValueError("Only PDF, PNG, JPEG, or TIFF documents are accepted.")

    clean_text = _redact_sensitive_patterns(text)[:MAX_EXTRACTED_CHARACTERS]
    document_types = classify_document_types(clean_text)
    document_type = classify_document(clean_text)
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



__all__ = [
    "MAX_DOCUMENT_BYTES",
    "DocumentExtractionQuality",
    "ExtractionStatus",
    "PayCandidate",
    "assess_extraction_quality",
    "classify_document",
    "classify_document_types",
    "extract_document",
]
