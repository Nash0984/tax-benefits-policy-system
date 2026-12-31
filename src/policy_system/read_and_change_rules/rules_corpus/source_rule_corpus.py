"""Read-only access to the pinned source-rule corpus imported from the JAWN rules repository."""

from __future__ import annotations

import gzip
import hashlib
import json
from copy import deepcopy
from functools import lru_cache
from importlib.resources import files
from typing import Any, Literal, TypeGuard

CorpusCollection = Literal[
    "registered",
    "alternate_rules",
    "legacy_axioms",
    "formal_adapter",
    "parameters",
    "program_catalog",
    "parameter_files",
    "source_files",
]

_ARCHIVE_NAME = "source_rule_corpus.json.gz"
_MANIFEST_NAME = "source_rule_corpus_manifest.json"
_EXPECTED_REVISION = "09dbfa5f05ddbaca0f592a195bbfb7e6e6534947"
_MAX_PAGE_SIZE = 100


class RulesCorpusError(RuntimeError):
    """Raised when the packaged source corpus fails an integrity check."""


def _is_object(value: Any) -> TypeGuard[dict[str, Any]]:
    return isinstance(value, dict)


def _stable_json(value: Any) -> str:
    if isinstance(value, list):
        return "[" + ",".join(_stable_json(item) for item in value) + "]"
    if _is_object(value):
        return "{" + ",".join(
            json.dumps(key, ensure_ascii=False) + ":" + _stable_json(value[key])
            for key in sorted(value)
        ) + "}"
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _sha256(raw: bytes) -> str:
    return "sha256:" + hashlib.sha256(raw).hexdigest()


def _value_digest(value: Any) -> str:
    return _sha256(_stable_json(value).encode("utf-8"))


def _read_text_resource(name: str) -> str:
    return files("policy_system").joinpath("data", "rules_corpus", name).read_text(encoding="utf-8")


# The manifest names this one upstream privacy-scan field in the application's own words.
# The archive SHA-256 check binds the upstream field name; this comparison checks its value.
_PLAIN_MANIFEST_KEYS = {"sourceAgencyIdValues": "IdValues"}


def _manifest_matches(expected: Any, actual: Any) -> bool:
    """Compare a manifest section with the archive inventory, value for value."""
    if not (_is_object(expected) and _is_object(actual)):
        return bool(expected == actual)
    if len(expected) != len(actual):
        return False
    for (expected_key, expected_value), (actual_key, actual_value) in zip(
        expected.items(), actual.items(), strict=True,
    ):
        suffix = _PLAIN_MANIFEST_KEYS.get(expected_key)
        key_matches = (
            actual_key.endswith(suffix) if suffix is not None else expected_key == actual_key
        )
        if not key_matches or not _manifest_matches(expected_value, actual_value):
            return False
    return True


