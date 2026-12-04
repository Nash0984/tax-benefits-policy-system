"""Owner-only import, inspection and activation of source-policy records."""

from __future__ import annotations

import logging
from typing import Annotated, cast

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from policy_system.axiom_corpus import (
    AxiomCorpusError,
    CorpusCollection,
    get_axiom_corpus_source_file,
    list_axiom_corpus,
)
from policy_system.axiom_publication import (
    AxiomActivationReport,
    AxiomActivationRequest,
    AxiomPublicationConflict,
    AxiomPublicationService,
)
from policy_system.imported_source_routes import require_source_owner
from policy_system.staff_auth import StaffPrincipal

router = APIRouter()
logger = logging.getLogger(__name__)


@router.get("/api/v1/studio/axiom-corpus/storage")
def axiom_storage_status(
    request: Request,
    _principal: Annotated[StaffPrincipal, Depends(require_source_owner)],
) -> dict[str, object]:
    try:
        return cast(
            dict[str, object],
            request.app.state.service_provider()._repo.axiom_policy_store().status(),
        )
    except Exception:
        logger.error("axiom_storage_status_unavailable")
        raise HTTPException(
            503, "Axiom policy storage is unavailable. Check the configured database migrations.",
        ) from None


@router.post("/api/v1/studio/axiom-corpus/load")
def load_axiom_corpus(
    request: Request,
    _principal: Annotated[StaffPrincipal, Depends(require_source_owner)],
) -> dict[str, object]:
    try:
        result = request.app.state.service_provider()._repo.axiom_policy_store().import_corpus()
        logger.info("axiom_corpus_loaded", extra={"records": result["stored_records"]})
        return cast(dict[str, object], result)
    except AxiomPublicationConflict as exc:
        raise HTTPException(409, str(exc)) from None
    except Exception:
        logger.error("axiom_corpus_load_failed")
        raise HTTPException(
            503, "The full corpus could not be loaded; no partial import was committed.",
        ) from None


@router.post("/api/v1/studio/axiom-corpus/check", response_model=AxiomActivationReport)
def check_axiom_activation(
    body: AxiomActivationRequest,
    request: Request,
    principal: Annotated[StaffPrincipal, Depends(require_source_owner)],
) -> AxiomActivationReport:
    try:
        report, _ = AxiomPublicationService(
            request.app.state.service_provider()._repo,
        ).prepare(body, principal)
        return report
    except Exception:
        logger.error("axiom_activation_check_failed")
        raise HTTPException(503, "Rule activation validation could not be completed.") from None


@router.post("/api/v1/studio/axiom-corpus/activate", response_model=AxiomActivationReport)
def activate_axiom_rule(
    body: AxiomActivationRequest,
    request: Request,
    principal: Annotated[StaffPrincipal, Depends(require_source_owner)],
) -> AxiomActivationReport:
    try:
        report = AxiomPublicationService(
            request.app.state.service_provider()._repo,
        ).activate(body, principal)
        if not report.valid:
            raise HTTPException(422, report.model_dump(mode="json"))
        logger.info("axiom_rule_activated")
        return report
    except HTTPException:
        raise
    except AxiomPublicationConflict as exc:
        raise HTTPException(409, str(exc)) from None
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    except Exception:
        logger.error("axiom_rule_activation_failed")
        raise HTTPException(
            503, "Rule activation failed; no publication changes were committed.",
        ) from None


@router.get("/api/v1/studio/axiom-corpus")
def axiom_corpus_inventory(
    request: Request,
    _principal: Annotated[StaffPrincipal, Depends(require_source_owner)],
    collection: Annotated[
        CorpusCollection,
        Query(),
    ] = "registered",
    query: Annotated[str | None, Query(max_length=120)] = None,
    offset: Annotated[int, Query(ge=0, le=100_000)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> dict[str, object]:
    try:
        page = list_axiom_corpus(
            collection,
            query=query,
            offset=offset,
            limit=limit,
        )
        try:
            storage = request.app.state.service_provider()._repo.axiom_policy_store().status()
        except Exception:
            storage = {"status": "unavailable"}
        page["storage"] = storage
        publications = storage.get("current_publications", [])
        published = {
            (row["source_collection"], row["source_record_id"], row["source_digest"]): row
            for row in publications
        }
        for item in page["items"]:
            publication = published.get((
                item["collection"], item["item_id"], item["source_record_digest"],
            ))
            if publication:
                item["local_status"] = "locally_activated"
                item["local_publication"] = publication
                item["review_reasons"] = []
                item["fact_binding_status"] = "LOCALLY_VALIDATED"
                item["parameter_binding_status"] = "LOCALLY_VALIDATED"
                item["expression_status"] = "LOCALLY_VALIDATED"
        coverage = page["summary"]["working_eligibility_coverage"]
        coverage["locally_approved_rules"] = storage.get("current_published_rules")
        coverage["locally_published_rules"] = storage.get("current_published_rules")
        # Execution counts require an actual case evaluation, not a publication count.
        coverage["corpus_rules_executed_by_this_application"] = None
        coverage["status"] = (
            "locally_activated_rule_checks"
            if publications else "no_local_activations" if storage.get("status") != "unavailable"
            else "storage_unavailable"
        )
        coverage["reason"] = (
            "Stored corpus records and locally activated rule checks are separate counts. "
            "Activation does not establish complete program eligibility coverage."
        )
        page["summary"]["all_imported_policy_rule_and_parameter_records_pending"] = (
            False if publications else None if storage.get("status") == "unavailable" else True
        )
        return page
    except (AxiomCorpusError, AttributeError, KeyError, TypeError, ValueError):
        logger.error("axiom_corpus_integrity_validation_failed")
        raise HTTPException(
            status_code=503,
            detail="The packaged source corpus failed its integrity checks.",
        ) from None


@router.get("/api/v1/studio/axiom-corpus/source-file")
def axiom_corpus_source_file(
    _principal: Annotated[StaffPrincipal, Depends(require_source_owner)],
    source_path: Annotated[str, Query(min_length=1, max_length=512)],
) -> dict[str, object]:
    try:
        source_file = get_axiom_corpus_source_file(source_path)
    except (AxiomCorpusError, AttributeError, KeyError, TypeError, ValueError):
        logger.error("axiom_corpus_integrity_validation_failed")
        raise HTTPException(
            status_code=503,
            detail="The packaged source corpus failed its integrity checks.",
        ) from None
    if source_file is None:
        raise HTTPException(status_code=404, detail="The pinned source file was not found.")
    return source_file
