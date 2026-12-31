#!/usr/bin/env python3
"""Plain Language Public Benefits Glossary v4: engine, validator, and CLI.

Reads the normalized v4 tables in schema/ (jurisdictions, entries, bindings,
parameters) and the shared checker rules in lint_spec.json. Eliminates bespoke
jurisdiction override tables and prose-baked parameter numbers, and adds
jurisdiction-aware and effective-date-aware text checking plus multi-source
staleness verification.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import math
import re
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

HERE = Path(__file__).parent
PAGE_NAME = "plain-language-public-benefits-glossary-v4.html"
ENGINE_NAME = "lint_engine.js"

# Manifest key order is the bundle order: bundle_sha256 is the SHA-256 of these
# six schema files concatenated in this exact order.
SCHEMA_FILES = (
    "jurisdictions.json",
    "entries.json",
    "bindings.json",
    "parameters.json",
    "lint_spec.json",
    "golden_lint_vectors.json",
)

AUDIENCES = ("resident", "staff")
HOW_AGENCIES_WORK_DOMAINS = (
    "Budget, Cost & Audit",
    "Data Matching & Verification",
    "Government Technology & Systems",
    "Procurement & Contracts",
    "State Benefit Systems",
)
OFFICIAL_NON_GOV_STATE_HOSTS = ("www.myflfamilies.com",)
CHECKER_ACTIONS = ("replace_or_explain", "keep_and_explain")
BINDING_ROLES = ("primary", "jurisdiction_agency", "jurisdiction_statute", "federal_enabling")
PROGRAM_CONTEXTS = (
    "SNAP",
    "MEDICAID_CHIP",
    "TANF",
    "LIHEAP",
    "WIC",
    "HOUSING",
    "CHILD_CARE",
    "SSI",
    "TAX",
    "ACA",
    "GENERAL",
)

INFRASTRUCTURE_HOST_MARKERS = ("azureedge", "cloudfront", "akamai", "unpkg", "jsdelivr", "tailwindcss")

ENGINE_REFERENCE_RX = re.compile(
    r"\b(?:load|loads|loaded|loading)\b(?:\s+\w+){0,4}\s+from\b|effective-dated|rule tables?|data tables?|rule files?|tax-year tables?|QC tables?|fiscal-year rule|loaded from rules",
    re.IGNORECASE,
)

# Build-only metadata stripped when inlining schema data into the standalone HTML page.
PAGE_INTERNAL_FIELDS = ("source_adapter", "api_endpoint", "banned_ui_patterns", "fr_document_number")

FEDERAL_HOSTS = (
    "www.ecfr.gov",
    "www.law.cornell.edu",
    "www.govinfo.gov",
    "www.federalregister.gov",
    "www.irs.gov",
    "www.fns.usda.gov",
    "www.fna.usda.gov",
    "www.ssa.gov",
    "fns-prod.azureedge.us",
    "aspe.hhs.gov",
    "www.usda.gov",
    "www.medicaid.gov",
    "digital.gov",
    "supreme.justia.com",
    "www.courtlistener.com",
)

PROSE_THRESHOLD_PATTERNS = (
    (re.compile(r"\$\s*\d"), "hardcoded dollar amount"),
    (re.compile(r"\b\d+(?:\.\d+)?\s*(?:%|percent\b)", re.IGNORECASE), "hardcoded percentage threshold"),
    (re.compile(r"\b(?:age|ages|under|over)\s+\d{1,2}\b(?!\s*(?:CFR|U\.S\.C\.))", re.IGNORECASE), "hardcoded age cutoff"),
    (re.compile(r"\b\d{1,2}\s*-\s*\d{1,2}\s*(?:years?|months?|days?|hours?)\b", re.IGNORECASE), "hardcoded numeric range"),
    (re.compile(r"\b\d+\s+(?:calendar\s+)?(?:days?|months?|weeks?|hours?|years?)\b", re.IGNORECASE), "hardcoded duration threshold"),
)

BANNED_PUBLIC_WORD_HASHES = frozenset({
    "dbf954b4f448fb2d2d36aab72f8e684eff282cc795bff1bdbad7d280f57ac683",
    "06475b19a793e3275ace50a8a3b7447dd809f984bdfaff58cf38ca306b27ce37",
    "35288adc70200689015b350fa40bd50c0d2e530cea58b79437bf3360c25105cd",
    "ff2e963ff6d0c33aae94a7f823b6e2bf7358004063f4275ba525539cb6ec6734",
    "410f81789be77b5b6ede33636673a77ac4ea4101295ed56682a5ea6176a00221",
    "47d1607efc92e4e3b765be65c7ec2ac063524455d36ae201aec7cccd4a6e431e",
    "98650c35cd5ea2afde8468b6d1866d3de00c715eb34044136bc3aad5c9b7b3db",
    "b3cc0475bb78a5026098858e9889acf666d31062d513d303314eca31d36e72f2",
    "e9da86d351cf9a7642d8c50195c3f466220911a15c177809bd1161a51e8c5f24",
    "056e22b6f7137dc52366f06996398ea6079e406189f4cd351e5844f5ff8c1ff2",
})

PRIVATE_HOST_RX = re.compile(r"(?:docs|drive)\.google\.com", re.IGNORECASE)
PLACEHOLDER_RX = re.compile(r"\{[a-z0-9_]+\}")


class SourceApiUnavailableError(RuntimeError):
    """Raised when a live primary-source API cannot be reached."""


class EcfrUnavailableError(SourceApiUnavailableError):
    """Raised when the live eCFR API cannot be reached."""


_CFR_LABEL = re.compile(r"^(\d+) CFR (?:Part (\d+)|(\d+)\.(\d+)[a-z]?)")
_USC_LABEL = re.compile(r"^(\d+) U\.S\.C\. (\d+[A-Za-z]*(?:-\d+)?)")
_PL_LABEL = re.compile(r"P\.L\. (\d+)-(\d+)")
_PUB_LABEL = re.compile(r"^IRS Publication (\d+)")


def expected_authority_problems(binding: dict[str, Any]) -> list[str]:
    """Checks that a binding's citation label, structured fields, and URL name the same authority."""
    label = str(binding.get("citation_label", ""))
    url = str(binding.get("authority_url", ""))
    atype = binding.get("authority_type")
    bid = binding.get("binding_id", "?")
    problems: list[str] = []

    if atype == "cfr":
        m = _CFR_LABEL.match(label)
        if not m:
            return [f"Binding '{bid}' CFR label '{label}' is not in 'T CFR S.s' or 'T CFR Part P' form"]
        title = m.group(1)
        if f"/title-{title}/" not in url:
            problems.append(f"Binding '{bid}' label names title {title} but URL '{url}' does not")
        if m.group(2):
            part = m.group(2)
            if not re.search(rf"/part-{part}(?:/|\?|$)", url) or "/section-" in url:
                problems.append(f"Binding '{bid}' label names Part {part} but URL '{url}' is not that Part")
            if binding.get("cfr_section"):
                problems.append(f"Binding '{bid}' cites a whole Part but sets cfr_section")
            if str(binding.get("cfr_part")) != part:
                problems.append(f"Binding '{bid}' cfr_part does not match label Part {part}")
        else:
            part, sec = m.group(3), f"{m.group(3)}.{m.group(4)}"
            if not url.endswith(f"/section-{sec}") and f"/section-{sec}#" not in url:
                problems.append(f"Binding '{bid}' label names section {sec} but URL '{url}' does not end at that section")
            if f"/part-{part}/" not in url:
                problems.append(f"Binding '{bid}' label names Part {part} but URL '{url}' does not")
            if str(binding.get("cfr_section")) != sec or str(binding.get("cfr_part")) != part:
                problems.append(f"Binding '{bid}' cfr_part/cfr_section do not match label section {sec}")
        if str(binding.get("cfr_title")) != title:
            problems.append(f"Binding '{bid}' cfr_title does not match label title {title}")
    elif atype == "usc":
        m = _USC_LABEL.match(label)
        if not m:
            return [f"Binding '{bid}' U.S.C. label '{label}' is not in 'T U.S.C. S' form"]
        title, sec = m.group(1), m.group(2)
        if not re.search(rf"/uscode/text/{title}/{sec}(?:#|$)", url):
            problems.append(f"Binding '{bid}' label names {title} U.S.C. {sec} but URL '{url}' does not")
        if str(binding.get("usc_title")) != title or str(binding.get("usc_section")) != sec:
            problems.append(f"Binding '{bid}' usc_title/usc_section do not match label {title} U.S.C. {sec}")
    elif atype == "public_law":
        m = _PL_LABEL.search(label)
        if not m or f"PLAW-{m.group(1)}publ{m.group(2)}" not in url:
            problems.append(f"Binding '{bid}' public law label '{label}' and URL '{url}' do not match")
    elif atype == "irs_pub":
        m = _PUB_LABEL.match(label)
        if not m or not url.endswith(f"/p{m.group(1)}.pdf"):
            problems.append(f"Binding '{bid}' IRS publication label '{label}' and URL '{url}' do not match")
    return problems


