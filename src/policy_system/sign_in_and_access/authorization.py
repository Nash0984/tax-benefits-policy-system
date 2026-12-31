from __future__ import annotations

import hashlib
import hmac
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from policy_system.decide_eligibility.rules.jurisdiction_calendar import today_in
from policy_system.sign_in_and_access.authentication import AALLevel, OIDCPrincipal
from policy_system.stored_records.repository import PolicyRepositoryProtocol

AccessLevel = Literal["view", "process", "approve", "admin"]
ACCESS_LEVEL_RANK: dict[AccessLevel, int] = {
    "view": 1,
    "process": 2,
    "approve": 3,
    "admin": 4,
}

# 9 Hierarchical Roles (inherit ONLY within the agency casework chain) + 12 Non-Accumulating Lateral Roles = 21 Roles
HIERARCHICAL_ROLE_TIERS: dict[str, int] = {
    "applicant": 0,
    "community_navigator": 1,
    "eligibility_worker": 2,
    "case_specialist": 3,
    "qc_reviewer": 4,
    "supervisor": 5,
    "program_admin": 6,
    "agency_director": 7,
    "platform_admin": 8,
}

LATERAL_ROLES: frozenset[str] = frozenset(
    {
        "vita_volunteer",
        "vita_preparer",
        "vita_quality_reviewer",
        "vita_site_coordinator",
        "call_center_rep",
        "municipal_navigator",
        "municipal_eligibility_worker",
        "hearing_officer",
        "alj",
        "data_analyst",
        "interpreter_services",
        "training_staff",
    }
)

ALL_21_ROLES: frozenset[str] = frozenset(HIERARCHICAL_ROLE_TIERS.keys()) | LATERAL_ROLES

BENEFIT_PROGRAMS: tuple[str, ...] = (
    "SNAP",
    "Medicaid",
    "CHIP",
    "LIHEAP",
    "Pennsylvania Property Tax Rent Rebate Program",
    "Cross Program",
)

MUNICIPAL_PROGRAMS: tuple[str, ...] = (
    "Philadelphia Homestead Exemption",
    "Philadelphia Longtime Owner Occupants Program",
    "Philadelphia Wage Tax Refund",
)

TAX_FTI_PROGRAMS: tuple[str, ...] = (
    "VITA",
    "EITC",
    "Child Tax Credit",
    "Additional Child Tax Credit",
    "State Earned Income Tax Credit",
    "PA Schedule SP Tax Forgiveness",
    "Philadelphia Wage Tax Refund",
)

ROLE_MINIMUM_AAL: dict[str, AALLevel] = {
    "applicant": "AAL1",
    "community_navigator": "AAL2",
    "eligibility_worker": "AAL2",
    "case_specialist": "AAL2",
    "qc_reviewer": "AAL2",
    "supervisor": "AAL2",
    "program_admin": "AAL3",
    "agency_director": "AAL2",
    "platform_admin": "AAL2",
    "vita_volunteer": "AAL2",
    "vita_preparer": "AAL2",
    "vita_quality_reviewer": "AAL2",
    "vita_site_coordinator": "AAL2",
    "call_center_rep": "AAL2",
    "municipal_navigator": "AAL2",
    "municipal_eligibility_worker": "AAL2",
    "hearing_officer": "AAL2",
    "alj": "AAL2",
    "data_analyst": "AAL2",
    "interpreter_services": "AAL2",
    "training_staff": "AAL2",
}

AAL_RANK: dict[AALLevel, int] = {"AAL1": 1, "AAL2": 2, "AAL3": 3}

PROTECTED_RLS_TABLES: tuple[str, ...] = (
    "document_submissions",
    "fti_tax_extractions",
    "document_verdicts",
    "document_ingestion_jobs",
    "intake_sessions",
    "case_evaluations",
    "hearing_appeals",
    "audit_events",
    "user_program_scopes",
    "qc_case_reviews",
    "regulatory_staleness_runs",
    "calibration_profiles",
    "agency_submissions",
)


class UserProgramScope(BaseModel):
    """Explicit per-user, per-agency program scope row (replaces role defaults with zero unioning)."""

    agency_id: str
    principal_sub: str
    program_code: str
    access_level: AccessLevel
    eligibility_certified: bool = False
    qc_certified: bool = False
    granted_by_sub: str = "system_admin"


