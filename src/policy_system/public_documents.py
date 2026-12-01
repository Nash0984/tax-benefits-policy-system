"""Transient public document extraction; separate from protected staff records."""

from __future__ import annotations

import asyncio
from threading import BoundedSemaphore

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel

from policy_system.document_intelligence import (
    MAX_DOCUMENT_BYTES,
    PayCandidate,
    extract_document,
)

router = APIRouter()
_scan_slot = BoundedSemaphore(1)
_ACCEPTED_TYPES = frozenset({"application/pdf", "image/png", "image/jpeg", "image/tiff"})


class PublicDocumentAnalysis(BaseModel):
    document_type: str
    extraction_method: str
    extracted_text: str
    pay_candidate: PayCandidate
    confirmation_required: bool = True
    upload_retained: bool = False


@router.post("/api/v1/documents/analyze", response_model=PublicDocumentAnalysis)
async def analyze_public_document(request: Request, response: Response) -> PublicDocumentAnalysis:
    """Extract in memory; never create a case, staff session, audit event, or stored file."""
    response.headers["Cache-Control"] = "no-store, private"
    response.headers["Pragma"] = "no-cache"
    content_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if content_type not in _ACCEPTED_TYPES:
        raise HTTPException(415, "Choose a PDF, PNG, JPEG, or TIFF document.")
    length = request.headers.get("content-length")
    if length and (not length.isdecimal() or len(length) > 12 or int(length) > MAX_DOCUMENT_BYTES):
        raise HTTPException(413, "The document exceeds the 12 MiB upload limit.")
    if not _scan_slot.acquire(blocking=False):
        raise HTTPException(
            429, "The public scanner is processing another document. Try again shortly.",
            headers={"Retry-After": "5"},
        )
    body = bytearray()
    try:
        try:
            async with asyncio.timeout(60):
                async for chunk in request.stream():
                    if len(body) + len(chunk) > MAX_DOCUMENT_BYTES:
                        raise HTTPException(413, "The document exceeds the 12 MiB upload limit.")
                    body.extend(chunk)
        except TimeoutError as exc:
            raise HTTPException(408, "The upload timed out. Try a smaller document.") from exc
        try:
            document_type, text, candidate, method = await run_in_threadpool(
                extract_document, bytes(body), content_type,
            )
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(
                503, "Local OCR is unavailable or did not finish. An operator must check the OCR runtime.",
            ) from exc
        return PublicDocumentAnalysis(
            document_type=document_type, extraction_method=method,
            extracted_text=text, pay_candidate=candidate,
        )
    finally:
        body.clear()
        _scan_slot.release()
