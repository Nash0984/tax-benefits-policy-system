"""POST /api/v1/qc/convert-pay: pay conversion with the amount in the request body.

Ported from GitHub main. The GET form puts the pay amount in the address, where browser history
and server logs keep it; this form keeps it out of the address.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import AliasChoices, BaseModel, Field

from policy_system.decide_eligibility.rules.jurisdiction_calendar import (
    today_in_requested_jurisdiction,
)
from policy_system.interfaces.policy_service import PolicyService
from policy_system.work_a_case.quality_control.pre_issuance import (
    PayConversionMode,
    PayConversionTrace,
    PayFrequency,
)


class PayConversionRequest(BaseModel):
    raw_pay_cents: int = Field(ge=0)
    frequency: PayFrequency = "biweekly"
    jurisdiction: str = Field(default="us", min_length=2, max_length=12)
    as_of_date: date = Field(
        default_factory=today_in_requested_jurisdiction, validation_alias=AliasChoices("as_of_date", "as_of"),
    )
    conversion_mode: PayConversionMode = "strict_jurisdiction"


def create_pay_conversion_router(service_provider: Callable[[], PolicyService]) -> APIRouter:
    router = APIRouter()

    @router.post("/api/v1/qc/convert-pay", response_model=PayConversionTrace)
    def api_convert_pay_privately(
        response: Response,
        req: PayConversionRequest,
        svc: PolicyService = Depends(service_provider),
    ) -> PayConversionTrace:
        # Pay amounts are private: no shared or browser cache may keep the answer.
        response.headers["Cache-Control"] = "no-store, private"
        response.headers["Pragma"] = "no-cache"
        try:
            return svc.convert_pay(
                raw_pay_cents=req.raw_pay_cents,
                frequency=req.frequency,
                jurisdiction=req.jurisdiction,
                as_of_date=req.as_of_date,
                conversion_mode=req.conversion_mode,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    return router