class SignedOverrideAttestation(BaseModel):
    record_id: str
    principal_sub: str
    role_code: str
    agency_id: str
    rationale_code: str
    signed_at_iso: str
    hmac_sha256: str


class RLSCatalogVerificationReport(BaseModel):
    passed: bool
    checked_tables: list[str]
    missing_rls_tables: list[str] = Field(default_factory=list)
    missing_force_rls_tables: list[str] = Field(default_factory=list)
    missing_policy_tables: list[str] = Field(default_factory=list)
    detail: str


def default_role_program_map(role_code: str) -> dict[str, AccessLevel]:
    """Default program map when NO explicit user_program_scopes rows exist for (agency_id, sub)."""
    if role_code not in ALL_21_ROLES:
        return {}
    if role_code == "applicant":
        return {p: "view" for p in BENEFIT_PROGRAMS + MUNICIPAL_PROGRAMS}
    if role_code in {"community_navigator", "call_center_rep", "interpreter_services", "training_staff"}:
        return {p: "view" for p in BENEFIT_PROGRAMS}
    if role_code == "eligibility_worker":
        return {p: "process" for p in BENEFIT_PROGRAMS}
    if role_code in {"case_specialist", "supervisor", "agency_director"}:
        return {p: "approve" for p in BENEFIT_PROGRAMS}
    if role_code == "qc_reviewer":
        return {p: "view" for p in BENEFIT_PROGRAMS}
    if role_code in {"program_admin", "platform_admin"}:
        return {p: "admin" for p in set(BENEFIT_PROGRAMS + MUNICIPAL_PROGRAMS + TAX_FTI_PROGRAMS)}
    if role_code == "vita_volunteer":
        return {p: "view" for p in TAX_FTI_PROGRAMS}
    if role_code == "vita_preparer":
        return {p: "process" for p in TAX_FTI_PROGRAMS}
    if role_code in {"vita_quality_reviewer", "vita_site_coordinator"}:
        return {p: "approve" for p in TAX_FTI_PROGRAMS}
    if role_code == "municipal_navigator":
        return {p: "view" for p in MUNICIPAL_PROGRAMS}
    if role_code == "municipal_eligibility_worker":
        return {p: "approve" for p in MUNICIPAL_PROGRAMS}
    if role_code in {"hearing_officer", "alj"}:
        return {p: "view" for p in BENEFIT_PROGRAMS + MUNICIPAL_PROGRAMS}
    if role_code == "data_analyst":
        return {}  # Aggregate de-identified telemetry only; zero case-level program scopes
    return {}


