from __future__ import annotations

import base64
import hashlib
import html
import io
import json
import os
import re
from datetime import date
from typing import Any, Literal, Protocol

from policy_system.check_documents.document_models import (
    FTI_FORM_TYPES,
    BoundingBox2D,
    DeficiencyCureNotice,
    FieldDisposition,
    GroundedExtractedField,
    PreClassifiedDocument,
    ZeroOcrQualityReport,
)
from policy_system.decide_eligibility.verification.prover_models import DocumentSufficiencyProof
from policy_system.settings import PolicySystemSettings, load_settings
from policy_system.work_a_case.notices.generator import lint_notice_text


def build_vlm_grounded_response_schema(target_fields: list[str] | None = None) -> dict[str, Any]:
    """
    Builds constrained JSON Schema (`response_schema`) for Gemini 2.5 Flash / Claude Sonnet 5.5
    requiring normalized 0..1000 `[ymin, xmin, ymax, xmax]` per-field coordinates with zero OCR.
    """
    req_fields = list(target_fields or ["applicant_full_name", "document_effective_date", "gross_pay_cents"])
    return {
        "type": "OBJECT",
        "required": ["document_type", "confidence_bps", "grounded_fields"],
        "properties": {
            "document_type": {"type": "STRING"},
            "confidence_bps": {"type": "INTEGER", "minimum": 0, "maximum": 10000},
            "requested_target_fields": {"type": "ARRAY", "items": {"type": "STRING"}, "default": req_fields},
            "grounded_fields": {
                "type": "ARRAY",
                "items": {
                    "type": "OBJECT",
                    "required": ["field_name", "raw_display_text", "confidence_bps", "box_2d"],
                    "properties": {
                        "field_name": {"type": "STRING", "enum": req_fields},
                        "raw_display_text": {"type": "STRING"},
                        "normalized_int_or_iso": {"type": "STRING"},
                        "confidence_bps": {"type": "INTEGER", "minimum": 0, "maximum": 10000},
                        "box_2d": {
                            "type": "ARRAY",
                            "description": "[ymin, xmin, ymax, xmax] integers normalized 0..1000",
                            "minItems": 4,
                            "maxItems": 4,
                            "items": {"type": "INTEGER", "minimum": 0, "maximum": 1000},
                        },
                    },
                },
            },
        },
    }


