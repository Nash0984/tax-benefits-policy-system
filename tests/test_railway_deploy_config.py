"""Railway deploys run the database setup before the new release starts."""

from __future__ import annotations

import json

from policy_system.settings import REPO_ROOT_DIR


def test_railway_runs_db_sync_before_each_deploy() -> None:
    config = json.loads((REPO_ROOT_DIR / "railway.json").read_text(encoding="utf-8"))
    assert config["deploy"]["preDeployCommand"] == ["policy-system db-sync"]
