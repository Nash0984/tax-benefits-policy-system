"""Partner certification submission and independent human review, per organization.

A community partner organization submits one month of work, training or school activity
for a case. A supervisor in the agency that approved the partner reviews it; only a
different person can review a submission. Approved records feed the monthly hours count in
``policy_system.decide_eligibility.rules.work_requirement_hours``. Records stay in PostgreSQL only.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from contextlib import AbstractContextManager
from datetime import date
from typing import TYPE_CHECKING, Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from policy_system.decide_eligibility.rules.work_requirement_hours import (
    MEDICAID_ACTIVITIES,
    SNAP_ACTIVITIES,
    ApprovedActivityRecord,
    EnrollmentStatus,
    MedicaidActivity,
    Program,
    SnapActivity,
)
from policy_system.work_a_case.staff_principal import StaffPrincipal

if TYPE_CHECKING:
    import psycopg

# An organization id is the signed-in account's agency id (for example
# "phl-community-works") or an identity provider organization id (for example "org_Ab12").
ORGANIZATION_ID_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9_-]{0,99}$"
SSN_PATTERN = r"\b\d{3}[- ]?\d{2}[- ]?\d{4}\b"
ConnectionCheckout = Callable[[], AbstractContextManager["psycopg.Connection[Any]"]]

class UnsupportedPartnerJurisdiction(ValueError):
    """The jurisdiction is not open to partner certification for the program."""


class PartnerOrganizationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    partner_org_id: str = Field(pattern=ORGANIZATION_ID_PATTERN)
    display_name: str = Field(min_length=1, max_length=200)
    jurisdiction: str
    retention_months: int = Field(ge=36, le=1200, strict=True)
    retention_basis: str = Field(min_length=1, max_length=2000)
    retention_confirmed: Literal[True]



class CertificationFacts(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    program: Program = "SNAP"
    case_reference: str = Field(min_length=1, max_length=100, pattern=r"^[A-Za-z0-9_-]+$")
    activity: SnapActivity | MedicaidActivity
    enrollment_status: EnrollmentStatus | None = None
    start_date: date
    end_date: date
    hours: int | None = Field(default=None, ge=1, le=744, strict=True)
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
        self._check_program_activity()
        if self.hours is not None and self.hours > (
            (self.end_date - self.start_date).days + 1
        ) * 24:
            raise ValueError("Hours cannot exceed the hours in the reported period.")
        if re.search(SSN_PATTERN, self.case_reference + " " + self.evidence_reference):
            raise ValueError("Do not include Social Security numbers in certification references.")
        return self

    def _check_program_activity(self) -> None:
        allowed = SNAP_ACTIVITIES if self.program == "SNAP" else MEDICAID_ACTIVITIES
        if self.activity not in allowed:
            raise ValueError(f"Choose a {self.program} activity: {', '.join(sorted(allowed))}.")
        school = self.program == "Medicaid" and self.activity == "educational_program"
        if school and self.enrollment_status is None:
            raise ValueError(
                "Give the enrollment status the school determined (42 CFR 435.552(c))."
            )
        if not school and self.enrollment_status is not None:
            raise ValueError("Enrollment status applies only to a Medicaid educational program.")
        half_time = school and self.enrollment_status == "at_least_half_time"
        if self.hours is None and not half_time:
            raise ValueError("Enter the hours in this reporting period.")

    def to_record(self) -> dict[str, Any]:
        """JSON stored for the record; unset optional facts are left out."""
        return self.model_dump(mode="json", exclude_none=True)


class CertificationSubmission(BaseModel):
    model_config = ConfigDict(extra="forbid")
    agency_org_id: str = Field(pattern=ORGANIZATION_ID_PATTERN)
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
        if re.search(SSN_PATTERN, value):
            raise ValueError("Do not put Social Security numbers in review notes.")
        return value


class PartnerRecordConflict(Exception):
    pass


RETENTION_JOB_ROLE = "retention_job"


class PostgresPartnerStore:
    """Uses the configured policy database; never falls back to a second store.

    ``checkout`` lends one connection per statement, the way the policy repository lends
    connections from its pool. Each statement runs on its own, so no write is left half done.
    """

    def __init__(self, checkout: ConnectionCheckout) -> None:
        self._checkout = checkout

    def _rows(
        self, sql: str, args: tuple[Any, ...], principal: StaffPrincipal | None
    ) -> list[dict[str, Any]]:
        """Runs one statement in its own transaction, after naming the organization and role
        for the tables' row rules (migration 048). With no principal the statement runs as the
        retention job, which may see and delete only records past their delete date."""
        from psycopg.rows import dict_row

        context: tuple[tuple[str, str], ...]
        if principal is None:
            context = (("app.role_code", RETENTION_JOB_ROLE),)
        else:
            context = (
                ("app.agency_id", principal.organization_id or ""),
                ("app.principal_sub", principal.subject),
                ("app.role_code", principal.role),
            )
        with (
            self._checkout() as connection,
            connection.transaction(),
            connection.cursor(row_factory=dict_row) as cursor,
        ):
            for name, value in context:
                cursor.execute("SELECT set_config(%s, %s, true);", (name, value))
            cursor.execute(sql, args)
            return [dict(row) for row in cursor.fetchall()] if cursor.description else []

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
            (self._organization(principal),), principal,
        )

    def register(
        self, principal: StaffPrincipal, request: PartnerOrganizationRequest
    ) -> dict[str, Any]:
        if principal.role != "supervisor":
            raise PermissionError("Only a supervisor can register a partner organization.")
        if not self._rows(
            "SELECT 1 FROM partner_certification_jurisdictions WHERE jurisdiction_code = %s",
            (request.jurisdiction,), principal,
        ):
            raise UnsupportedPartnerJurisdiction(
                "This jurisdiction is not open to partner certification."
            )
        rows = self._rows(
            """INSERT INTO partner_organizations
               (agency_org_id, partner_org_id, display_name, jurisdiction,
                retention_months, retention_basis)
               VALUES (%s, %s, %s, %s, %s, %s)
               ON CONFLICT DO NOTHING RETURNING *""",
            (self._organization(principal), request.partner_org_id, request.display_name,
             request.jurisdiction, request.retention_months, request.retention_basis), principal,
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
            (status, principal.subject, basis, self._organization(principal), partner_org_id), principal,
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
        self._check_program_reaches(request.agency_org_id, principal, request.facts)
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
             Jsonb(request.facts.to_record()),
             request.agency_org_id, self._organization(principal)), principal,
        )
        if not rows:
            allowed = self._rows(
                """SELECT 1 FROM partner_organizations WHERE agency_org_id = %s
                   AND partner_org_id = %s AND status = 'active'""",
                (request.agency_org_id, self._organization(principal)), principal,
            )
            if not allowed:
                raise PermissionError("Your organization is not an approved active partner here.")
            raise PartnerRecordConflict("The request ID was already used with different facts.")
        return rows[0]

    def _check_program_reaches(
        self, agency_org_id: str, principal: StaffPrincipal, facts: CertificationFacts
    ) -> None:
        """Medicaid community engagement reaches the 50 States and DC only (42 CFR 435.550)."""
        if facts.program != "Medicaid":
            return
        territory = self._rows(
            """WITH RECURSIVE chain AS (
                   SELECT j.code, j.parent_code, j.level FROM partner_organizations o
                   JOIN jurisdictions j ON j.code = o.jurisdiction
                   WHERE o.agency_org_id = %s AND o.partner_org_id = %s
                   UNION ALL
                   SELECT p.code, p.parent_code, p.level FROM jurisdictions p
                   JOIN chain c ON p.code = c.parent_code)
               SELECT 1 FROM chain WHERE level = 'territory'""",
            (agency_org_id, self._organization(principal)), principal,
        )
        if territory:
            raise UnsupportedPartnerJurisdiction(
                "Medicaid community engagement does not apply in the territories "
                "(42 CFR 435.550)."
            )

    def approved_activity(
        self, principal: StaffPrincipal, case_reference: str
    ) -> list[ApprovedActivityRecord]:
        """Approved records for one case in the supervisor's agency; nothing else is counted."""
        if principal.role != "supervisor":
            raise PermissionError("Only a supervisor can count approved certifications.")
        rows = self._rows(
            """SELECT c.certification_id, c.facts, o.jurisdiction
               FROM partner_certifications c
               JOIN partner_organizations o
                 ON o.agency_org_id = c.agency_org_id AND o.partner_org_id = c.partner_org_id
               WHERE c.agency_org_id = %s AND c.status = 'approved'
                 AND c.facts->>'case_reference' = %s
               ORDER BY c.created_at""",
            (self._organization(principal), case_reference), principal,
        )
        return [
            ApprovedActivityRecord(
                certification_id=str(row["certification_id"]),
                program=row["facts"].get("program", "SNAP"),
                activity=row["facts"]["activity"],
                month=str(row["facts"]["start_date"])[:7],
                hours=row["facts"].get("hours"),
                enrollment_status=row["facts"].get("enrollment_status"),
                jurisdiction=str(row["jurisdiction"]),
            )
            for row in rows
        ]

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
            (self._organization(principal),), principal,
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
             self._organization(principal), principal.subject, principal.subject, request.revision), principal,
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
        owner = self._rows(
            "SELECT agency_org_id FROM partner_certifications"
            " WHERE certification_id = %s AND partner_org_id = %s",
            (certification_id, self._organization(principal)), principal,
        )
        if owner:
            self._check_program_reaches(owner[0]["agency_org_id"], principal, request.facts)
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
            (Jsonb(request.facts.to_record()), principal.subject,
             principal.subject, certification_id,
             self._organization(principal), request.revision), principal,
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
            (held, certification_id, self._organization(principal)), principal,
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
        return len(self._rows(sql, (), None))