def _validate_corpus(corpus: dict[str, Any], manifest: dict[str, Any]) -> None:
    if corpus.get("importMetadata", {}).get("revision") != _EXPECTED_REVISION:
        raise RulesCorpusError("The packaged corpus does not match its pinned source revision.")

    inventory = corpus.get("inventorySummary")
    if not _is_object(inventory):
        raise RulesCorpusError("The packaged source inventory summary is missing.")
    for key, value in inventory.items():
        if not _manifest_matches(manifest.get(key), value):
            raise RulesCorpusError("The packaged corpus and inventory manifest disagree.")

    registry = corpus.get("registry")
    records = registry.get("records") if _is_object(registry) else None
    families = registry.get("families") if _is_object(registry) else None
    if not isinstance(records, list) or not isinstance(families, list):
        raise RulesCorpusError("The registered source records are missing.")
    if len(records) != 581 or len(families) != 56:
        raise RulesCorpusError("The registered source record totals do not reconcile.")

    source_keys: set[str] = set()
    for record in records:
        if not _is_object(record):
            raise RulesCorpusError("A registered source record is not an object.")
        source_key = record.get("sourceKey")
        payload = record.get("payload")
        if not isinstance(source_key, str) or source_key in source_keys or not _is_object(payload):
            raise RulesCorpusError("A registered source identity is missing or repeated.")
        source_keys.add(source_key)
        if _value_digest(payload) != record.get("sourceDigest"):
            raise RulesCorpusError("A registered source-record digest does not match its payload.")

    source_files = corpus.get("sourceFiles")
    if not isinstance(source_files, list):
        raise RulesCorpusError("The raw source-file archive is missing.")
    if len(source_files) != inventory.get("sourceFileCount"):
        raise RulesCorpusError("The raw source-file count does not match its inventory.")
    for source_file in source_files:
        if not _is_object(source_file):
            raise RulesCorpusError("A packaged source file entry is invalid.")
        content = source_file.get("content")
        if not isinstance(content, str):
            raise RulesCorpusError("A packaged source file is missing its raw content.")
        raw = content.encode("utf-8")
        if len(raw) != source_file.get("bytes") or _sha256(raw) != source_file.get("sha256"):
            raise RulesCorpusError("A packaged source-file digest does not match its content.")

    source_arrays = corpus.get("sourceArrays")
    if not _is_object(source_arrays):
        raise RulesCorpusError("The alternate rule representations are missing.")
    for group in source_arrays.values():
        if not _is_object(group) or not isinstance(group.get("families"), list):
            raise RulesCorpusError("An alternate source-family export is invalid.")
        for family in group["families"]:
            if not _is_object(family) or not isinstance(family.get("records"), list):
                raise RulesCorpusError("An alternate source-record family is invalid.")
            for record in family["records"]:
                if (
                    not _is_object(record)
                    or _value_digest(record.get("rawRecord")) != record.get("sourceRecordDigest")
                ):
                    raise RulesCorpusError("An alternate source-record digest is invalid.")

    parameter_sources = corpus.get("parameterSources")
    parameter_rows = (
        parameter_sources.get("yamlValueRows")
        if _is_object(parameter_sources)
        else None
    )
    if not isinstance(parameter_rows, list):
        raise RulesCorpusError("The parsed source parameter rows are missing.")
    if len(parameter_rows) != inventory["parameters"]["yamlValueRows"]:
        raise RulesCorpusError("The parsed source parameter total does not reconcile.")
    for parameter_row in parameter_rows:
        if (
            not _is_object(parameter_row)
            or _value_digest(parameter_row.get("rawRecord"))
            != parameter_row.get("sourceRecordDigest")
        ):
            raise RulesCorpusError("A parsed source-parameter digest is invalid.")


@lru_cache(maxsize=1)
def _load_corpus() -> dict[str, Any]:
    manifest = _load_manifest()
    try:
        archive = files("policy_system").joinpath("data", "rules_corpus", _ARCHIVE_NAME).read_bytes()
    except OSError as exc:
        raise RulesCorpusError("The packaged source corpus archive is unavailable.") from exc
    if _sha256(archive) != manifest.get("archiveSha256"):
        raise RulesCorpusError("The packaged corpus archive failed its SHA-256 check.")
    try:
        raw = gzip.decompress(archive)
    except (OSError, EOFError) as exc:
        raise RulesCorpusError("The packaged corpus archive could not be decompressed.") from exc
    if (
        _sha256(raw) != manifest.get("uncompressedContentSha256")
        or len(raw) != manifest.get("uncompressedBytes")
    ):
        raise RulesCorpusError("The unpacked corpus failed its content-integrity check.")
    try:
        corpus = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise RulesCorpusError("The unpacked corpus is not valid JSON.") from exc
    if not _is_object(corpus):
        raise RulesCorpusError("The unpacked corpus root must be an object.")
    try:
        _validate_corpus(corpus, manifest)
    except RulesCorpusError:
        raise
    except (AttributeError, KeyError, TypeError, ValueError) as exc:
        raise RulesCorpusError("The packaged source inventory has an invalid structure.") from exc
    return corpus