def _label_core(label: str) -> str | None:
    m = _CFR_LABEL.match(label)
    if m:
        return f"Part {m.group(2)}" if m.group(2) else f"{m.group(3)}.{m.group(4)}"
    m = _USC_LABEL.match(label)
    if m:
        return m.group(2)
    m = _PL_LABEL.search(label)
    if m:
        return f"{m.group(1)}-{m.group(2)}"
    m = _PUB_LABEL.match(label)
    if m:
        return m.group(1)
    return None


_MONTH_NAMES = (
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December"
)


def format_plain_date(iso: str) -> str:
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})$", str(iso))
    if not m or not 1 <= int(m.group(2)) <= 12:
        return str(iso)
    return f"{_MONTH_NAMES[int(m.group(2)) - 1]} {int(m.group(3))}, {m.group(1)}"


def format_currency(amount: int | float) -> str:
    if isinstance(amount, float) and not amount.is_integer():
        whole = int(math.floor(abs(amount)))
        cents = int(round((abs(amount) - whole) * 100))
        sign = "-" if amount < 0 else ""
        return f"{sign}${whole:,}.{cents:02d}"
    return f"${int(round(amount)):,}"


def format_household_schedule(values_by_size: dict[str, Any], per_added: int | float | None) -> str:
    sizes = sorted(values_by_size.keys(), key=lambda k: int(k))
    parts = [f"{k} {'person' if k == '1' else 'people'} {format_currency(values_by_size[k])}" for k in sizes]
    if per_added is not None:
        parts.append(f"each added person {format_currency(per_added)}")
    return "; ".join(parts)