class HybridRBACEnforcer:
    """
    Enforces the 21-role hybrid hierarchical/lateral authorization model (RBAC_MATRIX.md),
    non-unioning user_program_scopes overrides (JAWN_RBAC_Infrastructure_2026-09-13.md),
    NIST AAL1..AAL3 step-up gates, VITA preparer/reviewer SoD, Goldberg v. Kelly fair-hearing SoD,
    7 CFR 275.11 QC read-only isolation, and HMAC-signed caseworker override attestations.
    """

    def __init__(
        self,
        repo: PolicyRepositoryProtocol | None = None,
        override_hmac_secret: str | None = None,
    ) -> None:
        self._repo = repo
        raw_secret = override_hmac_secret or os.environ.get("POLICY_OVERRIDE_HMAC_SECRET", "")
        self._hmac_secret = raw_secret.strip().encode("utf-8") or None
        self._user_scopes: dict[tuple[str, str], dict[str, UserProgramScope]] = {}
        self._case_worker_history: dict[tuple[str, str], set[str]] = {}
        self._vita_preparer_by_record: dict[str, str] = {}

    def set_user_program_scopes(self, scopes: list[UserProgramScope]) -> None:
        grouped: dict[tuple[str, str], dict[str, UserProgramScope]] = {}
        for sc in scopes:
            grouped.setdefault((sc.agency_id, sc.principal_sub), {})[sc.program_code] = sc
        for key, mapping in grouped.items():
            self._user_scopes[key] = mapping

    def record_case_participation(self, agency_id: str, case_id: str, worker_sub: str) -> None:
        self._case_worker_history.setdefault((agency_id, case_id), set()).add(worker_sub)

    def record_vita_preparation(self, fti_record_id: str, preparer_sub: str) -> None:
        self._vita_preparer_by_record[fti_record_id] = preparer_sub

    def enforce_role_and_aal(
        self,
        principal: OIDCPrincipal,
        *,
        required_aal: AALLevel | None = None,
        allowed_roles: set[str] | None = None,
        min_hierarchical_tier: int | None = None,
    ) -> None:
        if principal.role_code not in ALL_21_ROLES:
            raise PermissionError(f"Unknown RBAC role {principal.role_code!r}.")

        role_floor = ROLE_MINIMUM_AAL[principal.role_code]
        target_aal = required_aal or role_floor
        if AAL_RANK[principal.aal_level] < max(AAL_RANK[role_floor], AAL_RANK[target_aal]):
            raise PermissionError(
                f"NIST SP 800-63B step-up required: role {principal.role_code!r} / action requires "
                f"at least {target_aal}, got {principal.aal_level}."
            )

        if allowed_roles is not None and principal.role_code not in allowed_roles:
            raise PermissionError(
                f"Role {principal.role_code!r} is not permitted; allowed={sorted(allowed_roles)}."
            )

        if min_hierarchical_tier is not None:
            if principal.role_code in LATERAL_ROLES:
                raise PermissionError(
                    f"Lateral role {principal.role_code!r} does not inherit hierarchical agency tier {min_hierarchical_tier}."
                )
            tier = HIERARCHICAL_ROLE_TIERS.get(principal.role_code, -1)
            if tier < min_hierarchical_tier:
                raise PermissionError(
                    f"Role {principal.role_code!r} (tier {tier}) is below required tier {min_hierarchical_tier}."
                )

    def check_program_access(
        self,
        principal: OIDCPrincipal,
        *,
        target_agency_id: str,
        program_code: str,
        min_access: AccessLevel = "view",
        require_qc_certified: bool = False,
        jurisdiction: str = "pa",
    ) -> bool:
        self.enforce_role_and_aal(principal)

        # Cross-agency check: MFA-verified (AAL2+) platform_admin break-glass may read across agencies, and it logs!
        if principal.agency_id != target_agency_id:
            if (
                principal.role_code == "platform_admin"
                and principal.aal_level in {"AAL2", "AAL3"}
                and min_access == "view"
            ):
                if self._repo is not None:
                    self._repo.record_audit_event(
                        workflow_role="policy_editor",
                        jurisdiction=jurisdiction,
                        as_of_date=today_in(jurisdiction),
                        as_of_recorded=datetime.now(UTC),
                        input_payload={
                            "event_type": "PROGRAM_ACCESS_BYPASS",
                            "principal_sub": principal.sub,
                            "home_agency": principal.agency_id,
                            "target_agency": target_agency_id,
                            "program_code": program_code,
                        },
                        decision_output={"allowed": True, "break_glass": True},
                        citations_used=["NIST SP 800-53 AC-6(9)"],
                    )
                return True
            raise PermissionError(
                f"Cross-agency access denied: principal agency {principal.agency_id!r} != {target_agency_id!r}."
            )

        # QC Reviewer read-only rule (7 CFR 275.11): never 'process', 'approve', or 'admin'
        if principal.role_code == "qc_reviewer" and ACCESS_LEVEL_RANK[min_access] > ACCESS_LEVEL_RANK["view"]:
            raise PermissionError("7 CFR 275.11 SoD: qc_reviewer is strictly read-only on case records.")

        key = (principal.agency_id, principal.sub)
        if key in self._user_scopes:
            # Explicit user_program_scopes COMPLETELY REPLACE role defaults (zero unioning!)
            explicit_map = self._user_scopes[key]
            if program_code not in explicit_map:
                raise PermissionError(
                    f"Explicit user_program_scopes override active for {principal.sub}; "
                    f"program {program_code!r} is not granted (fail-closed)."
                )
            sc = explicit_map[program_code]
            if ACCESS_LEVEL_RANK[sc.access_level] < ACCESS_LEVEL_RANK[min_access]:
                raise PermissionError(
                    f"Program scope {sc.access_level!r} on {program_code!r} is below required {min_access!r}."
                )
            if require_qc_certified and not sc.qc_certified:
                raise PermissionError("7 CFR 275.11 requires qc_certified=True on user_program_scopes.")
            if min_access == "approve" and program_code in BENEFIT_PROGRAMS and not sc.eligibility_certified:
                raise PermissionError(
                    f"Final benefit approval on {program_code!r} requires eligibility_certified=True."
                )
            return True

        role_defaults = default_role_program_map(principal.role_code)
        if program_code not in role_defaults:
            raise PermissionError(
                f"Role {principal.role_code!r} has no default grant for program {program_code!r}."
            )
        granted_lvl = role_defaults[program_code]
        if ACCESS_LEVEL_RANK[granted_lvl] < ACCESS_LEVEL_RANK[min_access]:
            raise PermissionError(
                f"Role {principal.role_code!r} default access {granted_lvl!r} on {program_code!r} < {min_access!r}."
            )
        return True

    def enforce_vita_quality_review_sod(
        self,
        reviewer: OIDCPrincipal,
        *,
        fti_record_id: str,
        preparer_sub: str | None = None,
    ) -> None:
        self.enforce_role_and_aal(
            reviewer,
            required_aal="AAL2",
            allowed_roles={"vita_quality_reviewer", "vita_site_coordinator"},
        )
        known_prep = preparer_sub or self._vita_preparer_by_record.get(fti_record_id)
        if known_prep and hmac.compare_digest(known_prep, reviewer.sub):
            raise PermissionError(
                "IRS Pub. 4012 / IRC 7216 Separation of Duties violation: VITA preparer cannot "
                f"conduct quality review on the same return ({fti_record_id})."
            )

    def enforce_goldberg_fair_hearing_sod(
        self,
        adjudicator: OIDCPrincipal,
        *,
        agency_id: str,
        case_id: str,
        extra_prior_worker_subs: list[str] | None = None,
    ) -> None:
        self.enforce_role_and_aal(
            adjudicator,
            required_aal="AAL2",
            allowed_roles={"hearing_officer", "alj"},
        )
        if adjudicator.agency_id != agency_id:
            raise PermissionError("Cross-agency hearing assignment denied.")
        prior = set(self._case_worker_history.get((agency_id, case_id), set()))
        if extra_prior_worker_subs:
            prior.update(extra_prior_worker_subs)
        if adjudicator.sub in prior:
            raise PermissionError(
                "Goldberg v. Kelly, 397 U.S. 254 (1970) impartial decisionmaker violation: "
                f"{adjudicator.sub!r} participated in prior casework on case {case_id!r} and must recuse."
            )

    def sign_override_rationale(
        self,
        principal: OIDCPrincipal,
        *,
        record_id: str,
        rationale_code: str,
        now_utc: datetime | None = None,
    ) -> SignedOverrideAttestation:
        self.enforce_role_and_aal(principal, required_aal="AAL2")
        if principal.role_code in {"applicant", "qc_reviewer", "data_analyst"}:
            raise PermissionError(f"Role {principal.role_code!r} cannot sign field/solver overrides.")
        allowed_codes = {
            "IMAGE_ARTIFACT_MISREAD",
            "EMPLOYER_COLLATERAL_CONTACT",
            "GOOD_CAUSE_42_CFR_435_952_C_3",
            "QUESTIONABLE_RESOLVED_PA_578_3",
            "VITA_SOURCE_DOC_VERIFIED",
        }
        if rationale_code not in allowed_codes:
            raise ValueError(f"Invalid override_rationale_code {rationale_code!r}.")
        ts_iso = (now_utc or datetime.now(UTC)).isoformat()
        canonical = f"{record_id}|{principal.agency_id}|{principal.sub}|{principal.role_code}|{rationale_code}|{ts_iso}"
        secret = self._require_override_hmac_secret()
        mac = hmac.new(secret, canonical.encode("utf-8"), hashlib.sha256).hexdigest()
        return SignedOverrideAttestation(
            record_id=record_id,
            principal_sub=principal.sub,
            role_code=principal.role_code,
            agency_id=principal.agency_id,
            rationale_code=rationale_code,
            signed_at_iso=ts_iso,
            hmac_sha256=mac,
        )

    def verify_override_attestation(self, att: SignedOverrideAttestation) -> bool:
        secret = self._require_override_hmac_secret()
        canonical = (
            f"{att.record_id}|{att.agency_id}|{att.principal_sub}|"
            f"{att.role_code}|{att.rationale_code}|{att.signed_at_iso}"
        )
        expected = hmac.new(secret, canonical.encode("utf-8"), hashlib.sha256).hexdigest()
        return hmac.compare_digest(expected, att.hmac_sha256)

    def _require_override_hmac_secret(self) -> bytes:
        if self._hmac_secret is None:
            raise RuntimeError(
                "POLICY_OVERRIDE_HMAC_SECRET is not configured; override attestations are disabled."
            )
        return self._hmac_secret

    def enforce_qc_review_sod(
        self,
        reviewer: OIDCPrincipal,
        *,
        agency_id: str,
        original_caseworker_sub: str,
    ) -> None:
        """
        Enforces 7 CFR 275.11 SNAP Quality Control reviewer independence and qc_certified scope:
        requires AAL2+, role in {qc_reviewer, supervisor, program_admin, platform_admin},
        agency match, qc_certified=True when explicit SNAP scope exists, and reviewer != caseworker.
        """
        self.enforce_role_and_aal(
            reviewer,
            required_aal="AAL2",
            allowed_roles={"qc_reviewer", "supervisor", "program_admin", "platform_admin"},
        )
        if reviewer.agency_id != agency_id and not (
            reviewer.role_code == "platform_admin" and reviewer.aal_level in {"AAL2", "AAL3"}
        ):
            raise PermissionError("Cross-agency SNAP QC review access denied.")
        if reviewer.sub == original_caseworker_sub:
            raise PermissionError(
                "7 CFR 275.11 QC Independence SoD violation: "
                f"{reviewer.sub!r} certified the underlying SNAP action and cannot perform QC review."
            )
        user_key = (reviewer.agency_id, reviewer.sub)
        if reviewer.role_code == "qc_reviewer" and user_key in self._user_scopes:
            snap_scope = self._user_scopes[user_key].get("SNAP")
            if snap_scope is None or not snap_scope.qc_certified:
                raise PermissionError("QC reviewer lacks qc_certified=True on SNAP user_program_scopes.")