def synthesize_default_grounded_fields(
    doc: PreClassifiedDocument,
    sufficiency: DocumentSufficiencyProof,
) -> list[GroundedExtractedField]:
    """
    Populates or enriches per-field `box_2d` `[ymin, xmin, ymax, xmax]` (`0..1000`) coordinates
    and links each field box directly to the unified CP-SAT solver verdict and rule IDs.
    """
    f_verdicts = sufficiency.field_verdict_map
    unsat_set = list(sufficiency.unsat_core)
    accepted_list = list(sufficiency.accepted_citations)

    if doc.grounded_fields:
        enriched: list[GroundedExtractedField] = []
        for gf in doc.grounded_fields:
            raw_txt = gf.raw_display_text
            if "tin" in gf.field_name or "ssn" in gf.field_name:
                _, raw_txt = mask_tin_to_last4(raw_txt)
            mapped_status: Literal["SAT", "UNSAT", "NEEDS_REVIEW"] = f_verdicts.get(
                gf.field_name,
                "NEEDS_REVIEW"
                if gf.confidence_bps < 7000 or not doc.human_confirmed
                else sufficiency.overall_verdict,
            )
            if gf.confidence_bps < 4000:
                mapped_status = "UNSAT"
            elif gf.confidence_bps < 7000 and mapped_status == "SAT":
                mapped_status = "NEEDS_REVIEW"
            enriched.append(
                GroundedExtractedField(
                    field_name=gf.field_name,
                    raw_display_text=raw_txt,
                    normalized_int_or_iso=gf.normalized_int_or_iso,
                    confidence_bps=gf.confidence_bps,
                    box_2d=gf.box_2d,
                    verdict_status=mapped_status,
                    linked_rule_ids=gf.linked_rule_ids or (unsat_set if mapped_status == "UNSAT" else accepted_list[:2]),
                    disposition="CONFIRMED" if doc.human_confirmed else gf.disposition,
                )
            )
        return enriched

    # Synthesize canonical spatial regions (normalized 0..1000) for pre-classified / scenario runs
    items: list[GroundedExtractedField] = []
    disp: FieldDisposition = "CONFIRMED" if doc.human_confirmed else "UNREVIEWED"

    def _status_for(fname: str) -> Literal["SAT", "UNSAT", "NEEDS_REVIEW"]:
        if doc.confidence_bps < 4000:
            return "UNSAT"
        st = f_verdicts.get(fname, sufficiency.overall_verdict)
        if (doc.confidence_bps < 7000 or not doc.human_confirmed) and st == "SAT":
            return "NEEDS_REVIEW"
        return st

    items.append(
        GroundedExtractedField(
            field_name="applicant_name",
            raw_display_text="Applicant Primary Record" if doc.has_applicant_name else "MISSING",
            normalized_int_or_iso=1 if doc.has_applicant_name else 0,
            confidence_bps=doc.confidence_bps,
            box_2d=BoundingBox2D(page_number=1, ymin=85, xmin=70, ymax=155, xmax=540),
            verdict_status=_status_for("applicant_name"),
            linked_rule_ids=unsat_set if _status_for("applicant_name") == "UNSAT" else accepted_list[:1],
            disposition=disp,
        )
    )
    if doc.document_effective_date is not None:
        st_eff = _status_for("document_effective_date")
        items.append(
            GroundedExtractedField(
                field_name="document_effective_date",
                raw_display_text=doc.document_effective_date.isoformat(),
                normalized_int_or_iso=doc.document_effective_date.isoformat(),
                confidence_bps=doc.confidence_bps,
                box_2d=BoundingBox2D(page_number=1, ymin=85, xmin=580, ymax=155, xmax=920),
                verdict_status=st_eff,
                linked_rule_ids=unsat_set if st_eff == "UNSAT" else accepted_list[:1],
                disposition=disp,
            )
        )
    if doc.expiration_date is not None:
        st_exp = _status_for("expiration_date")
        items.append(
            GroundedExtractedField(
                field_name="expiration_date",
                raw_display_text=doc.expiration_date.isoformat(),
                normalized_int_or_iso=doc.expiration_date.isoformat(),
                confidence_bps=doc.confidence_bps,
                box_2d=BoundingBox2D(page_number=1, ymin=180, xmin=580, ymax=250, xmax=920),
                verdict_status=st_exp,
                linked_rule_ids=unsat_set if st_exp == "UNSAT" else accepted_list[:1],
                disposition=disp,
            )
        )
    if doc.gross_pay_cents is not None:
        st_gp = _status_for("reported_monthly_income_cents")
        items.append(
            GroundedExtractedField(
                field_name="gross_pay_cents",
                raw_display_text=f"${doc.gross_pay_cents / 100:,.2f} ({doc.pay_frequency})",
                normalized_int_or_iso=doc.gross_pay_cents,
                confidence_bps=doc.confidence_bps,
                box_2d=BoundingBox2D(page_number=1, ymin=310, xmin=70, ymax=400, xmax=520),
                verdict_status=st_gp,
                linked_rule_ids=unsat_set if st_gp == "UNSAT" else accepted_list[:1],
                disposition=disp,
            )
        )
    if doc.verified_monthly_hours is not None:
        st_hr = _status_for("verified_monthly_hours")
        items.append(
            GroundedExtractedField(
                field_name="verified_monthly_hours",
                raw_display_text=f"{doc.verified_monthly_hours} hrs/mo",
                normalized_int_or_iso=doc.verified_monthly_hours,
                confidence_bps=doc.confidence_bps,
                box_2d=BoundingBox2D(page_number=1, ymin=430, xmin=70, ymax=515, xmax=490),
                verdict_status=st_hr,
                linked_rule_ids=unsat_set if st_hr == "UNSAT" else accepted_list[:1],
                disposition=disp,
            )
        )
    if doc.document_type in FTI_FORM_TYPES:
        _, masked_disp = mask_tin_to_last4(doc.tin_or_last4)
        items.append(
            GroundedExtractedField(
                field_name="masked_tin_last4",
                raw_display_text=masked_disp,
                normalized_int_or_iso=masked_disp,
                confidence_bps=doc.confidence_bps,
                box_2d=BoundingBox2D(page_number=1, ymin=190, xmin=70, ymax=260, xmax=430),
                verdict_status=_status_for("masked_tin_last4"),
                linked_rule_ids=accepted_list[:1],
                disposition=disp,
            )
        )
        if doc.w2_box1_wages_cents > 0:
            items.append(
                GroundedExtractedField(
                    field_name="w2_box1_wages_cents",
                    raw_display_text=f"${doc.w2_box1_wages_cents / 100:,.2f}",
                    normalized_int_or_iso=doc.w2_box1_wages_cents,
                    confidence_bps=doc.confidence_bps,
                    box_2d=BoundingBox2D(page_number=1, ymin=310, xmin=500, ymax=395, xmax=910),
                    verdict_status=sufficiency.overall_verdict,
                    linked_rule_ids=accepted_list[:1],
                    disposition=disp,
                )
            )
        if doc.w2_box19_local_tax_cents > 0:
            items.append(
                GroundedExtractedField(
                    field_name="w2_box19_local_tax_cents",
                    raw_display_text=f"${doc.w2_box19_local_tax_cents / 100:,.2f} ({doc.w2_box20_locality or 'PHL'})",
                    normalized_int_or_iso=doc.w2_box19_local_tax_cents,
                    confidence_bps=doc.confidence_bps,
                    box_2d=BoundingBox2D(page_number=1, ymin=680, xmin=500, ymax=775, xmax=920),
                    verdict_status=sufficiency.overall_verdict,
                    linked_rule_ids=accepted_list[:1],
                    disposition=disp,
                )
            )
    return items


