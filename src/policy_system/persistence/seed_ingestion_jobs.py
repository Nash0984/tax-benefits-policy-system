from __future__ import annotations

import json
from datetime import datetime, timedelta
from threading import RLock
from typing import Any


class SeedIngestionJobsMixin:
    """Thread-safe in-memory storage used by tests and explicit seed-mode runs."""

    ingestion_jobs: dict[str, dict[str, Any]]
    _ingestion_jobs_lock: RLock

    def upsert_document_ingestion_job(self, job_payload: dict[str, Any]) -> None:
        job_id = str(job_payload["job_id"])
        with self._ingestion_jobs_lock:
            self.ingestion_jobs[job_id] = json.loads(json.dumps(job_payload, default=str))

    def get_document_ingestion_job(self, job_id: str) -> dict[str, Any] | None:
        with self._ingestion_jobs_lock:
            item = self.ingestion_jobs.get(job_id)
            return dict(item) if item is not None else None

    def list_document_ingestion_jobs(
        self,
        *,
        agency_id: str | None = None,
    ) -> list[dict[str, Any]]:
        with self._ingestion_jobs_lock:
            return [
                dict(item)
                for item in self.ingestion_jobs.values()
                if agency_id is None or item.get("agency_id") == agency_id
            ]

    def claim_document_ingestion_jobs(
        self,
        *,
        worker_id: str,
        batch_size: int,
        now_utc: datetime,
        visibility_timeout_seconds: int,
    ) -> list[dict[str, Any]]:
        with self._ingestion_jobs_lock:
            candidates = sorted(
                (
                    item
                    for item in self.ingestion_jobs.values()
                    if (
                        item["status"] == "QUEUED"
                        and datetime.fromisoformat(item["next_attempt_at"]) <= now_utc
                    )
                    or (
                        item["status"] in {"EXTRACTING_VLM", "VERIFYING_CPSAT"}
                        and item.get("visibility_expires_at")
                        and datetime.fromisoformat(item["visibility_expires_at"]) <= now_utc
                    )
                ),
                key=lambda item: (int(item.get("priority", 100)), item["created_at"]),
            )
            claimed: list[dict[str, Any]] = []
            for item in candidates[:batch_size]:
                item["status"] = "EXTRACTING_VLM"
                item["attempt_count"] = int(item.get("attempt_count", 0)) + 1
                item["locked_by_worker"] = worker_id
                item["visibility_expires_at"] = (
                    now_utc + timedelta(seconds=visibility_timeout_seconds)
                ).isoformat()
                item["state_history"] = [*item.get("state_history", []), "EXTRACTING_VLM"]
                item["updated_at"] = now_utc.isoformat()
                claimed.append(json.loads(json.dumps(item, default=str)))
            return claimed