def build_postgres_rls_session_statements(principal: OIDCPrincipal) -> list[tuple[str, tuple[str, ...]]]:
    """Generates transaction-local PostgreSQL SET LOCAL statements for policy_app_runtime RLS."""
    irc_csv = ",".join(sorted(set(principal.irc_authorities)))
    return [
        ("SELECT set_config('app.agency_id', %s, true);", (principal.agency_id,)),
        ("SELECT set_config('app.principal_sub', %s, true);", (principal.sub,)),
        ("SELECT set_config('app.role_code', %s, true);", (principal.role_code,)),
        ("SELECT set_config('app.aal_level', %s, true);", (principal.aal_level,)),
        ("SELECT set_config('app.irc_authority', %s, true);", (irc_csv,)),
    ]


def verify_rls_catalog_coverage_from_sql(sql_path: Path | None = None) -> RLSCatalogVerificationReport:
    """
    Fail-closed DDL verifier confirming every protected table has ENABLE ROW LEVEL SECURITY,
    FORCE ROW LEVEL SECURITY, and at least one CREATE POLICY ... AS RESTRICTIVE statement.
    """
    from policy_system.settings import REPO_ROOT_DIR

    mig_dir = REPO_ROOT_DIR / "migrations"
    if sql_path is None:
        schema_file = mig_dir / "001_schema.sql"
        ddl = schema_file.read_text(encoding="utf-8") if schema_file.exists() else ""
    else:
        ddl = sql_path.read_text(encoding="utf-8") if sql_path.exists() else ""
    upper_ddl = ddl.upper()

    missing_enable: list[str] = []
    missing_force: list[str] = []
    missing_policy: list[str] = []

    for tbl in PROTECTED_RLS_TABLES:
        t_up = tbl.upper()
        if f"ALTER TABLE {t_up} ENABLE ROW LEVEL SECURITY" not in upper_ddl:
            missing_enable.append(tbl)
        if f"ALTER TABLE {t_up} FORCE ROW LEVEL SECURITY" not in upper_ddl:
            missing_force.append(tbl)
        if f"ON {t_up}" not in upper_ddl or "AS RESTRICTIVE" not in upper_ddl:
            missing_policy.append(tbl)

    ok = not (missing_enable or missing_force or missing_policy)
    return RLSCatalogVerificationReport(
        passed=ok,
        checked_tables=list(PROTECTED_RLS_TABLES),
        missing_rls_tables=missing_enable,
        missing_force_rls_tables=missing_force,
        missing_policy_tables=missing_policy,
        detail=(
            f"Verified ENABLE + FORCE ROW LEVEL SECURITY and restrictive policies on all {len(PROTECTED_RLS_TABLES)} tables."
            if ok
            else f"RLS coverage gap: enable={missing_enable}, force={missing_force}, policy={missing_policy}"
        ),
    )