def _raw_fields(record: Any) -> dict[str, Any]:
    if not _is_object(record):
        return {}
    period = {
        key: record[key]
        for key in (
            "effectiveDate",
            "expirationDate",
            "effective_date",
            "expiration_date",
            "start_date",
            "end_date",
            "effective",
            "policyPeriod",
            "policy_period",
        )
        if key in record
    }
    return {
        "program_code": record.get("programCode", record.get("program_code")),
        "jurisdiction_code": record.get(
            "jurisdictionCode", record.get("jurisdiction_code")
        ),
        "rule_type": record.get("ruleType", record.get("rule_type")),
        "rule_name": record.get("ruleName", record.get("rule_name")),
        "citation": record.get("statutoryCitation", record.get("citation")),
        "z3_logic": record.get("z3Logic", record.get("z3_logic")),
        "period": period,
        "source_evidence": record.get(
            "sourceEvidence", record.get("source_evidence")
        ),
    }


def _pending_reasons(
    collection: CorpusCollection,
    record: Any,
    fields: dict[str, Any],
) -> list[str]:
    reasons = [
        "No local Owner approval or publication record exists for this imported item."
    ]
    if collection in {"registered", "alternate_rules", "legacy_axioms", "formal_adapter"}:
        reasons.append(
            "No locally approved mapping binds every rule symbol to typed facts "
            "or governed parameters."
        )
        if not fields.get("period"):
            reasons.append("This representation has no explicit effective or expiration period.")
        if not fields.get("source_evidence"):
            reasons.append(
                "No structured source-document evidence is attached; a citation "
                "still needs independent review."
            )
        if fields.get("z3_logic") in (None, ""):
            reasons.append("No executable expression is present in this representation.")
    elif collection == "parameters":
        reasons.append(
            "This parameter is not bound to a locally approved type, unit, "
            "program, and effective period."
        )
    return reasons


def _make_item(
    *,
    collection: CorpusCollection,
    source_path: str,
    export_name: str,
    ordinal: int,
    raw_record: Any,
    record_id: Any = None,
    record_digest: str | None = None,
    family: dict[str, Any] | None = None,
) -> dict[str, Any]:
    fields = _raw_fields(raw_record)
    family = family or {}
    stable_id = family.get("sourceKey") or (
        f"{source_path}#{export_name}[{ordinal}]"
        f"#{record_id if record_id is not None else 'no-id'}"
    )
    digest = record_digest or _value_digest(raw_record)
    is_rule_item = collection in {
        "registered",
        "alternate_rules",
        "legacy_axioms",
        "formal_adapter",
    }
    is_parameter_item = collection == "parameters"
    is_policy_item = is_rule_item or is_parameter_item
    if collection in {"source_files", "parameter_files"}:
        local_status = "source_evidence_only_not_published"
        source_classification = "supporting_source_file"
    elif collection == "program_catalog":
        local_status = "source_metadata_only_not_published"
        source_classification = "source_metadata_record"
    else:
        local_status = "pending_owner_review"
        source_classification = "pending_owner_review"
    item = {
        "item_id": str(stable_id),
        "collection": collection,
        "source_path": source_path,
        "export_name": export_name,
        "ordinal": ordinal,
        "source_record_id": record_id,
        "source_record_digest": digest,
        "source_id": family.get("sourceId"),
        "owner_product": family.get("ownerProduct"),
        "representation": family.get("representation", export_name),
        "program_code": fields["program_code"] or family.get("programCode"),
        "jurisdiction_code": (
            fields["jurisdiction_code"] or family.get("jurisdictionCode")
        ),
        "rule_type": fields["rule_type"],
        "rule_name": fields["rule_name"],
        "citation": fields["citation"],
        "z3_logic": fields["z3_logic"],
        "period": fields["period"],
        "source_evidence": fields["source_evidence"],
        "source_claimed_status": (
            raw_record.get("status") if _is_object(raw_record) else None
        ),
        "local_status": local_status,
        "source_classification": source_classification,
        "evaluation_status": "NOT_EVALUATED" if is_policy_item else "NOT_APPLICABLE",
        "fact_binding_status": "NOT_ASSESSED" if is_rule_item else "NOT_APPLICABLE",
        "parameter_binding_status": (
            "NOT_ASSESSED"
            if is_rule_item
            else "NOT_LOCALLY_BOUND"
            if is_parameter_item
            else "NOT_APPLICABLE"
        ),
        "expression_status": (
            "NOT_APPLICABLE"
            if not is_rule_item
            else (
                "MISSING_EXPRESSION"
                if fields["z3_logic"] in (None, "")
                else "NOT_VALIDATED_PENDING_SYMBOL_BINDINGS"
            )
        ),
        "solver_outcome": "NOT_RUN" if is_rule_item else "NOT_APPLICABLE",
        "solver_timeout_status": "NOT_RUN" if is_rule_item else "NOT_APPLICABLE",
        "eligibility_status": "NOT_EVALUATED" if is_rule_item else "NOT_APPLICABLE",
        "review_reasons": (
            _pending_reasons(collection, raw_record, fields)
            if is_policy_item
            else []
        ),
        "raw_record": raw_record,
    }
    return item