def render_document_overlay_svg(
    grounded_fields: list[GroundedExtractedField],
    *,
    record_id: str,
    document_type: str,
) -> str:
    """
    Renders a zero-JS server-side `<svg viewBox="0 0 1000 1000">` overlay stage mapping normalized
    `0..1000` `[ymin, xmin, ymax, xmax]` field boxes to emerald (SAT), amber dashed (NEEDS_REVIEW),
    or crimson (UNSAT) statutory bounding rectangles.
    """
    palette = {
        "SAT": ("#0b5d38", "rgba(11, 93, 56, 0.11)", ""),
        "NEEDS_REVIEW": ("#b25e00", "rgba(178, 94, 0, 0.14)", ' stroke-dasharray="12,7"'),
        "UNSAT": ("#b42318", "rgba(180, 35, 24, 0.15)", ""),
    }
    esc_doc = html.escape(document_type.upper())
    rects: list[str] = [
        '<svg viewBox="0 0 1000 1000" preserveAspectRatio="none" '
        'role="img" aria-label="Zero-OCR Spatial Grounding Overlay" '
        'style="width:100%; height:auto; aspect-ratio:1/1.15; border:1px solid #cbd5e1; border-radius:6px; background:#f8fafc;">',
        '<rect x="20" y="20" width="960" height="960" rx="8" fill="#ffffff" stroke="#cbd5e1" stroke-width="3" />',
        f'<text x="50" y="58" font-size="24" font-family="monospace" fill="#334155" font-weight="700">{esc_doc} | VIEWPORT 0..1000</text>',
    ]
    for idx, gf in enumerate(grounded_fields, start=1):
        if gf.box_2d is None:
            continue
        b = gf.box_2d
        w = b.xmax - b.xmin
        h = b.ymax - b.ymin
        stroke, fill, dash = palette.get(gf.verdict_status, palette["NEEDS_REVIEW"])
        fid = html.escape(f"bbox-{record_id}-{gf.field_name}")
        lbl = html.escape(f"#{idx} {gf.field_name}: {gf.raw_display_text} ({gf.confidence_bps / 100:.0f}%)")
        rects.append(
            f'<g id="{fid}">'
            f'<rect x="{b.xmin}" y="{b.ymin}" width="{w}" height="{h}" '
            f'fill="{fill}" stroke="{stroke}" stroke-width="5"{dash} rx="4" />'
            f'<text x="{b.xmin + 10}" y="{min(985, b.ymin + 30)}" font-size="21" '
            f'font-family="monospace" font-weight="700" fill="{stroke}">{lbl}</text>'
            f"</g>"
        )
    rects.append("</svg>")
    return "\n".join(rects)


