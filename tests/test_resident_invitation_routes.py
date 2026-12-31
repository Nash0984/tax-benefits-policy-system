"""Supervisor-only API routes for resident upload invitations."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import UUID, uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from policy_system.work_a_case.staff_access import StaffPrincipal, require_staff_principal
from policy_system.work_a_case.staff_workspace.routes import create_staff_workspace_router


class FakeInvitationStore:
    def __init__(self) -> None:
        self.created: dict[str, object] | None = None
        self.revoked: dict[str, object] | None = None
        self.invitation_id = uuid4()
        self.created_at = datetime.now(UTC)
        self.expires_at = self.created_at + timedelta(days=7)

    def create(self, **kwargs: object) -> dict[str, object]:
        self.created = kwargs
        return {
            "invitation_id": str(self.invitation_id),
            "token": "A" * 43,
            "created_at": self.created_at,
            "expires_at": self.expires_at,
        }

    def list_active(self, **_kwargs: object) -> list[dict[str, object]]:
        return [
            {
                "invitation_id": str(self.invitation_id),
                "created_at": self.created_at,
                "expires_at": self.expires_at,
            },
        ]

    def revoke(self, **kwargs: object) -> bool:
        self.revoked = kwargs
        return True


def _app_for(principal: StaffPrincipal, store: FakeInvitationStore) -> FastAPI:
    app = FastAPI()
    app.state.oidc_runtime = SimpleNamespace(app_base_url="https://app.example.test")
    app.include_router(
        create_staff_workspace_router(
            service_provider=lambda: None,  # type: ignore[arg-type]
            invitation_store=store,  # type: ignore[arg-type]
        ),
    )
    app.dependency_overrides[require_staff_principal] = lambda: principal
    return app


def test_supervisor_can_issue_list_and_revoke_agency_invitation() -> None:
    store = FakeInvitationStore()
    principal = StaffPrincipal(
        subject="agency-supervisor",
        role="supervisor",
        organization_id="pa_dhs",
        aal_level="AAL2",
        amr=["mfa"],
        auth_time=100,
    )
    app = _app_for(principal, store)
    path = "/api/v1/staff/resident-upload-invitations"
    with TestClient(app, base_url="https://app.example.test") as client:
        created = client.post(path, json={"email": "resident@example.org"})
        assert created.status_code == 201
        body = created.json()
        assert body["invitation_id"] == str(store.invitation_id)
        assert body["invitation_url"] == (
            "https://app.example.test/auth/login?invite="
            f"{'A' * 43}&returnTo=%2Fdocuments"
        )
        assert "resident@example.org" not in created.text
        assert store.created == {
            "email": "resident@example.org",
            "agency_id": "pa_dhs",
            "created_by_subject": "agency-supervisor",
            "created_by_role": "supervisor",
            "aal_level": "AAL2",
        }

        listed = client.get(path)
        assert listed.status_code == 200
        assert listed.json()[0]["invitation_id"] == str(store.invitation_id)
        assert "email" not in listed.text.lower()

        revoked = client.delete(f"{path}/{store.invitation_id}")
        assert revoked.status_code == 204
        assert store.revoked == {
            "invitation_id": UUID(str(store.invitation_id)),
            "agency_id": "pa_dhs",
            "role": "supervisor",
            "aal_level": "AAL2",
            "subject": "agency-supervisor",
        }


def test_non_supervisor_cannot_manage_resident_invitations() -> None:
    store = FakeInvitationStore()
    principal = StaffPrincipal(
        subject="agency-reviewer",
        role="reviewer",
        organization_id="pa_dhs",
        aal_level="AAL2",
        amr=["mfa"],
        auth_time=100,
    )
    app = _app_for(principal, store)
    with TestClient(app, base_url="https://app.example.test") as client:
        response = client.get("/api/v1/staff/resident-upload-invitations")
    assert response.status_code == 403
