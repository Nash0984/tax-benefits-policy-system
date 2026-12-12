"""Public build metadata: the Git commit the host deployed, and nothing about configuration."""

from __future__ import annotations

import os

from fastapi import APIRouter

router = APIRouter()


@router.get("/api/build")
def api_build_info() -> dict[str, str | None]:
    """Reports the commit from Vercel (VERCEL_GIT_COMMIT_SHA) or Railway (RAILWAY_GIT_COMMIT_SHA)."""
    git_commit = (
        os.environ.get("VERCEL_GIT_COMMIT_SHA")
        or os.environ.get("RAILWAY_GIT_COMMIT_SHA")
        or None
    )
    return {
        "git_commit": git_commit,
        "status": "available" if git_commit is not None else "unavailable",
    }
