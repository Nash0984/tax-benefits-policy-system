"""Organization-scoped partner certification submission and independent human review."""

from __future__ import annotations

import re
from datetime import date
from typing import TYPE_CHECKING, Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from policy_system.staff_auth import StaffPrincipal

if TYPE_CHECKING:
    import psycopg

class UnsupportedPartnerJurisdiction(ValueError):
    """The jurisdiction is not listed in partner_snap_jurisdictions."""


class PartnerOrganizationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    partner_org_id: str = Field(pattern=r"^org_[A-Za-z0-9]{1,100}$")
    display_name: str = Field(min_length=1, max_length=200)
    jurisdiction: str
    retention_months: int = Field(ge=36, le=1200, strict=True)
    retention_basis: str = Field(min_length=1, max_length=2000)
    retention_confirmed: Literal[True]



class CertificationFacts(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    case_reference: str = Field(min_length=1, max_length=100, pattern=r"^[A-Za-z0-9_-]+$")
    activity: Literal[
        "employment", "education", "training", "work_experience", "community_service", "workfare"
    ]
    start_date: date
    end_date: date
    hours: int = Field(ge=1, le=744, strict=True)
    evidence_reference: str = Field(min_length=1, max_length=500)
    attested: Literal[True]

    @model_validator(mode="after")
    def check_period_and_identifiers(self) -> CertificationFacts:
        if (
            self.end_date < self.start_date
            or (self.start_date.year, self.start_date.month)
            != (self.end_date.year, self.end_date.month)
        ):
            raise ValueError("Use one reporting month and an end date on or after the start date.")
        if self.hours > ((self.end_date - self.start_date).days + 1) * 24:
            raise ValueError("Hours cannot exceed the hours in the reported period.")
        if re.search(r"\b\d{3}[- ]?\d{2}[- ]?\d{4}\b",
                     self.case_reference + " " + self.evidence_reference):
            raise ValueError("Do not include Social Security numbers in certification references.")
        return self


class CertificationSubmission(BaseModel):
    model_config = ConfigDict(extra="forbid")
    agency_org_id: str = Field(pattern=r"^org_[A-Za-z0-9]{1,100}$")
    request_id: UUID
    facts: CertificationFacts


class CertificationCorrection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: int = Field(ge=1, strict=True)
    facts: CertificationFacts


class CertificationReview(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    revision: int = Field(ge=1, strict=True)
    decision: Literal["approved", "rejected", "needs_correction"]
    explanation: str = Field(min_length=1, max_length=2000)

    @field_validator("explanation")
    @classmethod
    def no_ssn(cls, value: str) -> str:
        if re.search(r"\b\d{3}[- ]?\d{2}[- ]?\d{4}\b", value):
            raise ValueError("Do not put Social Security numbers in review notes.")
        return value


class PartnerRecordConflict(Exception):
    pass


class PostgresPartnerStore:
    """Uses the configured policy database; never falls back to a second store."""

    def __init__(self, connection: psycopg.Connection[Any]) -> None:
        self._connection = connection

    def _rows(self, sql: str, args: tuple[Any, ...]) -> list[dict[str, Any]]:
        from psycopg.rows import dict_row

        with self._connection.cursor(row_factory=dict_row) as cursor:
            cursor.execute(sql, args)
            return [dict(row) for row in cursor.fetchall()]

    @staticmethod
    def _organization(principal: StaffPrincipal) -> str:
        if not principal.organization_id:
            raise PermissionError("An approved organization membership is required.")
        return principal.organization_id

    def organizations(self, principal: StaffPrincipal) -> list[dict[str, Any]]:
        column = "partner_org_id" if principal.role == "partner" else "agency_org_id"
        if principal.role not in {"partner", "supervisor"}:
            raise PermissionError("Partner or supervisor access is required.")
        return self._rows(
            f"SELECT * FROM partner_organizations WHERE {column} = %s ORDER BY display_name",
            (self._organization(principal),),
        )

    def register(
        self, principal: StaffPrincipal, request: PartnerOrganizationRequest
    ) -> dict[str, Any]:
        if principal.role != "supervisor":
            raise PermissionError("Only a supervisor can register a partner organization.")
        if not self._rows(
            "SELECT 1 FROM partner_snap_jurisdictions WHERE jurisdiction_code = %s",
            (request.jurisdiction,),
        ):
            raise UnsupportedPartnerJurisdiction(
                "This certification workflow covers the supported SNAP jurisdictions."
            )
        rows = self._rows(
            """INSERT INTO partner_organizations
               (agency_org_id, partner_org_id, display_name, jurisdiction,
                retention_months, retention_basis)
               VALUES (%s, %s, %s, %s, %s, %s)
               ON CONFLICT DO NOTHING RETURNING *""",
            (self._organization(principal), request.partner_org_id, request.display_name,
             request.jurisdiction, request.retention_months, request.retention_basis),
        )
        if not rows:
            raise PartnerRecordConflict("This partner organization is already registered.")
        return rows[0]

    def set_status(
        self, principal: StaffPrincipal, partner_org_id: str,
        status: Literal["active", "suspended"], basis: str,
    ) -> dict[str, Any]:
        if principal.role != "supervisor":
            raise PermissionError("Only a supervisor can approve or suspend a partner.")
        rows = self._rows(
            """UPDATE partner_organizations
               SET status = %s, approved_by = %s, verification_basis = %s
               WHERE agency_org_id = %s AND partner_org_id = %s RETURNING *""",
            (status, principal.subject, basis, self._organization(principal), partner_org_id),
        )
        if not rows:
            raise LookupError("Partner organization not found.")
        return rows[0]

    def submit(
        self, principal: StaffPrincipal, request: CertificationSubmission
    ) -> dict[str, Any]:
        from psycopg.types.json import Jsonb

        if principal.role != "partner":
            raise PermissionError("Only a partner account can submit a certification.")
        rows = self._rows(
            """INSERT INTO partner_certifications
               (agency_org_id, partner_org_id, request_id, created_by,
                submitted_by, facts, delete_after)
               SELECT agency_org_id, partner_org_id, %s, %s, %s, %s,
                      now() + retention_months * interval '1 month'
               FROM partner_organizations
               WHERE agency_org_id = %s AND partner_org_id = %s AND status = 'active'
               ON CONFLICT (agency_org_id, partner_org_id, request_id)
               DO UPDATE SET request_id = EXCLUDED.request_id
               WHERE partner_certifications.facts = EXCLUDED.facts
                 AND partner_certifications.submitted_by = EXCLUDED.submitted_by
               RETURNING *""",
            (request.request_id, principal.subject, principal.subject,
             Jsonb(request.facts.model_dump(mode="json")),
             request.agency_org_id, self._organization(principal)),
        )
        if not rows:
            allowed = self._rows(
                """SELECT 1 FROM partner_organizations WHERE agency_org_id = %s
                   AND partner_org_id = %s AND status = 'active'""",
                (request.agency_org_id, self._organization(principal)),
            )
            if not allowed:
                raise PermissionError("Your organization is not an approved active partner here.")
            raise PartnerRecordConflict("The request ID was already used with different facts.")
        return rows[0]

    def certifications(self, principal: StaffPrincipal) -> list[dict[str, Any]]:
        if principal.role not in {"partner", "supervisor"}:
            raise PermissionError("This role cannot access partner case records.")
        column = "partner_org_id" if principal.role == "partner" else "agency_org_id"
        active_link = (
            """AND EXISTS (SELECT 1 FROM partner_organizations o
               WHERE o.agency_org_id = c.agency_org_id
                 AND o.partner_org_id = c.partner_org_id AND o.status = 'active')"""
            if principal.role == "partner" else ""
        )
        return self._rows(
            f"""SELECT c.* FROM partner_certifications c WHERE c.{column} = %s
                {active_link} ORDER BY c.created_at DESC""",
            (self._organization(principal),),
        )

    def review(
        self, principal: StaffPrincipal, certification_id: UUID, request: CertificationReview
    ) -> dict[str, Any]:
        from psycopg.types.json import Jsonb

        if principal.role != "supervisor":
            raise PermissionError("Only a supervisor can review a partner certification.")
        event = {
            "reviewer": principal.subject,
            "decision": request.decision,
            "explanation": request.explanation,
            "reviewed_revision": request.revision,
        }
        rows = self._rows(
            """UPDATE partner_certifications AS c
               SET status = %s, revision = revision + 1,
                   review_history = review_history ||
                       jsonb_build_array(%s::jsonb || jsonb_build_object('at', now())),
                   delete_after = GREATEST(delete_after,
                       now() + o.retention_months * interval '1 month')
               FROM partner_organizations o
               WHERE c.certification_id = %s AND c.agency_org_id = %s
                 AND c.submitted_by <> %s AND c.created_by <> %s
                 AND c.status = 'pending' AND c.revision = %s
                 AND o.agency_org_id = c.agency_org_id AND o.partner_org_id = c.partner_org_id
               RETURNING c.*""",
            (request.decision, Jsonb(event), certification_id,
             self._organization(principal), principal.subject, principal.subject, request.revision),
        )
        if not rows:
            raise PartnerRecordConflict(
                "Review was not applied. Check access, independent reviewer, status and revision."
            )
        return rows[0]

    def correct(
        self, principal: StaffPrincipal, certification_id: UUID, request: CertificationCorrection
    ) -> dict[str, Any]:
        from psycopg.types.json import Jsonb

        if principal.role != "partner":
            raise PermissionError("Only a partner can correct its certification.")
        rows = self._rows(
            """UPDATE partner_certifications c
               SET facts = %s, status = 'pending', revision = revision + 1,
                   submitted_by = %s,
                   review_history = review_history || jsonb_build_array(
                       jsonb_build_object('decision', 'corrected', 'by', %s::text, 'at', now())),
                   delete_after = GREATEST(c.delete_after,
                       now() + o.retention_months * interval '1 month')
               FROM partner_organizations o
               WHERE c.certification_id = %s AND c.partner_org_id = %s
                 AND c.status = 'needs_correction' AND c.revision = %s
                 AND o.agency_org_id = c.agency_org_id AND o.partner_org_id = c.partner_org_id
                 AND o.status = 'active'
               RETURNING c.*""",
            (Jsonb(request.facts.model_dump(mode="json")), principal.subject,
             principal.subject, certification_id,
             self._organization(principal), request.revision),
        )
        if not rows:
            raise PartnerRecordConflict("Correction was not applied. Refresh status and revision.")
        return rows[0]

    def set_hold(
        self, principal: StaffPrincipal, certification_id: UUID, held: bool
    ) -> dict[str, Any]:
        if principal.role != "supervisor":
            raise PermissionError("Only a supervisor can change a retention hold.")
        rows = self._rows(
            """UPDATE partner_certifications SET legal_hold = %s
               WHERE certification_id = %s AND agency_org_id = %s RETURNING *""",
            (held, certification_id, self._organization(principal)),
        )
        if not rows:
            raise LookupError("Certification not found.")
        return rows[0]

    def purge_due(self, *, execute: bool = False) -> int:
        """Operator-run retention cleanup; held and unexpired records are never selected."""
        if execute:
            sql = """DELETE FROM partner_certifications
                     WHERE delete_after <= now() AND NOT legal_hold
                     RETURNING certification_id"""
        else:
            sql = """SELECT certification_id FROM partner_certifications
                     WHERE delete_after <= now() AND NOT legal_hold"""
        return len(self._rows(sql, ()))
