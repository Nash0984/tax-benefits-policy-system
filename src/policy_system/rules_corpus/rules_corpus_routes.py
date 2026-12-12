"""Owner-only routes to load, inspect and publish rules from the imported rules corpus.

The URL paths keep GitHub main's /api/v1/studio/axiom-corpus names so existing links and
clients keep working.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import TYPE_CHECKING, Annotated, Any, cast

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query

from policy_system.persistence.published_rules_repository import (
    PublishedRulesRepositoryProtocol,
)
from policy_system.policy_sources.imported_source_routes import (
    mark_private_no_store,
    require_source_owner,
)
from policy_system.rules_corpus.rule_publication import (
    RuleActivationReport,
    RuleActivationRequest,
    RulePublicationConflict,
    RulePublicationService,
)
from policy_system.rules_corpus.source_rule_corpus import (
    CorpusCollection,
    RulesCorpusError,
    get_rules_corpus_source_file,
    list_rules_corpus,
)
from policy_system.security.staff_principal import StaffPrincipal

if TYPE_CHECKING:
    from policy_system.interfaces.policy_service import PolicyService

logger = logging.getLogger(__name__)


def create_rules_corpus_router(service_provider: Callable[[], PolicyService]) -> APIRouter:
    """Build the corpus routes around the application's PolicyService provider."""
    router = APIRouter(dependencies=[Depends(mark_private_no_store)])

    def corpus_repository() -> PublishedRulesRepositoryProtocol:
        repo = service_provider()._repo
        if not isinstance(repo, PublishedRulesRepositoryProtocol):
            raise HTTPException(503, "Published rule storage is not available in this repository.")
        return repo

    @router.get("/api/v1/studio/axiom-corpus/storage")
    def published_rule_storage_status(
        _principal: Annotated[StaffPrincipal, Depends(require_source_owner)],
    ) -> dict[str, object]:
        try:
            return cast(
                dict[str, object],
                corpus_repository().published_rule_store().status(),
            )
        except Exception:
            logger.error("published_rule_storage_unavailable")
            raise HTTPException(
                503, "Published rule storage is unavailable. Check the configured database migrations.",
            ) from None

    @router.post("/api/v1/studio/axiom-corpus/load")
    def load_rules_corpus(
        _principal: Annotated[StaffPrincipal, Depends(require_source_owner)],
    ) -> dict[str, object]:
        try:
            result = corpus_repository().published_rule_store().import_corpus()
            logger.info("rules_corpus_loaded", extra={"records": result["stored_records"]})
            return cast(dict[str, object], result)
        except RulePublicationConflict as exc:
            raise HTTPException(409, str(exc)) from None
        except Exception:
            logger.error("rules_corpus_load_failed")
            raise HTTPException(
                503, "The full corpus could not be loaded; no partial import was committed.",
            ) from None

    @router.post("/api/v1/studio/axiom-corpus/check", response_model=RuleActivationReport)
    def check_rule_publication(
        body: RuleActivationRequest,
        principal: Annotated[StaffPrincipal, Depends(require_source_owner)],
    ) -> RuleActivationReport:
        try:
            report, _ = RulePublicationService(
                corpus_repository(),
            ).prepare(body, principal)
            return report
        except Exception:
            logger.error("rule_publication_check_failed")
            raise HTTPException(503, "Rule activation validation could not be completed.") from None

    @router.post("/api/v1/studio/axiom-corpus/activate", response_model=RuleActivationReport)
    def publish_corpus_rule(
        body: RuleActivationRequest,
        principal: Annotated[StaffPrincipal, Depends(require_source_owner)],
    ) -> RuleActivationReport:
        try:
            report = RulePublicationService(
                corpus_repository(),
            ).activate(body, principal)
            if not report.valid:
                raise HTTPException(422, report.model_dump(mode="json"))
            logger.info("corpus_rule_published")
            return report
        except HTTPException:
            raise
        except RulePublicationConflict as exc:
            raise HTTPException(409, str(exc)) from None
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
        except Exception:
            logger.error("corpus_rule_publication_failed")
            raise HTTPException(
                503, "Rule activation failed; no publication changes were committed.",
            ) from None

    @router.get("/api/v1/studio/axiom-corpus")
    def rules_corpus_inventory(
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
            page = list_rules_corpus(
                collection,
                query=query,
                offset=offset,
                limit=limit,
            )
            try:
                storage = corpus_repository().published_rule_store().status()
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
        except (RulesCorpusError, AttributeError, KeyError, TypeError, ValueError):
            logger.error("rules_corpus_integrity_check_failed")
            raise HTTPException(
                status_code=503,
                detail="The packaged source corpus failed its integrity checks.",
            ) from None

    @router.get("/api/v1/studio/axiom-corpus/source-file")
    def rules_corpus_source_file(
        _principal: Annotated[StaffPrincipal, Depends(require_source_owner)],
        source_path: Annotated[str, Query(min_length=1, max_length=512)],
    ) -> dict[str, object]:
        try:
            source_file = get_rules_corpus_source_file(source_path)
        except (RulesCorpusError, AttributeError, KeyError, TypeError, ValueError):
            logger.error("rules_corpus_integrity_check_failed")
            raise HTTPException(
                status_code=503,
                detail="The packaged source corpus failed its integrity checks.",
            ) from None
        if source_file is None:
            raise HTTPException(status_code=404, detail="The pinned source file was not found.")
        return source_file

    return router


def include_rules_corpus_routes(
    app: FastAPI, service_provider: Callable[[], PolicyService],
) -> None:
    """Add the corpus, imported-source and Policy Studio check routes to the application."""
    from fastapi.responses import HTMLResponse

    from policy_system.interfaces.web_ui_helpers import _build_jinja_env
    from policy_system.policy_sources.imported_source_routes import (
        create_imported_source_router,
    )
    from policy_system.policy_sources.policy_studio_routes import create_policy_studio_router

    env = _build_jinja_env()

    def render_page(template_name: str, context: dict[str, Any]) -> HTMLResponse:
        return HTMLResponse(env.get_template(template_name).render(**context))

    # The staff sign-in dependency reads the token verifier from here.
    app.state.oidc_verifier_provider = lambda: service_provider().oidc_verifier
    app.include_router(create_rules_corpus_router(service_provider))
    app.include_router(create_imported_source_router(service_provider, render_page))
    app.include_router(create_policy_studio_router(service_provider))