def _registered_items(corpus: dict[str, Any]) -> list[dict[str, Any]]:
    records = corpus["registry"]["records"]
    by_id: dict[str, list[dict[str, Any]]] = {}
    by_digest: dict[str, list[dict[str, Any]]] = {}
    for record in records:
        by_id.setdefault(record["id"], []).append(record)
        by_digest.setdefault(record["sourceDigest"], []).append(record)

    items: list[dict[str, Any]] = []
    for ordinal, record in enumerate(records):
        family = {
            "sourceKey": record["sourceKey"],
            "sourceId": record["sourceId"],
            "ownerProduct": record["ownerProduct"],
            "representation": record["representation"],
            "programCode": record["programCode"],
            "jurisdictionCode": record["jurisdictionCode"],
        }
        item = _make_item(
            collection="registered",
            source_path=record["sourcePath"],
            export_name=record["exportName"],
            ordinal=ordinal,
            raw_record=record["payload"],
            record_id=record["id"],
            record_digest=record["sourceDigest"],
            family=family,
        )
        if len(by_id[record["id"]]) > 1:
            item["source_classification"] = (
                "pending_divergent_identity_group"
                if len({row["sourceDigest"] for row in by_id[record["id"]]}) > 1
                else "pending_identical_identity_group"
            )
        elif len(by_digest[record["sourceDigest"]]) > 1:
            item["source_classification"] = "pending_identical_payload_group"
        if len(by_id[record["id"]]) > 1:
            item["related_items"] = [
                {
                    "item_id": row["sourceKey"],
                    "collection": "registered",
                    "source_path": row["sourcePath"],
                    "export_name": row["exportName"],
                    "source_record_digest": row["sourceDigest"],
                }
                for row in by_id[record["id"]]
            ]
            item["duplicate_group_id"] = _value_digest(
                sorted(row["sourceKey"] for row in by_id[record["id"]])
            )
        logic = str(record.get("z3Logic") or "")
        if "(declare-" in logic:
            item["expression_status"] = "DECLARED_FRAGMENT_NOT_VALIDATED"
        items.append(item)
    return items