class MultimodalExtractorProtocol(Protocol):
    def extract_candidate(
        self,
        raw_bytes: bytes,
        mime_type: str,
        hint_document_type: str | None = None,
        target_fields: list[str] | None = None,
    ) -> dict[str, Any]: ...


class NativeZeroOcrMultimodalAdapter:
    """
    Passes raw `application/pdf` or `image/*` bytes directly to `claude-sonnet-5-5` or
    `gemini-2.5-flash` with constrained `response_schema` requesting `box_2d: [ymin, xmin, ymax, xmax]`
    (`0..1000`) and per-field confidence with zero OCR and zero PDF-to-image rasterization.
    """

    def __init__(self, settings: PolicySystemSettings | None = None) -> None:
        self._settings = settings or load_settings()

    @property
    def configured_provider(self) -> str | None:
        if os.environ.get("ANTHROPIC_API_KEY", "").strip():
            return f"anthropic:{self._settings.default_claude_model}"
        if os.environ.get("GEMINI_API_KEY", "").strip():
            return f"gemini:{self._settings.default_gemini_model}"
        return None

    def extract_candidate(
        self,
        raw_bytes: bytes,
        mime_type: str,
        hint_document_type: str | None = None,
        target_fields: list[str] | None = None,
    ) -> dict[str, Any]:
        b64 = base64.b64encode(raw_bytes).decode("ascii")
        schema = build_vlm_grounded_response_schema(target_fields)
        fields_csv = ", ".join(target_fields or ["applicant_full_name", "document_effective_date", "gross_pay_cents"])
        prompt = (
            f"Extract ONLY the PercepLog target fields [{fields_csv}] as strict JSON matching the schema. "
            "Include normalized 0..1000 box_2d [ymin, xmin, ymax, xmax] and confidence_bps (0..10000) per field."
        )
        anth_key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
        if anth_key:
            import httpx

            block_type = "document" if mime_type == "application/pdf" else "image"
            resp = httpx.post(
                "https://api.anthropic.com/v1/messages",
                headers={
                    "x-api-key": anth_key,
                    "anthropic-version": "2023-06-01",
                    "content-type": "application/json",
                },
                json={
                    "model": self._settings.default_claude_model,
                    "max_tokens": 1024,
                    "messages": [
                        {
                            "role": "user",
                            "content": [
                                {
                                    "type": block_type,
                                    "source": {
                                        "type": "base64",
                                        "media_type": mime_type,
                                        "data": b64,
                                    },
                                },
                                {"type": "text", "text": prompt},
                            ],
                        }
                    ],
                },
                timeout=30.0,
            )
            resp.raise_for_status()
            data = resp.json()
            text_out = "".join(
                c.get("text", "") for c in data.get("content", []) if c.get("type") == "text"
            )
            return dict(json.loads(text_out))

        gem_key = os.environ.get("GEMINI_API_KEY", "").strip()
        if gem_key:
            import httpx

            model = self._settings.default_gemini_model
            resp = httpx.post(
                f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                params={"key": gem_key},
                json={
                    "contents": [
                        {
                            "parts": [
                                {"inlineData": {"mimeType": mime_type, "data": b64}},
                                {"text": prompt},
                            ]
                        }
                    ],
                    "generationConfig": {
                        "responseMimeType": "application/json",
                        "responseSchema": schema,
                    },
                },
                timeout=30.0,
            )
            resp.raise_for_status()
            gdata = resp.json()
            cand_text = (
                gdata["candidates"][0]["content"]["parts"][0]["text"]
                .strip()
                .removeprefix("```json")
                .removesuffix("```")
                .strip()
            )
            return dict(json.loads(cand_text))

        raise RuntimeError(
            "No external AI provider is configured for multimodal document extraction."
        )