def render_template_string(template: str, ctx: dict[str, Any]) -> str:
    def _sub(m: re.Match[str]) -> str:
        key = m.group(0)[1:-1]
        if key not in ctx:
            raise KeyError(f"Missing template placeholder '{key}'")
        return str(ctx[key])
    return PLACEHOLDER_RX.sub(_sub, template)


class GlossaryRepositoryV4:
    def __init__(self, schema_dir: str | Path | None = None) -> None:
        base = Path(schema_dir) if schema_dir else HERE / "schema"
        self.schema_dir = base
        self.jurisdictions: list[dict[str, Any]] = json.loads((base / "jurisdictions.json").read_text(encoding="utf-8"))
        self.entries: list[dict[str, Any]] = json.loads((base / "entries.json").read_text(encoding="utf-8"))
        self.bindings: list[dict[str, Any]] = json.loads((base / "bindings.json").read_text(encoding="utf-8"))
        self.parameters: list[dict[str, Any]] = json.loads((base / "parameters.json").read_text(encoding="utf-8"))
        self.lint_spec: dict[str, Any] = json.loads((base / "lint_spec.json").read_text(encoding="utf-8"))
        self.manifest: dict[str, Any] = json.loads((base / "manifest.json").read_text(encoding="utf-8"))
        self.reindex()

    def reindex(self) -> None:
        self.jurisdictions_by_code = {j["jurisdiction_code"]: j for j in self.jurisdictions}
        self.entries_by_id = {e["entry_id"]: e for e in self.entries}
        self.bindings_by_entry: dict[str, list[dict[str, Any]]] = {}
        for b in self.bindings:
            self.bindings_by_entry.setdefault(b["entry_id"], []).append(b)
        self.replacements_index: dict[tuple[str, str], list[dict[str, Any]]] = {}
        for e in self.entries:
            rep = e.get("replaces_entry_id")
            if rep:
                self.replacements_index.setdefault((rep, e["jurisdiction_code"]), []).append(e)
        self.params_by_key = {p["param_key"]: p for p in self.parameters}

    def validate_all(self) -> list[str]:
        from policy_system.work_a_case.notices.glossary_linter import (
            _check_prose_hygiene,
            compute_readability_v4,
            public_text_problems,
        )

        errors: list[str] = []

        # 0. Forbid legacy bespoke override files in v4 schema
        if (self.schema_dir / "jurisdiction_overrides.json").exists():
            errors.append("Legacy jurisdiction_overrides.json found in v4 schema; use first-class entries.json")

        # 1. Manifest hashes & version
        files = self.manifest.get("files", {})
        if tuple(files.keys()) != SCHEMA_FILES:
            errors.append(f"manifest files must list {SCHEMA_FILES} in that order")
        bundle = hashlib.sha256()
        for fname, expected_sha in files.items():
            fpath = self.schema_dir / fname
            if not fpath.exists():
                errors.append(f"manifest missing file on disk: {fname}")
                continue
            raw = fpath.read_bytes()
            bundle.update(raw)
            actual_sha = hashlib.sha256(raw).hexdigest()
            if actual_sha != expected_sha:
                errors.append(f"SHA-256 mismatch for {fname}: expected {expected_sha}, got {actual_sha}")
        if bundle.hexdigest() != self.manifest.get("bundle_sha256"):
            errors.append(f"bundle_sha256 mismatch: expected {self.manifest.get('bundle_sha256')}, got {bundle.hexdigest()}")
        if self.manifest.get("schema_version") != "4.0.0" or self.lint_spec.get("schema_version") != "4.0.0":
            errors.append("schema_version must be '4.0.0' in both manifest.json and lint_spec.json")

        # Spanish preposition contraction rule
        for item in self.lint_spec.get("inflected_substitutions_es", []):
            kind = item.get("grammar")
            if kind not in ("preposition", "verb_phrase", "fixed_phrase"):
                errors.append(f"Spanish swap '{item['from']}' needs grammar: preposition, verb_phrase, or fixed_phrase")
            elif kind == "preposition":
                contracted = ("al", "del")
                if (item["from"].split()[-1] in contracted) != (item["to"].split()[-1] in contracted):
                    errors.append(f"Spanish swap '{item['from']}' changes the contraction of its preposition")

        # 2. Jurisdictions
        if len(self.jurisdictions) != len(self.jurisdictions_by_code):
            errors.append("Duplicate jurisdiction_code in jurisdictions.json")
        if "US" not in self.jurisdictions_by_code:
            errors.append("jurisdictions.json must contain 'US'")

        # 3. Entries (federal and local peer entries)
        if len(self.entries) != len(self.entries_by_id):
            errors.append("Duplicate entry_id detected in entries.json")
        seen_local_titles: set[tuple[str, str]] = set()
        for e in self.entries:
            eid = e["entry_id"]
            jcode = e.get("jurisdiction_code")
            if jcode not in self.jurisdictions_by_code:
                errors.append(f"Entry '{eid}' has unknown jurisdiction_code '{jcode}'")
            for forbidden_key in ("workspace_source_title", "workspace_source_url", "remediation_note"):
                if forbidden_key in e:
                    errors.append(f"Entry '{eid}' still has removed field '{forbidden_key}'")
            if e.get("verification_status") not in ("verified", "unverified"):
                errors.append(f"Entry '{eid}' invalid verification_status")
            if e.get("audience") not in AUDIENCES:
                errors.append(f"Entry '{eid}' audience must be one of {AUDIENCES}")
            if e.get("checker_action") not in CHECKER_ACTIONS:
                errors.append(f"Entry '{eid}' checker_action must be one of {CHECKER_ACTIONS}")
            if e.get("term_lang") not in ("en", "es"):
                errors.append(f"Entry '{eid}' term_lang must be 'en' or 'es'")
            rep = e.get("replaces_entry_id")
            if rep is not None:
                if jcode == "US":
                    errors.append(f"Federal entry '{eid}' must not set replaces_entry_id")
                elif rep not in self.entries_by_id or self.entries_by_id[rep]["jurisdiction_code"] != "US":
                    errors.append(f"Entry '{eid}' replaces_entry_id '{rep}' must reference a federal 'US' entry")
            if jcode != "US":
                key = (str(jcode), str(e["term"]))
                if key in seen_local_titles:
                    errors.append(f"Local entry '{eid}' repeats heading '{e['term']}' in {jcode}")
                seen_local_titles.add(key)
            for code in e.get("not_used_in", []):
                if code not in self.jurisdictions_by_code:
                    errors.append(f"Entry '{eid}' not_used_in has unknown jurisdiction '{code}'")

            binds = self.bindings_by_entry.get(eid, [])
            if not binds:
                errors.append(f"Entry '{eid}' has zero bindings")
            elif not any(str(b.get("authority_url", "")).startswith("https://") for b in binds):
                errors.append(f"Entry '{eid}' has no https primary source link")
            if jcode != "US":
                agency_binds = [b for b in binds if b.get("binding_role") == "jurisdiction_agency"]
                if not agency_binds:
                    errors.append(f"Local entry '{eid}' ({jcode}) must have at least one jurisdiction_agency binding")
                for ab in agency_binds:
                    host = urllib.parse.urlparse(str(ab.get("authority_url", ""))).hostname or ""
                    is_state_us = bool(re.search(r"\.state\.[a-z]{2}\.us$", host))
                    if (not (host.endswith(".gov") or is_state_us or host in OFFICIAL_NON_GOV_STATE_HOSTS)) or host in FEDERAL_HOSTS:
                        errors.append(f"Local entry '{eid}' agency binding must use an official non-federal state host, got '{host}'")

            if e.get("canonical_domain") in HOW_AGENCIES_WORK_DOMAINS:
                for rf in ("resident_plain_term", "resident_definition", "resident_example"):
                    fk_res = compute_readability_v4(str(e.get(rf, "")), "en", self.lint_spec)
                    if fk_res["avg_sentence_words"] > 22.0:
                        errors.append(f"Entry '{eid}.{rf}' avg sentence length {fk_res['avg_sentence_words']} exceeds 22.0")
            else:
                for rf in ("resident_plain_term", "resident_definition", "resident_example"):
                    fk_res = compute_readability_v4(str(e.get(rf, "")), "en", self.lint_spec)
                    if fk_res["score"] > 6.0:
                        errors.append(f"Entry '{eid}.{rf}' score {fk_res['score']} exceeds 6.0")
                passage = f"{e.get('resident_definition', '')} {e.get('resident_example', '')}"
                p_res = compute_readability_v4(passage, "en", self.lint_spec)
                if p_res["score"] > 6.0:
                    errors.append(f"Entry '{eid}' definition+example passage scores {p_res['score']}, above 6.0")

            if e.get("audience") == "resident":
                phrase = e.get("checker_suggestion") or e.get("resident_plain_term", "")
                if f"'{phrase}'" not in str(e.get("ui_code_rule", "")):
                    errors.append(f"Entry '{eid}' screen rule does not quote copied phrase '{phrase}'")

            for pf in ("term", "resident_plain_term", "resident_definition", "resident_example", "ui_code_rule"):
                errors.extend(_check_prose_hygiene(f"entry.{eid}.{pf}", str(e.get(pf, ""))))
            for pref in e.get("parameter_refs", []):
                if pref not in self.params_by_key:
                    errors.append(f"Entry '{eid}' references unknown parameter_ref '{pref}'")
            aliases = e.get("search_aliases", [])
            if not isinstance(aliases, list) or not all(isinstance(a, str) and a.strip() for a in aliases):
                errors.append(f"Entry '{eid}' search_aliases must be a list of non-empty strings")
            for alias in aliases if isinstance(aliases, list) else []:
                errors.extend(_check_prose_hygiene(f"entry.{eid}.search_aliases", str(alias)))

        # 4. Bindings
        binding_ids: set[str] = set()
        for b in self.bindings:
            bid = b["binding_id"]
            if bid in binding_ids:
                errors.append(f"Duplicate binding_id '{bid}'")
            binding_ids.add(bid)
            if b["entry_id"] not in self.entries_by_id:
                errors.append(f"Binding '{bid}' references missing entry_id '{b['entry_id']}'")
            if b.get("binding_role") not in BINDING_ROLES:
                errors.append(f"Binding '{bid}' binding_role must be one of {BINDING_ROLES}")
            b_url = str(b.get("authority_url", ""))
            if not b_url.startswith("https://"):
                errors.append(f"Binding '{bid}' invalid authority_url '{b_url}'")
            host = urllib.parse.urlparse(b_url).hostname or ""
            if host.endswith("google.com"):
                errors.append(f"Binding '{bid}' contains forbidden private URL")
            if any(mark in host for mark in INFRASTRUCTURE_HOST_MARKERS):
                errors.append(f"Binding '{bid}' links to delivery network host '{host}'")
            if b.get("program_context") not in PROGRAM_CONTEXTS:
                errors.append(f"Binding '{bid}' program_context must be one of {PROGRAM_CONTEXTS}")
            if ENGINE_REFERENCE_RX.search(b["staff_qc_operational_note"]):
                errors.append(f"Binding '{bid}' note points to tables or files this tool does not have")
            errors.extend(expected_authority_problems(b))
            core = _label_core(b["citation_label"])
            if core and core not in b["staff_qc_operational_note"]:
                errors.append(f"Binding '{bid}' note does not name its cited authority '{core}'")
            errors.extend(_check_prose_hygiene(f"binding.{bid}.note", b["staff_qc_operational_note"]))

        # 5. Parameters: ban prose 'display' strings & hardcoded numbers in templates
        for slot in self.parameters:
            pkey = slot["param_key"]
            if not str(slot.get("authority_url", "")).startswith("https://"):
                errors.append(f"Parameter '{pkey}' authority_url must be https")
            host = urllib.parse.urlparse(str(slot.get("authority_url", ""))).hostname or ""
            if any(mark in host for mark in INFRASTRUCTURE_HOST_MARKERS):
                errors.append(f"Parameter '{pkey}' links to delivery network host '{host}'")
            for dep in slot.get("depends_on", []):
                if dep not in self.params_by_key or dep == pkey:
                    errors.append(f"Parameter '{pkey}' has invalid depends_on '{dep}'")
            for t_field in ("render_template", "card_note_template"):
                if slot.get(t_field):
                    stripped = PLACEHOLDER_RX.sub("VALUE", slot[t_field])
                    if re.search(r"\d", stripped):
                        errors.append(f"Parameter '{pkey}.{t_field}' contains hardcoded digits outside placeholders: '{stripped}'")
                    errors.extend(_check_prose_hygiene(f"param.{pkey}.{t_field}", stripped))
            for v_name, v_tmpl in (slot.get("render_variants") or {}).items():
                stripped = PLACEHOLDER_RX.sub("VALUE", v_tmpl)
                if re.search(r"\d", stripped):
                    errors.append(f"Parameter '{pkey}.render_variants.{v_name}' contains hardcoded digits: '{stripped}'")
            for rec in slot["records"]:
                if "display" in rec:
                    errors.append(f"Parameter '{pkey}' record contains forbidden prose 'display' field; use structured values + render_template")
                for code in rec["jurisdiction_group"]:
                    if code not in self.jurisdictions_by_code:
                        errors.append(f"Parameter '{pkey}' has unknown jurisdiction '{code}'")
                if rec.get("scope_name") and re.search(r"\d", str(rec["scope_name"])):
                    errors.append(f"Parameter '{pkey}' scope_name contains digits: '{rec['scope_name']}'")
                if rec["verification_status"] == "verified":
                    sample_jur = rec["jurisdiction_group"][0]
                    res = self.resolve_parameter(pkey, sample_jur, rec["effective_from"])
                    if res["status"] != "verified" or not res.get("rendered_text"):
                        errors.append(f"Parameter '{pkey}' failed template render for {sample_jur} on {rec['effective_from']}: {res}")

        # 6. Public package hygiene on every schema file
        for fname in SCHEMA_FILES + ("manifest.json",):
            raw = (self.schema_dir / fname).read_text(encoding="utf-8")
            errors.extend(public_text_problems(fname, raw))
        return errors

    def resolve_entry(self, entry_id: str, jurisdiction_code: str = "US") -> dict[str, Any]:
        """Resolves a federal or local entry for a jurisdiction, failing closed if unverified."""
        if entry_id not in self.entries_by_id:
            raise KeyError(f"Unknown entry_id: {entry_id}")
        entry = self.entries_by_id[entry_id]
        if entry["verification_status"] != "verified":
            binds = self.bindings_by_entry.get(entry_id, [])
            return {
                "status": "blocked_unverified",
                "entry_id": entry_id,
                "jurisdiction_code": jurisdiction_code,
                "error": f"Fail-closed: {entry['term']} is unverified",
                "authority_citation": binds[0]["citation_label"] if binds else "",
                "authority_url": binds[0]["authority_url"] if binds else "",
            }
        replacements = self.replacements_index.get((entry_id, jurisdiction_code), [])
        for rep in replacements:
            if rep["verification_status"] != "verified":
                rep_binds = self.bindings_by_entry.get(rep["entry_id"], [])
                return {
                    "status": "blocked_unverified",
                    "entry_id": rep["entry_id"],
                    "replaces_entry_id": entry_id,
                    "jurisdiction_code": jurisdiction_code,
                    "error": f"Fail-closed: {rep['term']} is unverified",
                    "authority_citation": rep_binds[0]["citation_label"] if rep_binds else "",
                    "authority_url": rep_binds[0]["authority_url"] if rep_binds else "",
                }
        if jurisdiction_code in entry.get("not_used_in", []) and not replacements:
            return {
                "status": "not_used_in_jurisdiction",
                "entry_id": entry_id,
                "jurisdiction_code": jurisdiction_code,
                "error": f"{entry['term']} is not used in {jurisdiction_code}",
            }
        target = replacements[0] if replacements else entry
        return {
            "status": "verified",
            "entry_id": target["entry_id"],
            "requested_entry_id": entry_id,
            "replaces_entry_id": target.get("replaces_entry_id"),
            "jurisdiction_code": jurisdiction_code,
            "term": target["term"],
            "display_program_name": target["term"] if target["jurisdiction_code"] != "US" else target["canonical_domain"],
            "resident_plain_term": target["resident_plain_term"],
            "resident_definition": target["resident_definition"],
            "resident_example": target["resident_example"],
            "local_entry_applied": target if target["entry_id"] != entry_id else None,
            "bindings": self.bindings_by_entry.get(target["entry_id"], []),
        }

    def resolve_parameter(
        self,
        param_key: str,
        jurisdiction_code: str,
        as_of: str,
        household_size: int = 1,
    ) -> dict[str, Any]:
        """Resolves a typed effective-dated parameter and renders text dynamically from templates."""
        if param_key not in self.params_by_key:
            return {"status": "blocked_unverified", "param_key": param_key, "error": f"Unknown parameter '{param_key}'"}
        slot = self.params_by_key[param_key]

        for rec in slot["records"]:
            if jurisdiction_code not in rec["jurisdiction_group"]:
                continue
            if not (rec["effective_from"] <= as_of <= rec["effective_to"]):
                continue
            if rec["verification_status"] != "verified":
                return {
                    "status": "blocked_unverified",
                    "out_of_window": False,
                    "param_key": param_key,
                    "jurisdiction_code": jurisdiction_code,
                    "as_of": as_of,
                    "error": rec.get("fail_closed_reason", "Parameter unverified for jurisdiction"),
                    "authority_citation": slot["authority_citation"],
                    "authority_url": slot["authority_url"],
                }
            dep_values: dict[str, dict[str, Any]] = {}
            for dep_key in slot.get("depends_on", []):
                dep_res = self.resolve_parameter(dep_key, jurisdiction_code, as_of, household_size)
                if dep_res["status"] != "verified":
                    return {
                        "status": "blocked_unverified",
                        "out_of_window": False,
                        "param_key": param_key,
                        "jurisdiction_code": jurisdiction_code,
                        "as_of": as_of,
                        "error": f"Fail-closed: dependency '{dep_key}' is unverified for {jurisdiction_code} on {as_of}",
                        "authority_citation": slot["authority_citation"],
                        "authority_url": slot["authority_url"],
                    }
                dep_values[dep_key] = dep_res

            ctx: dict[str, Any] = {
                "effective_from_plain": format_plain_date(rec["effective_from"]),
                "effective_to_plain": format_plain_date(rec["effective_to"]),
            }
            for meta_key in ("guideline_year", "fiscal_year", "calendar_year", "tax_year", "scope_name"):
                if meta_key in rec:
                    ctx[meta_key] = rec[meta_key]

            val_out: Any
            if "values_by_household_size" in rec:
                vals = rec["values_by_household_size"]
                key = str(household_size)
                if key not in vals:
                    return {
                        "status": "blocked_unverified",
                        "param_key": param_key,
                        "error": f"Household size {household_size} not in verified lookup table",
                    }
                val_out = vals[key]
                ctx["household_schedule"] = format_household_schedule(vals, rec.get("per_added_person"))
            else:
                val_out = rec["value"]
                if isinstance(val_out, dict):
                    for k, v in val_out.items():
                        ctx[k] = v
                        if isinstance(v, str) and re.match(r"^\d{4}-\d{2}-\d{2}$", v):
                            ctx[f"{k}_plain"] = format_plain_date(v)
                        elif isinstance(v, (int, float)) and not isinstance(v, bool):
                            ctx[f"{k}_currency"] = format_currency(v)
                else:
                    ctx["value"] = val_out
                    if isinstance(val_out, (int, float)) and not isinstance(val_out, bool):
                        ctx["value_currency"] = format_currency(val_out)

            if slot["value_kind"] == "renewal_schedule":
                variant_key = rec["variant"]
                ctx["renewal_text"] = render_template_string(slot["render_variants"][variant_key], ctx)
            elif slot["value_kind"] == "hours_and_wage_product":
                min_wage = float(dep_values["flsa.minimum_wage_hourly"]["value"])
                hours = int(val_out["hours"])
                from policy_system.work_a_case.notices.glossary_linter import round_half_up_2
                monthly_floor = round_half_up_2(min_wage * hours)
                if monthly_floor.is_integer():
                    monthly_floor_num: int | float = int(monthly_floor)
                else:
                    monthly_floor_num = monthly_floor
                ctx["min_wage_currency"] = format_currency(min_wage)
                ctx["monthly_wage_floor_currency"] = format_currency(monthly_floor_num)
                val_out = {
                    **val_out,
                    "federal_minimum_wage_hourly": min_wage,
                    "monthly_wage_floor": monthly_floor_num,
                }

            rendered = render_template_string(slot["render_template"], ctx)
            card_note = render_template_string(slot["card_note_template"], ctx) if slot.get("card_note_template") else ""

            result: dict[str, Any] = {
                "status": "verified",
                "param_key": param_key,
                "jurisdiction_code": jurisdiction_code,
                "as_of": as_of,
                "unit": slot["unit"],
                "value": val_out,
                "rendered_text": rendered,
                "card_note": card_note,
                "effective_from": rec["effective_from"],
                "effective_to": rec["effective_to"],
                "effective_from_plain": ctx["effective_from_plain"],
                "date_label": rec.get("date_label", "in effect since"),
                "authority_citation": slot["authority_citation"],
                "authority_url": slot["authority_url"],
            }
            if "per_added_person" in rec:
                result["per_added_person"] = rec["per_added_person"]
            if "values_by_household_size" in rec:
                result["household_size"] = household_size
                result["values_by_household_size"] = rec["values_by_household_size"]
            return result

        # Check whether jurisdiction is covered on other dates (expired or future window)
        covered_any_date = any(
            jurisdiction_code in r["jurisdiction_group"] and r["verification_status"] == "verified"
            for r in slot["records"]
        )
        card_note_fallback = ""
        if slot.get("card_note_template"):
            verified_recs = [r for r in slot["records"] if r["verification_status"] == "verified"]
            if verified_recs:
                r_latest = max(verified_recs, key=lambda r: r["effective_to"])
                card_note_fallback = render_template_string(slot["card_note_template"], {
                    "guideline_year": r_latest.get("guideline_year", ""),
                    "fiscal_year": r_latest.get("fiscal_year", ""),
                    "calendar_year": r_latest.get("calendar_year", ""),
                    "tax_year": r_latest.get("tax_year", ""),
                    "scope_name": r_latest.get("scope_name", ""),
                    "effective_from_plain": format_plain_date(r_latest["effective_from"]),
                    "effective_to_plain": format_plain_date(r_latest["effective_to"]),
                })
        return {
            "status": "blocked_unverified",
            "out_of_window": bool(covered_any_date),
            "param_key": param_key,
            "jurisdiction_code": jurisdiction_code,
            "as_of": as_of,
            "card_note": card_note_fallback,
            "error": f"Fail-closed: no verified parameter record covers {jurisdiction_code} on {as_of}",
            "authority_citation": slot["authority_citation"],
            "authority_url": slot["authority_url"],
        }

    def evaluate_parameter_windows(self, as_of: str = "2026-12-01", warn_days: int = 60) -> dict[str, Any]:
        """Audits parameter effective windows offline for expired or soon-to-expire slots."""
        as_of_dt = dt.date.fromisoformat(as_of)
        horizon_iso = (as_of_dt + dt.timedelta(days=warn_days)).isoformat()
        active: list[dict[str, Any]] = []
        expiring_soon: list[dict[str, Any]] = []
        expired: list[dict[str, Any]] = []
        superseded_historical: list[dict[str, Any]] = []
        scheduled_future: list[dict[str, Any]] = []

        for slot in self.parameters:
            verified_slot_recs = [r for r in slot["records"] if r["verification_status"] == "verified"]
            for rec in verified_slot_recs:
                rec_jurs = set(rec["jurisdiction_group"])
                has_successor = any(
                    r2 is not rec
                    and rec_jurs.issubset(set(r2["jurisdiction_group"]))
                    and r2["effective_to"] > rec["effective_to"]
                    for r2 in verified_slot_recs
                )
                item = {
                    "param_key": slot["param_key"],
                    "jurisdictions": rec["jurisdiction_group"],
                    "effective_from": rec["effective_from"],
                    "effective_to": rec["effective_to"],
                    "has_scheduled_successor": has_successor,
                }
                if rec["effective_to"] < as_of:
                    if has_successor:
                        superseded_historical.append(item)
                    else:
                        expired.append(item)
                elif rec["effective_from"] > as_of:
                    scheduled_future.append(item)
                else:
                    active.append(item)
                    if rec["effective_to"] != "9999-12-31" and rec["effective_to"] <= horizon_iso:
                        expiring_soon.append(item)
        action_required_expiring = [x for x in expiring_soon if not x["has_scheduled_successor"]]
        return {
            "as_of": as_of,
            "warn_within_days": warn_days,
            "active_count": len(active),
            "expiring_soon_count": len(expiring_soon),
            "action_required_expiring_soon_count": len(action_required_expiring),
            "expired_count": len(expired),
            "superseded_historical_count": len(superseded_historical),
            "scheduled_future_count": len(scheduled_future),
            "expiring_soon": expiring_soon,
            "expired": expired,
            "superseded_historical": superseded_historical,
            "scheduled_future": scheduled_future,
        }

    def evaluate_ecfr_staleness(self, titles_payload: dict[str, Any]) -> dict[str, Any]:
        title_map = {t["number"]: t for t in titles_payload.get("titles", []) if isinstance(t.get("number"), int)}
        checked = 0
        stale_bindings: list[dict[str, Any]] = []
        current_bindings: list[dict[str, Any]] = []
        for b in self.bindings:
            if b["authority_type"] != "cfr" or b.get("cfr_title") is None:
                continue
            checked += 1
            t_info = title_map.get(b["cfr_title"])
            if not t_info:
                stale_bindings.append({
                    "binding_id": b["binding_id"],
                    "entry_id": b["entry_id"],
                    "citation_label": b["citation_label"],
                    "status": "unknown_title_fail_closed",
                    "last_verified_date": b["last_verified_date"],
                    "ecfr_latest_amended_on": None,
                })
                continue
            amended = str(t_info.get("latest_amended_on") or "")
            verified = str(b["last_verified_date"])
            item = {
                "binding_id": b["binding_id"],
                "entry_id": b["entry_id"],
                "cfr_title": b["cfr_title"],
                "cfr_part": b["cfr_part"],
                "cfr_section": b["cfr_section"],
                "citation_label": b["citation_label"],
                "authority_url": b["authority_url"],
                "last_verified_date": verified,
                "ecfr_latest_amended_on": amended,
                "ecfr_up_to_date_as_of": t_info.get("up_to_date_as_of"),
            }
            if not amended or amended > verified:
                item["status"] = "stale_authority_review_required"
                stale_bindings.append(item)
            else:
                item["status"] = "current"
                current_bindings.append(item)
        return {
            "checked_cfr_bindings": checked,
            "current_count": len(current_bindings),
            "stale_count": len(stale_bindings),
            "stale_bindings": stale_bindings,
            "current_bindings": current_bindings,
        }

    def evaluate_federal_register_documents(self, fr_docs_by_num: dict[str, dict[str, Any]]) -> dict[str, Any]:
        checked: list[dict[str, Any]] = []
        issues: list[dict[str, Any]] = []
        seen_nums: set[str] = set()
        for slot in self.parameters:
            doc_num = slot.get("fr_document_number")
            if not doc_num or doc_num in seen_nums:
                continue
            seen_nums.add(doc_num)
            doc = fr_docs_by_num.get(doc_num)
            if not doc:
                issues.append({"fr_document_number": doc_num, "status": "missing_document_payload"})
                continue
            rec = {
                "fr_document_number": doc_num,
                "publication_date": doc.get("publication_date"),
                "effective_on": doc.get("effective_on"),
                "correction_of": doc.get("correction_of"),
                "corrections_count": len(doc.get("corrections") or []),
            }
            checked.append(rec)
            if doc.get("corrections"):
                issues.append({**rec, "status": "has_published_corrections_verify_incorporation"})
        return {
            "checked_fr_documents": len(checked),
            "review_needed_count": len(issues),
            "documents": checked,
            "review_items": issues,
        }