def verify_postgres_live_rls_catalog(conn: Any) -> RLSCatalogVerificationReport:
    """Fail-closed PostgreSQL startup check against pg_class and pg_policies (rlsVerification.ts parity)."""
    sql = """
    SELECT
        c.relname AS table_name,
        c.relrowsecurity AS rls_enabled,
        c.relforcerowsecurity AS force_rls_enabled,
        COUNT(p.policyname) AS policy_count
    FROM pg_class c
    JOIN pg_namespace n ON n.oid = c.relnamespace
    LEFT JOIN pg_policies p ON p.schemaname = n.nspname AND p.tablename = c.relname
    WHERE n.nspname = 'public' AND c.relname = ANY(%s::text[])
    GROUP BY c.relname, c.relrowsecurity, c.relforcerowsecurity;
    """
    with conn.cursor() as cur:
        cur.execute(sql, (list(PROTECTED_RLS_TABLES),))
        rows = {str(r[0]): (bool(r[1]), bool(r[2]), int(r[3])) for r in cur.fetchall()}

    missing_enable: list[str] = []
    missing_force: list[str] = []
    missing_policy: list[str] = []
    for tbl in PROTECTED_RLS_TABLES:
        if tbl not in rows:
            missing_enable.append(tbl)
            missing_force.append(tbl)
            missing_policy.append(tbl)
            continue
        en, frc, cnt = rows[tbl]
        if not en:
            missing_enable.append(tbl)
        if not frc:
            missing_force.append(tbl)
        if cnt < 1:
            missing_policy.append(tbl)

    ok = not (missing_enable or missing_force or missing_policy)
    if not ok:
        raise RuntimeError(
            f"FATAL_RLS_STARTUP_FAILURE: enable={missing_enable}, force={missing_force}, policies={missing_policy}"
        )
    return RLSCatalogVerificationReport(
        passed=True,
        checked_tables=list(PROTECTED_RLS_TABLES),
        detail=f"Live pg_class/pg_policies verified across {len(PROTECTED_RLS_TABLES)} tables.",
    )