def mask_tin_to_last4(raw_tin: str) -> tuple[str, str]:
    digits = re.sub(r"[^0-9]", "", raw_tin or "")
    if len(digits) < 4:
        return "", "MISSING"
    last4 = digits[-4:]
    return last4, f"XXX-XX-{last4}"


def inspect_upload_bytes_zero_ocr(
    raw_bytes: bytes,
    mime_type: str,
) -> ZeroOcrQualityReport:
    digest = hashlib.sha256(raw_bytes).hexdigest()
    size = len(raw_bytes)
    issues: list[str] = []

    if size == 0:
        return ZeroOcrQualityReport(
            passed=False,
            mime_type=mime_type,
            byte_length=0,
            sha256_digest=digest,
            issues=["Uploaded file is empty (0 bytes)."],
            resident_feedback="This file is empty. Please pick a clear PDF or photo and upload again.",
        )

    if mime_type == "application/pdf":
        if not raw_bytes.startswith(b"%PDF-"):
            issues.append("File header does not match a valid PDF document.")
            return ZeroOcrQualityReport(
                passed=False,
                mime_type=mime_type,
                byte_length=size,
                sha256_digest=digest,
                issues=issues,
                resident_feedback="This PDF file could not be opened. Please upload a valid PDF or photo.",
            )
        from pypdf import PdfReader

        try:
            reader = PdfReader(io.BytesIO(raw_bytes))
            if reader.is_encrypted:
                issues.append("PDF is password-encrypted and cannot be inspected.")
            page_cnt = len(reader.pages) if not reader.is_encrypted else 0
            if page_cnt < 1 and not reader.is_encrypted:
                issues.append("PDF contains zero pages.")
        except Exception:
            page_cnt = 0
            issues.append("PDF byte stream is truncated or corrupted.")

        ok = len(issues) == 0
        return ZeroOcrQualityReport(
            passed=ok,
            mime_type=mime_type,
            byte_length=size,
            sha256_digest=digest,
            page_count=page_cnt,
            issues=issues,
            resident_feedback=(
                f"PDF passed quality check ({page_cnt} page{'s' if page_cnt != 1 else ''})."
                if ok
                else "We could not open this PDF. Please unlock or re-save the file and upload again."
            ),
        )

    if mime_type in {"image/png", "image/jpeg", "image/webp"}:
        from PIL import Image

        try:
            with Image.open(io.BytesIO(raw_bytes)) as img:
                width, height = img.size
                gray = img.convert("L")
                thumb = gray.resize((min(120, max(8, width)), min(120, max(8, height))))
                flattened = getattr(thumb, "get_flattened_data", None)
                px = list(flattened() if flattened is not None else thumb.getdata())
                w_t, h_t = thumb.size
        except (OSError, ValueError, Image.DecompressionBombError):
            return ZeroOcrQualityReport(
                passed=False,
                mime_type=mime_type,
                byte_length=size,
                sha256_digest=digest,
                issues=["Image file could not be decoded."],
                resident_feedback="We could not open this photo. Please take a new photo in JPG or PNG format.",
            )

        min_lum = min(px) if px else 0
        max_lum = max(px) if px else 0
        contrast = max_lum - min_lum

        grad_sum = 0.0
        grad_cnt = 0
        for r in range(h_t - 1):
            row_off = r * w_t
            for c in range(w_t - 1):
                idx = row_off + c
                grad_sum += abs(px[idx] - px[idx + 1]) + abs(px[idx] - px[idx + w_t])
                grad_cnt += 2
        sharpness = round(grad_sum / max(1, grad_cnt), 2)

        if width < 320 or height < 240:
            issues.append(
                f"Photo resolution ({width}x{height}px) is too small to read form numbers clearly."
            )
        if contrast < 25:
            issues.append(
                f"Photo contrast span ({contrast}/255) is too low (blank, washed-out glare, or dark frame)."
            )
        if sharpness < 2.0:
            issues.append(
                f"Photo sharpness score ({sharpness}) indicates camera blur or out-of-focus text."
            )

        ok = len(issues) == 0
        return ZeroOcrQualityReport(
            passed=ok,
            mime_type=mime_type,
            byte_length=size,
            sha256_digest=digest,
            width_px=width,
            height_px=height,
            sharpness_score=sharpness,
            contrast_span=contrast,
            issues=issues,
            resident_feedback=(
                f"Photo passed legibility check ({width}x{height}px, sharpness {sharpness})."
                if ok
                else "This photo looks blurry, dark, or too small. Hold your phone steady in bright light and include all four corners."
            ),
        )

    if mime_type == "application/json":
        return ZeroOcrQualityReport(
            passed=True,
            mime_type=mime_type,
            byte_length=size,
            sha256_digest=digest,
            resident_feedback="Structured pre-classified document payload verified.",
        )

    return ZeroOcrQualityReport(
        passed=False,
        mime_type=mime_type,
        byte_length=size,
        sha256_digest=digest,
        issues=[f"Unsupported MIME type '{mime_type}'."],
        resident_feedback="Please upload a PDF or a clear JPG, PNG, or WebP photo.",
    )