def _array_items(
    *,
    collection: CorpusCollection,
    source_path: str,
    export_name: str,
    records: list[Any],
    family: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    return [
        _make_item(
            collection=collection,
            source_path=source_path,
            export_name=export_name,
            ordinal=ordinal,
            raw_record=record,
            record_id=(
                record.get("id")
                if _is_object(record) and isinstance(record.get("id"), str)
                else None
            ),
            family=family,
        )
        for ordinal, record in enumerate(records)
    ]


@lru_cache(maxsize=1)
def _items_by_collection() -> dict[CorpusCollection, list[dict[str, Any]]]:
    corpus = _load_corpus()
    result: dict[CorpusCollection, list[dict[str, Any]]] = {
        "registered": _registered_items(corpus),
        "alternate_rules": [],
        "legacy_axioms": [],
        "formal_adapter": [],
        "parameters": [],
        "program_catalog": [],
        "parameter_files": [],
        "source_files": [],
    }

    for source_name, group in corpus["sourceArrays"].items():
        for family in group["families"]:
            for record in family["records"]:
                result["alternate_rules"].append(
                    _make_item(
                        collection="alternate_rules",
                        source_path=record["sourcePath"],
                        export_name=record["exportName"],
                        ordinal=record["ordinal"],
                        raw_record=record["rawRecord"],
                        record_id=record["sourceRecordId"],
                        record_digest=record["sourceRecordDigest"],
                        family={
                            "representation": source_name,
                            "sourceKey": (
                                f"sourceArrays/{source_name}:"
                                f"{record['sourcePath']}#{record['exportName']}"
                                f"[{record['ordinal']}]#{record['sourceRecordId']}"
                            ),
                        },
                    )
                )

    for family in corpus["legacyFormalRules"]["arrays"]:
        result["legacy_axioms"].extend(
            _array_items(
                collection="legacy_axioms",
                source_path="source/api/db/authority/sources/seedZ3FormalRules.ts",
                export_name=family["exportName"],
                records=family["records"],
            )
        )

    enrichments = corpus["legacyFormalRules"]["axiomEnrichments"]
    if _is_object(enrichments):
        for ordinal, (record_id, record) in enumerate(sorted(enrichments.items())):
            result["legacy_axioms"].append(
                _make_item(
                    collection="legacy_axioms",
                    source_path="source/api/db/authority/sources/seedZ3FormalRules.ts",
                    export_name="AXIOM_ENRICHMENTS",
                    ordinal=ordinal,
                    raw_record=record,
                    record_id=record_id,
                )
            )

    hr_source = corpus["legacyFormalRules"]["hrOneStatutorySource"]
    result["legacy_axioms"].append(
        _make_item(
            collection="legacy_axioms",
            source_path="source/api/db/authority/sources/seedZ3FormalRules.ts",
            export_name="hrOneStatutorySource",
            ordinal=0,
            raw_record=hr_source,
            record_id=(
                hr_source.get("id") if _is_object(hr_source) else "hrOneStatutorySource"
            ),
        )
    )

    result["formal_adapter"].extend(
        _array_items(
            collection="formal_adapter",
            source_path="source/api/db/authority/formalEligibilityRules.ts",
            export_name="FORMAL_ELIGIBILITY_RULES",
            records=corpus["legacyFormalRules"]["formalAdapterRecords"],
        )
    )
    for family in corpus["unregisteredHighGap"]:
        result["alternate_rules"].extend(
            _array_items(
                collection="alternate_rules",
                source_path="source/api/db/authority/sources/axiomData/high-gap-candidates.rules.ts",
                export_name=family["exportName"],
                records=family["records"],
                family={"representation": "high_gap_candidate_export"},
            )
        )

    for family in corpus["parameterSources"]["arrays"]:
        result["parameters"].extend(
            _array_items(
                collection="parameters",
                source_path=(
                    "source/api/db/authority/sources/seedProgramParameters.ts"
                ),
                export_name=family["exportName"],
                records=family["records"],
            )
        )

    for parameter_row in corpus["parameterSources"]["yamlValueRows"]:
        result["parameters"].append(
            _make_item(
                collection="parameters",
                source_path=parameter_row["sourcePath"],
                export_name=parameter_row["parameterKey"],
                ordinal=parameter_row["ordinal"],
                raw_record=parameter_row["rawRecord"],
                record_id=parameter_row["ordinal"],
                record_digest=parameter_row["sourceRecordDigest"],
            )
        )

    for family in corpus["jurisdictionProgramCatalog"]:
        result["program_catalog"].extend(
            _array_items(
                collection="program_catalog",
                source_path=(
                    "source/api/db/authority/sources/seedAllStatePrograms.ts"
                ),
                export_name=family["exportName"],
                records=family["records"],
            )
        )

    source_file_hashes = {
        item["path"]: item["sha256"] for item in corpus["sourceFiles"]
    }
    for ordinal, source_file in enumerate(corpus["parameterSources"]["rawFiles"]):
        result["parameter_files"].append(
            _make_item(
                collection="parameter_files",
                source_path=source_file["path"],
                export_name="raw_parameter_source_file",
                ordinal=ordinal,
                raw_record={
                    "path": source_file["path"],
                    "sha256": source_file_hashes.get(source_file["path"]),
                    "content_bytes": len(source_file["content"].encode("utf-8")),
                },
                record_id=source_file["path"],
                record_digest=source_file_hashes.get(source_file["path"]),
            )
        )

    for ordinal, source_file in enumerate(corpus["sourceFiles"]):
        result["source_files"].append(
            _make_item(
                collection="source_files",
                source_path=source_file["path"],
                export_name="pinned_source_file",
                ordinal=ordinal,
                raw_record={
                    "path": source_file["path"],
                    "bytes": source_file["bytes"],
                    "sha256": source_file["sha256"],
                },
                record_id=source_file["path"],
                record_digest=source_file["sha256"],
            )
        )

    related_groups: dict[str, list[dict[str, Any]]] = {}
    for collection, items in result.items():
        if collection in {"parameter_files", "source_files"}:
            continue
        for item in items:
            related_groups.setdefault(item["source_record_digest"], []).append(item)
    for group in related_groups.values():
        if len(group) < 2:
            continue
        related = [
            {
                "item_id": item["item_id"],
                "collection": item["collection"],
                "source_path": item["source_path"],
                "export_name": item["export_name"],
                "source_record_digest": item["source_record_digest"],
            }
            for item in group
        ]
        group_id = _value_digest(sorted(item["item_id"] for item in group))
        for item in group:
            combined = {
                (entry["collection"], entry["item_id"]): entry
                for entry in item.get("related_items", []) + related
            }
            item["related_items"] = list(combined.values())
            item["identical_payload_group_id"] = group_id
            item.setdefault("duplicate_group_id", group_id)
            if item["source_classification"] == "pending_owner_review":
                item["source_classification"] = "pending_identical_payload_group"

    return result


def rules_corpus_summary() -> dict[str, Any]:
    corpus = _load_corpus()
    inventory = corpus["inventorySummary"]
    legacy_rows = (
        inventory["legacy"]["axiomArrayRecords"]
        + inventory["legacy"]["axiomEnrichmentEntries"]
        + int(bool(corpus["legacyFormalRules"]["hrOneStatutorySource"]))
    )
    return {
        "source": {
            "repository": corpus["importMetadata"]["repository"],
            "revision": corpus["importMetadata"]["revision"],
            "commit_date": corpus["importMetadata"]["commitDate"],
            "source_owner_product": corpus["importMetadata"]["sourceOwnerProduct"],
            "archive_sha256": _load_manifest()["archiveSha256"],
        },
        "import_completeness": {
            "pinned_repository_source_files": inventory["sourceFileCount"],
            "alternate_rule_records": sum(
                group["records"] for group in inventory["otherRuleRepresentations"].values()
            ),
            "high_gap_representation_records": inventory["legacy"]["highGapRepresentations"][
                "representationRowsAcrossBothExports"
            ],
            "formal_adapter_records": inventory["legacy"]["formalAdapterRecords"],
            "legacy_imported_records": legacy_rows,
            "legacy_rule_rows": inventory["legacy"]["axiomArrayRecords"],
            "legacy_enrichment_entries": inventory["legacy"]["axiomEnrichmentEntries"],
            "parameter_records": (
                inventory["parameters"]["yamlValueRows"]
                + inventory["parameters"]["seedParameterRows"]
            ),
            "parameter_source_file_count": len(corpus["parameterSources"]["rawFiles"]),
            "registered_families": inventory["registered"]["families"],
            "registered_records": inventory["registered"]["records"],
            "parameter_yaml_value_rows": inventory["parameters"]["yamlValueRows"],
            "parameter_index_claimed_rows": inventory["parameters"]["yamlIndexClaimedRows"],
            "program_catalog_rows": inventory["programCatalogRows"],
            "high_gap_rule_rows": inventory["legacy"]["highGapRepresentations"][
                "highGapAxioms"
            ],
            "high_gap_new_candidate_rows": inventory["legacy"][
                "highGapRepresentations"
            ]["highGapNewCandidates"],
            "high_gap_representation_rows": inventory["legacy"][
                "highGapRepresentations"
            ]["representationRowsAcrossBothExports"],
            "source_database_catalog": (
                "not queried; the Owner chose not to restore the archived source database"
            ),
            "source_database_approval_records": "not available for local approval",
        },
        "working_eligibility_coverage": {
            "locally_approved_rules": inventory["localDisposition"]["approved"],
            "locally_published_rules": inventory["localDisposition"]["published"],
            "corpus_rules_executed_by_this_application": inventory["localDisposition"][
                "solverExecutionCoverage"
            ],
            "evaluation_status": "NOT_EVALUATED",
            "fact_binding_status": "NOT_ASSESSED",
            "parameter_binding_status": "NOT_ASSESSED",
            "unsupported_expression_status": "NOT_ASSESSED",
            "solver_outcome": "NOT_RUN",
            "solver_timeout_status": "NOT_RUN",
            "eligibility_status": "NOT_EVALUATED",
            "differing_source_record_groups": inventory["registered"]["differentPayloadGroups"],
            "status": "none",
            "reason": inventory["localDisposition"]["reason"],
        },
        "source_runtime_gaps": {
            "registered_records_without_explicit_effective_date": inventory[
                "registered"
            ]["undated"],
            "registered_records_without_structured_source_evidence": inventory["registered"][
                "structuredEvidenceMissing"
            ],
            "registered_records_with_empty_expression": inventory[
                "registered"
            ]["emptyLogicRecords"],
            "registered_records_with_source_status": inventory["registered"][
                "sourceStatusDeclared"
            ],
            "upstream_tier_zero_fields_not_used_as_local_approval": inventory["registered"][
                "upstreamOwnerTierZeroClaims"
            ],
            "legacy_formal_adapter_validation": inventory["legacy"]["formalAdapterValidation"],
            "repeated_id_groups_with_different_payloads": inventory["registered"][
                "differentPayloadIds"
            ],
            "parameter_yaml_index_difference": inventory["parameterYamlIndexMismatch"],
        },
        "all_imported_policy_rule_and_parameter_records_pending": True,
        "source_files_and_program_catalog_are_nonoperative": True,
    }


@lru_cache(maxsize=1)
def _load_manifest() -> dict[str, Any]:
    try:
        manifest = json.loads(_read_text_resource(_MANIFEST_NAME))
    except (OSError, json.JSONDecodeError) as exc:
        raise RulesCorpusError(
            "The packaged inventory manifest is unavailable or invalid."
        ) from exc
    if not _is_object(manifest):
        raise RulesCorpusError("The corpus inventory manifest must be an object.")
    return manifest


def list_rules_corpus(
    collection: CorpusCollection,
    *,
    query: str | None = None,
    offset: int = 0,
    limit: int = 50,
) -> dict[str, Any]:
    if offset < 0:
        raise ValueError("offset must be nonnegative.")
    if not 1 <= limit <= _MAX_PAGE_SIZE:
        raise ValueError(f"limit must be between 1 and {_MAX_PAGE_SIZE}.")

    rows = _items_by_collection()[collection]
    normalized_query = (query or "").strip().casefold()
    if normalized_query:
        rows = [
            row
            for row in rows
            if normalized_query in _stable_json(row).casefold()
        ]
    return deepcopy({
        "summary": rules_corpus_summary(),
        "collection": collection,
        "query": normalized_query,
        "offset": offset,
        "limit": limit,
        "total": len(rows),
        "items": rows[offset : offset + limit],
    })


def get_rules_corpus_source_file(source_path: str) -> dict[str, Any] | None:
    for source_file in _load_corpus()["sourceFiles"]:
        if source_file["path"] == source_path:
            return {
                "source_path": source_path,
                "bytes": source_file["bytes"],
                "sha256": source_file["sha256"],
                "content": source_file["content"],
            }
    return None


def get_rules_corpus_item(
    collection: CorpusCollection, item_id: str,
) -> dict[str, Any] | None:
    """Return an independent exact-identity record, not a fuzzy search match."""
    for item in _items_by_collection()[collection]:
        if item["item_id"] == item_id:
            return deepcopy(item)
    return None


def rules_corpus_records() -> list[dict[str, Any]]:
    """Full integrity-checked import, including every nonoperative representation."""
    records = deepcopy([
        item for collection in _items_by_collection().values() for item in collection
    ])
    source_files = {
        source_file["path"]: source_file for source_file in _load_corpus()["sourceFiles"]
    }
    for record in records:
        if record["collection"] in {"source_files", "parameter_files"}:
            record["source_file"] = deepcopy(source_files[record["source_path"]])
    return records