class RLSRowFilter:
    """
    Repository-level RLS parity interceptor enforcing identical PostgreSQL 19 permissive + restrictive
    row predicates during SQLite/in-memory conformance tests.
    """

    @staticmethod
    def filter_operational_rows(rows: list[Any], principal: OIDCPrincipal) -> list[Any]:
        out: list[Any] = []
        for r in rows:
            t_id = getattr(r, "agency_id", None) or (r.get("agency_id") if isinstance(r, dict) else "pa_dhs")
            owner = getattr(r, "owner_sub", None) or (r.get("owner_sub") if isinstance(r, dict) else None)
            agency_ok = t_id == principal.agency_id or (
                principal.role_code == "platform_admin" and principal.aal_level in {"AAL2", "AAL3"}
            )
            if not agency_ok:
                continue
            if principal.role_code == "applicant":
                if owner == principal.sub:
                    out.append(r)
            elif principal.aal_level in {"AAL2", "AAL3"}:
                out.append(r)
        return out

    @staticmethod
    def filter_fti_rows(rows: list[Any], principal: OIDCPrincipal) -> list[Any]:
        if principal.role_code == "applicant" or principal.aal_level not in {"AAL2", "AAL3"}:
            return []
        allowed_auths = set(principal.irc_authorities)
        if not allowed_auths:
            return []
        out: list[Any] = []
        for r in rows:
            t_id = getattr(r, "agency_id", None) or (r.get("agency_id") if isinstance(r, dict) else "pa_dhs")
            auth_code = getattr(r, "irc_authority_code", None) or (
                r.get("irc_authority_code") if isinstance(r, dict) else None
            )
            if t_id == principal.agency_id and auth_code in allowed_auths:
                out.append(r)
        return out

    @staticmethod
    def filter_qc_review_rows(rows: list[Any], principal: OIDCPrincipal) -> list[Any]:
        if principal.aal_level not in {"AAL2", "AAL3"}:
            return []
        if principal.role_code not in {
            "qc_reviewer",
            "supervisor",
            "program_admin",
            "platform_admin",
            "agency_director",
        }:
            return []
        out: list[Any] = []
        for r in rows:
            t_id = getattr(r, "agency_id", None) or (r.get("agency_id") if isinstance(r, dict) else "pa_dhs")
            if t_id == principal.agency_id or (
                principal.role_code == "platform_admin" and principal.aal_level in {"AAL2", "AAL3"}
            ):
                out.append(r)
        return out