def _build_cure_notice(
    jurisdiction: str,
    as_of_date: date,
    document_type: str,
    sufficiency: DocumentSufficiencyProof,
) -> DeficiencyCureNotice | None:
    if sufficiency.overall_verdict == "SAT":
        return None

    clean_doc = document_type.replace("_", " ")
    days = sufficiency.cure_window_days
    paragraphs = [
        f"We checked your {clean_doc} on {as_of_date.isoformat()}.",
    ]
    es_paras = [
        f"Revisamos su archivo ({clean_doc}) el {as_of_date.isoformat()}.",
    ]
    recourse_by_var = {a.variable_name: a for a in sufficiency.abductive_recourse}

    if sufficiency.gate_code == "DOC-010":
        paragraphs.append(
            "Your file was hard to read or incomplete. Please take a clear photo in good light."
        )
        es_paras.append(
            "No pudimos leer bien su archivo o faltan datos. Tome una foto clara con buena luz."
        )
    elif sufficiency.overall_verdict == "NEEDS_REVIEW":
        paragraphs.append(
            "A worker will check your file to confirm the numbers before changing your case."
        )
        es_paras.append(
            "Una persona revisar\u00e1 su archivo para confirmar los datos antes de cambiar su caso."
        )
    elif "verified_monthly_hours" in recourse_by_var:
        act = recourse_by_var["verified_monthly_hours"]
        paragraphs.append(
            f"Your work log shows {act.current_value} hours. Send proof for {act.signed_delta} more hours to reach {act.target_value} hours, or send an exemption note."
        )
        es_paras.append(
            f"Su registro muestra {act.current_value} horas. Env\u00ede prueba de {act.signed_delta} horas m\u00e1s para llegar a {act.target_value} horas, o una nota de exenci\u00f3n."
        )
    elif "document_age_days" in recourse_by_var:
        act = recourse_by_var["document_age_days"]
        paragraphs.append(
            f"The date on your pay proof is {act.current_value} days old. Please send a pay stub from the last {act.target_value} days or a boss letter."
        )
        es_paras.append(
            f"La fecha de su prueba de pago tiene {act.current_value} d\u00edas. Env\u00ede un tal\u00f3n de los \u00faltimos {act.target_value} d\u00edas o una carta del jefe."
        )
    elif document_type == "pr_birth_certificate":
        paragraphs.append(
            "Puerto Rico birth records must have an issue date on or after 2010-07-01."
        )
        es_paras.append(
            "Las actas de nacimiento de Puerto Rico deben tener fecha del 2010-07-01 o despu\u00e9s."
        )
    elif any("vita_photo_id_unexpired" in r for r in sufficiency.unsat_core):
        snap_v = sufficiency.per_program_verdicts.get("SNAP")
        snap_ok = snap_v is not None and snap_v.status == "SAT"
        if snap_ok:
            paragraphs.append(
                "Your ID works for food help, but free tax prep needs a photo ID that is not past its end date."
            )
            es_paras.append(
                "Su tarjeta sirve para ayuda de alimentos, pero los impuestos gratis piden una foto vigente."
            )
        else:
            paragraphs.append(
                "Free tax prep needs a photo ID that is not past its end date."
            )
            es_paras.append(
                "Los impuestos gratis piden una foto con fecha vigente."
            )
    else:
        paragraphs.append(
            "Your file is missing a required date, name, or number for this program."
        )
        es_paras.append(
            "A su archivo le falta una fecha, un nombre o un n\u00famero para este programa."
        )

    if sufficiency.overall_verdict == "NEEDS_REVIEW":
        paragraphs.append(
            f"You do not need to send a new file right now. If we need more proof after review, you will have at least {days} days to send it."
        )
        es_paras.append(
            f"No tiene que enviar otro archivo ahora. Si falta m\u00e1s prueba tras la revisi\u00f3n, tendr\u00e1 al menos {days} d\u00edas."
        )
    else:
        paragraphs.append(
            f"You have at least {days} days from today to send new proof. Call us if you need help getting it."
        )
        es_paras.append(
            f"Tiene al menos {days} d\u00edas desde hoy para enviar nueva prueba. Ll\u00e1menos si necesita ayuda."
        )

    lint_rep = lint_notice_text(paragraphs, language="en", jurisdiction=jurisdiction)
    if not lint_rep.passed:
        raise ValueError(
            "DeficiencyCureNotice failed Glossary v4 lint gate: "
            + "; ".join(f"{i.rule_id}:{i.message}" for i in lint_rep.issues)
        )

    es_head = (
        f"Revisi\u00f3n en fila para su archivo ({as_of_date.isoformat()})."
        if sufficiency.overall_verdict == "NEEDS_REVIEW"
        else f"Env\u00ede nueva prueba dentro de {days} d\u00edas."
    )
    es_lint = lint_notice_text(
        es_paras,
        language="es",
        jurisdiction=jurisdiction,
        reference_source_text=" ".join(paragraphs),
    )
    if not es_lint.passed:
        raise ValueError(
            "DeficiencyCureNotice Spanish text failed Glossary v4 lint gate: "
            + "; ".join(f"{i.rule_id}:{i.message}" for i in es_lint.issues)
        )

    cite_set = (
        set(sufficiency.accepted_citations)
        | {sufficiency.cure_citation}
        | {a.citation for a in sufficiency.abductive_recourse}
    )
    if "SNAP" in sufficiency.per_program_verdicts and jurisdiction != "pr":
        cite_set.update({"7 CFR sec. 273.2(c)(5)", "7 CFR sec. 272.4(b)"})
    if "Medicaid" in sufficiency.per_program_verdicts or "CHIP" in sufficiency.per_program_verdicts:
        cite_set.add("42 CFR sec. 435.905(b)")
    cites = sorted(cite_set)
    return DeficiencyCureNotice(
        jurisdiction=jurisdiction,
        as_of_date=as_of_date,
        cure_window_days=days,
        cure_citation=sufficiency.cure_citation,
        headline=(
            f"Worker review queued for your {clean_doc}."
            if sufficiency.overall_verdict == "NEEDS_REVIEW"
            else f"Please send updated {clean_doc} within {days} days."
        ),
        resident_paragraphs=paragraphs,
        spanish_headline=es_head,
        spanish_paragraphs=es_paras,
        spanish_lint_report=es_lint,
        statutory_citations=cites,
        lint_report=lint_rep,
    )


