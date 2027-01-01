from __future__ import annotations

from policy_system.decide_eligibility.rules.evaluator_models import (
    DwellingAndCaseFacts,
    ProgramDetermination,
    WorksheetLine,
)
from policy_system.decide_eligibility.rules.evaluator_params import (
    _require_params,
    resolve_chip_child_limit,
    resolve_scaled_fpl_monthly_cents,
)
from policy_system.decide_eligibility.rules.evaluator_snap import EvaluatorSnapMixin
from policy_system.decide_eligibility.rules.household_units import LegalUnitPartition, PersonFact
from policy_system.decide_eligibility.rules.non_financial_and_assets import (
    evaluate_maternal_and_healthcare_gates,
    evaluate_tanf_unit_and_time_limits,
)
from policy_system.stored_records.repository import PolicyRepositoryProtocol


class EvaluatorBenefitsMixin(EvaluatorSnapMixin):
    _repo: PolicyRepositoryProtocol

    def _eval_medicaid(
        self,
        by_id: dict[str, PersonFact],
        units: LegalUnitPartition,
        case: DwellingAndCaseFacts,
    ) -> ProgramDetermination:
        magi_ids = units.magi_member_ids
        missing = list(units.magi_missing_facts)
        magi_monthly = 0
        adult_count = 0
        has_dependent_child = False
        for pid in magi_ids:
            p = by_id[pid]
            if p.age is None:
                missing.append(f"{pid}.age")
            else:
                if 19 <= p.age <= 64:
                    adult_count += 1
                if p.age < 19:
                    has_dependent_child = True
            if p.monthly_wages_cents is None:
                missing.append(f"{pid}.monthly_wages_cents")
            else:
                magi_monthly += p.monthly_wages_cents
            if p.monthly_unearned_income_cents is None:
                missing.append(f"{pid}.monthly_unearned_income_cents")
            else:
                magi_monthly += p.monthly_unearned_income_cents

        if missing:
            return ProgramDetermination(
                program="Medicaid",
                status="MISSING_FACTS",
                missing_fields=sorted(set(missing)),
                reason="Missing age or MAGI income facts for Medicaid evaluation.",
            )

        maternal = evaluate_maternal_and_healthcare_gates(
            self._repo,
            case.jurisdiction,
            case.as_of_date,
            list(by_id.values()),
            as_of_recorded=case.as_of_recorded,
        )
        if not maternal.has_medicaid_eligible_member:
            return ProgramDetermination(
                program="Medicaid",
                status="INELIGIBLE",
                citations=maternal.citations or ["42 U.S.C. sec. 1396b(v)"],
                reason=(
                    "No household member meets full-scope Medicaid immigration / 5-year bar / ICHIA requirements "
                    "(Emergency Medicaid for labor/delivery remains available under 42 U.S.C. sec. 1396b(v))."
                ),
            )
        if maternal.postpartum_continuous_protected:
            return ProgramDetermination(
                program="Medicaid",
                status="ELIGIBLE",
                citations=sorted(set(["42 U.S.C. sec. 1396a(e)(16)", *maternal.citations])),
                worksheet=[
                    WorksheetLine(
                        step="magi_income",
                        label="Current Monthly MAGI (Protected During Continuous Postpartum Window)",
                        amount_cents=magi_monthly,
                        citation="42 U.S.C. sec. 1396a(e)(16)",
                    ),
                    WorksheetLine(
                        step="postpartum_protection_months",
                        label="Statutory Continuous Postpartum Protection Months",
                        amount_cents=maternal.postpartum_protection_months,
                        citation="42 U.S.C. sec. 1396a(e)(16)",
                    ),
                ],
                reason="; ".join(maternal.notes)
                or f"Protected by {maternal.postpartum_protection_months}-month continuous postpartum Medicaid.",
            )

        has_pregnant_magi = any(by_id[pid].is_pregnant for pid in magi_ids)
        raw_size = max(1, units.primary_magi_effective_size or len(magi_ids))
        fpl_100, _, fpl_err = resolve_scaled_fpl_monthly_cents(
            self._repo,
            case.jurisdiction,
            case.as_of_date,
            raw_size,
            case.as_of_recorded,
        )
        if (fpl_err or fpl_100 is None) and case.jurisdiction != "us":
            fpl_100, _, fpl_err = resolve_scaled_fpl_monthly_cents(
                self._repo,
                "us",
                case.as_of_date,
                raw_size,
                case.as_of_recorded,
            )
        if fpl_err or fpl_100 is None:
            return ProgramDetermination(
                program="Medicaid",
                status="NO_VERIFIED_AUTHORITY",
                reason=fpl_err or "Missing Medicaid FPL parameters.",
            )

        params, err = _require_params(
            self._repo,
            case.jurisdiction,
            case.as_of_date,
            [("medicaid_adult_magi_limit_bps", "default")],
            case.as_of_recorded,
        )
        if err or params is None:
            return ProgramDetermination(
                program="Medicaid",
                status="NO_VERIFIED_AUTHORITY",
                reason=err or "Missing Medicaid parameters.",
            )

        limit_bps = params[("medicaid_adult_magi_limit_bps", "default")].value_int
        cite = params[("medicaid_adult_magi_limit_bps", "default")].citation

        if limit_bps == 0 and adult_count > 0 and has_dependent_child:
            parent_prefix = "two_parent_hh" if adult_count >= 2 else "one_parent_hh"
            min_hh = 2 if adult_count >= 2 else 1
            lookup_size = min(8, max(min_hh, raw_size))
            tp_specs: list[tuple[str, str]] = [
                ("medicaid_parent_caretaker_limit_cents", f"{parent_prefix}:{lookup_size}"),
                ("medicaid_magi_disregard_cents", f"hh_size:{min(8, raw_size)}"),
            ]
            if raw_size > 8:
                tp_specs.extend(
                    [
                        ("medicaid_parent_caretaker_limit_cents", "each_additional"),
                        ("medicaid_magi_disregard_cents", "each_additional"),
                    ]
                )
            tp_resolved = self._repo.resolve_parameters(
                jurisdiction=case.jurisdiction,
                as_of=case.as_of_date,
                keys_and_dimensions=tp_specs,
                as_of_recorded=case.as_of_recorded,
            )
            lim_key = ("medicaid_parent_caretaker_limit_cents", f"{parent_prefix}:{lookup_size}")
            dis_key = ("medicaid_magi_disregard_cents", f"hh_size:{min(8, raw_size)}")
            if lim_key in tp_resolved and dis_key in tp_resolved:
                parent_lim_rec = tp_resolved[lim_key]
                dis_rec = tp_resolved[dis_key]
                parent_limit = parent_lim_rec.value_int
                disregard = dis_rec.value_int
                if raw_size > 8:
                    add_lim = tp_resolved[
                        ("medicaid_parent_caretaker_limit_cents", "each_additional")
                    ].value_int
                    add_dis = tp_resolved[
                        ("medicaid_magi_disregard_cents", "each_additional")
                    ].value_int
                    parent_limit += (raw_size - 8) * add_lim
                    disregard += (raw_size - 8) * add_dis
                countable_tp08 = max(0, magi_monthly - disregard)
                tp_eligible = countable_tp08 <= parent_limit
                cites = sorted({parent_lim_rec.citation, dis_rec.citation})
                return ProgramDetermination(
                    program="Medicaid",
                    status="ELIGIBLE" if tp_eligible else "INELIGIBLE",
                    citations=cites,
                    worksheet=[
                        WorksheetLine(
                            step="magi_income",
                            label="Gross Monthly MAGI",
                            amount_cents=magi_monthly,
                            citation=parent_lim_rec.citation,
                        ),
                        WorksheetLine(
                            step="magi_disregard",
                            label="5% FPL Standard MAGI Disregard",
                            amount_cents=disregard,
                            citation=dis_rec.citation,
                        ),
                        WorksheetLine(
                            step="countable_magi_income",
                            label="Countable MAGI After 5% FPL Disregard",
                            amount_cents=countable_tp08,
                            citation=dis_rec.citation,
                        ),
                        WorksheetLine(
                            step="adult_magi_limit",
                            label="Parent/Caretaker Medicaid Monthly Limit (TP 08)",
                            amount_cents=parent_limit,
                            citation=parent_lim_rec.citation,
                        ),
                    ],
                    reason=(
                        "Parent or caretaker relative meets the state Medicaid TP 08 monthly "
                        "income limit after the 5% FPL standard MAGI disregard."
                        if tp_eligible
                        else "Parent or caretaker countable MAGI exceeds the state Medicaid "
                        "TP 08 monthly dollar limit (and state lacks ACA adult expansion)."
                    ),
                )

        if limit_bps == 0 and adult_count > 0 and has_dependent_child:
            par_res = self._repo.resolve_parameters(
                jurisdiction=case.jurisdiction,
                as_of=case.as_of_date,
                keys_and_dimensions=[("medicaid_parent_caretaker_magi_bps", "default")],
                as_of_recorded=case.as_of_recorded,
            )
            if ("medicaid_parent_caretaker_magi_bps", "default") in par_res:
                par_rec = par_res[("medicaid_parent_caretaker_magi_bps", "default")]
                limit_bps = par_rec.value_int
                cite = par_rec.citation

        if has_pregnant_magi:
            preg_res = self._repo.resolve_parameters(
                jurisdiction=case.jurisdiction,
                as_of=case.as_of_date,
                keys_and_dimensions=[("medicaid_pregnant_magi_bps", "default")],
                as_of_recorded=case.as_of_recorded,
            )
            if ("medicaid_pregnant_magi_bps", "default") in preg_res:
                preg_rec = preg_res[("medicaid_pregnant_magi_bps", "default")]
                if preg_rec.value_int > limit_bps:
                    limit_bps = preg_rec.value_int
                    cite = preg_rec.citation

        ceiling = (fpl_100 * limit_bps) // 10_000
        eligible = (adult_count > 0 or has_pregnant_magi) and limit_bps > 0 and magi_monthly <= ceiling
        med_cites = [cite]
        med_ws = [
            WorksheetLine(
                step="magi_income",
                label="Countable Monthly MAGI",
                amount_cents=magi_monthly,
                citation=cite,
            ),
            WorksheetLine(
                step="adult_magi_limit",
                label="Adult MAGI Ceiling",
                amount_cents=ceiling,
                citation=cite,
            ),
        ]
        electronic_compat_note = ""
        if (
            case.electronic_wage_match_monthly_cents is not None
            and limit_bps > 0
            and magi_monthly <= ceiling
            and case.electronic_wage_match_monthly_cents <= ceiling
        ):
            med_cites.append("42 CFR sec. 435.952(b)-(c)(1)")
            med_ws.append(
                WorksheetLine(
                    step="electronic_wage_match_compatible",
                    label="Electronic Wage Match Reasonably Compatible (Paper Proof Waived)",
                    amount_cents=case.electronic_wage_match_monthly_cents,
                    citation="42 CFR sec. 435.952(b)-(c)(1)",
                )
            )
            electronic_compat_note = (
                " Paper income documentation waived via electronic reasonable compatibility "
                "(42 CFR sec. 435.952(b)-(c)(1))."
            )
        return ProgramDetermination(
            program="Medicaid",
            status="ELIGIBLE" if eligible else "INELIGIBLE",
            citations=sorted(set(med_cites)),
            worksheet=med_ws,
            reason=(
                "Adult MAGI household income is within the jurisdiction Medicaid ceiling."
                + electronic_compat_note
                if eligible
                else "Household adults exceed MAGI limit or jurisdiction has not expanded "
                "Medicaid for childless non-disabled adults."
            ),
        )

    def _eval_chip(
        self,
        by_id: dict[str, PersonFact],
        units: LegalUnitPartition,
        case: DwellingAndCaseFacts,
    ) -> ProgramDetermination:
        missing = list(units.magi_missing_facts)
        children_u19 = []
        for pid, p in by_id.items():
            if p.age is None:
                missing.append(f"{pid}.age")
            elif p.age < 19:
                children_u19.append(pid)

        checked_ids: set[str] = set()
        for cid in children_u19:
            c_unit = units.magi_units_by_person_id.get(cid, units.magi_member_ids)
            checked_ids.update(c_unit)
        if not children_u19:
            checked_ids.update(units.magi_member_ids)

        for pid in sorted(checked_ids):
            p = by_id[pid]
            if p.monthly_wages_cents is None:
                missing.append(f"{pid}.monthly_wages_cents")
            if p.monthly_unearned_income_cents is None:
                missing.append(f"{pid}.monthly_unearned_income_cents")

        if missing:
            return ProgramDetermination(
                program="CHIP",
                status="MISSING_FACTS",
                missing_fields=sorted(set(missing)),
                reason="Missing age or MAGI income facts for CHIP.",
            )

        maternal_chip = evaluate_maternal_and_healthcare_gates(
            self._repo,
            case.jurisdiction,
            case.as_of_date,
            list(by_id.values()),
            as_of_recorded=case.as_of_recorded,
        )
        if not children_u19 and not maternal_chip.fcep_unborn_chip_active:
            return ProgramDetermination(
                program="CHIP",
                status="INELIGIBLE",
                reason="No children under age 19 (and no FCEP unborn-child prenatal eligibility) in household.",
            )
        if maternal_chip.eligible_chip_or_fcep_count == 0:
            return ProgramDetermination(
                program="CHIP",
                status="INELIGIBLE",
                citations=maternal_chip.citations or ["8 U.S.C. sec. 1613(a)"],
                reason="Children under age 19 do not meet CHIP immigration / 5-year bar / ICHIA requirements.",
            )

        params, err = _require_params(
            self._repo,
            case.jurisdiction,
            case.as_of_date,
            [("chip_child_magi_limit_bps", "default")],
            case.as_of_recorded,
        )
        if err or params is None:
            return ProgramDetermination(
                program="CHIP",
                status="NO_VERIFIED_AUTHORITY",
                reason=err or "Missing CHIP parameters.",
            )

        limit_bps = params[("chip_child_magi_limit_bps", "default")].value_int
        cite = params[("chip_child_magi_limit_bps", "default")].citation

        medicaid_children: list[str] = []
        if children_u19:
            # A child eligible for Medicaid is not a targeted low-income child, so CHIP covers only
            # children above their Medicaid limit (42 CFR 457.310(b)(2)(i)). Each child's limit
            # depends on age (under 1, 1 to 5, 6 to 18) and is read with its own MAGI household.
            medicaid_child = self._repo.resolve_parameters(
                jurisdiction=case.jurisdiction,
                as_of=case.as_of_date,
                keys_and_dimensions=[
                    ("medicaid_child_0_1_magi_bps", "default"),
                    ("medicaid_child_1_5_magi_bps", "default"),
                    ("medicaid_child_6_18_magi_bps", "default"),
                ],
                as_of_recorded=case.as_of_recorded,
            )
            chip_children: list[str] = []
            chip_limits: dict[str, tuple[int, str]] = {}
            child_lines: list[WorksheetLine] = []
            for cid in children_u19:
                unit_ids = units.magi_units_by_person_id.get(cid, units.magi_member_ids)
                unit_size = units.magi_effective_size_by_person_id.get(cid, len(unit_ids))
                child_fpl, _, child_fpl_err = resolve_scaled_fpl_monthly_cents(
                    self._repo, case.jurisdiction, case.as_of_date, max(1, unit_size),
                    case.as_of_recorded,
                )
                if child_fpl_err or child_fpl is None:
                    return ProgramDetermination(
                        program="CHIP",
                        status="NO_VERIFIED_AUTHORITY",
                        reason=child_fpl_err or "Missing CHIP FPL parameters.",
                    )
                age = by_id[cid].age or 0
                age_key = (
                    "medicaid_child_0_1_magi_bps" if age < 1
                    else "medicaid_child_1_5_magi_bps" if age < 6
                    else "medicaid_child_6_18_magi_bps"
                )
                child_magi = sum(
                    (by_id[pid].monthly_wages_cents or 0) + (by_id[pid].monthly_unearned_income_cents or 0)
                    for pid in unit_ids
                )
                medicaid_rec = medicaid_child.get((age_key, "default"))
                if medicaid_rec is not None:
                    medicaid_ceiling = (child_fpl * medicaid_rec.value_int) // 10_000
                    child_lines.append(
                        WorksheetLine(
                            step=f"child_medicaid_limit_{cid}",
                            label=f"Children's Medicaid MAGI Ceiling (age {age})",
                            amount_cents=medicaid_ceiling,
                            citation=medicaid_rec.citation,
                        )
                    )
                    if child_magi <= medicaid_ceiling:
                        medicaid_children.append(cid)
                        continue
                # New Mexico's CHIP limit is lower from age 6 (300% to age 5, 240% from 6), and
                # California's is higher in three counties (322%, else 266%).
                chip_rec = resolve_chip_child_limit(
                    self._repo, case.jurisdiction, case.as_of_date, age, case.as_of_recorded,
                    county_fips=case.county_fips,
                )
                child_limit_bps = chip_rec.value_int if chip_rec is not None else limit_bps
                chip_limits[cid] = (child_limit_bps, chip_rec.citation if chip_rec else cite)
                if child_magi <= (child_fpl * child_limit_bps) // 10_000:
                    chip_children.append(cid)
            if not chip_children and medicaid_children:
                return ProgramDetermination(
                    program="CHIP",
                    status="INELIGIBLE",
                    citations=sorted({"42 CFR sec. 457.310(b)(2)(i)", *(line.citation for line in child_lines)}),
                    worksheet=child_lines,
                    reason=(
                        "The children's income is within the Medicaid limit for children, so they "
                        "qualify for Medicaid, which comes before CHIP. CHIP covers children whose "
                        "income is above the Medicaid limit and within the CHIP limit."
                    ),
                )
            if chip_children:
                children_u19 = chip_children
            if children_u19[0] in chip_limits:
                limit_bps, cite = chip_limits[children_u19[0]]

            rep_child_id = children_u19[0]
            child_magi_ids = units.magi_units_by_person_id.get(rep_child_id, units.magi_member_ids)
            eff_chip_size = units.magi_effective_size_by_person_id.get(rep_child_id, len(child_magi_ids))
        else:
            preg_m = next(p for p in by_id.values() if p.is_pregnant)
            child_magi_ids = units.magi_units_by_person_id.get(preg_m.person_id, units.magi_member_ids)
            eff_chip_size = units.magi_effective_size_by_person_id.get(preg_m.person_id, len(child_magi_ids))
            limit_bps = maternal_chip.fcep_unborn_chip_magi_bps
            cite = "42 CFR sec. 457.10"

        magi_monthly = sum(
            (by_id[pid].monthly_wages_cents or 0) + (by_id[pid].monthly_unearned_income_cents or 0)
            for pid in child_magi_ids
        )

        fpl_100, _, fpl_err = resolve_scaled_fpl_monthly_cents(
            self._repo,
            case.jurisdiction,
            case.as_of_date,
            max(1, eff_chip_size),
            case.as_of_recorded,
        )
        if fpl_err or fpl_100 is None:
            return ProgramDetermination(
                program="CHIP",
                status="NO_VERIFIED_AUTHORITY",
                reason=fpl_err or "Missing CHIP FPL parameters.",
            )

        ceiling = (fpl_100 * limit_bps) // 10_000
        eligible = magi_monthly <= ceiling

        return ProgramDetermination(
            program="CHIP",
            status="ELIGIBLE" if eligible else "INELIGIBLE",
            citations=[cite],
            worksheet=[
                WorksheetLine(
                    step="magi_income",
                    label=f"Countable Child Monthly MAGI (Unit Size {eff_chip_size})",
                    amount_cents=magi_monthly,
                    citation=cite,
                ),
                WorksheetLine(
                    step="chip_limit",
                    label="Children's CHIP MAGI Ceiling",
                    amount_cents=ceiling,
                    citation=cite,
                ),
            ],
            reason=(
                "Other children in the home qualify for Medicaid. " if eligible and medicaid_children else ""
            )
            + (
                "Children under age 19 meet the jurisdiction CHIP MAGI income limit."
                if eligible
                else "Household MAGI exceeds CHIP ceiling."
            ),
        )

    def _eval_liheap(
        self,
        by_id: dict[str, PersonFact],
        snap_ids: list[str],
        case: DwellingAndCaseFacts,
    ) -> ProgramDetermination:
        from policy_system.decide_eligibility.rules.ir_ast import evaluate_concrete
        from policy_system.decide_eligibility.rules.ir_programs_cash_and_care import (
            build_liheap_rule_ir,
        )

        missing: list[str] = []
        wages = 0
        unearned = 0
        for pid in snap_ids:
            p = by_id[pid]
            if p.monthly_wages_cents is None:
                missing.append(f"{pid}.monthly_wages_cents")
            else:
                wages += p.monthly_wages_cents
            if p.monthly_unearned_income_cents is None:
                missing.append(f"{pid}.monthly_unearned_income_cents")
            else:
                unearned += p.monthly_unearned_income_cents

        if missing:
            return ProgramDetermination(
                program="LIHEAP",
                status="MISSING_FACTS",
                missing_fields=sorted(set(missing)),
                reason="Missing income facts for LIHEAP.",
            )

        try:
            spec, pvals = build_liheap_rule_ir(
                self._repo,
                case.jurisdiction,
                case.as_of_date,
                max(1, len(snap_ids)),
                as_of_recorded=case.as_of_recorded,
            )
        except (ValueError, KeyError) as exc:
            return ProgramDetermination(
                program="LIHEAP",
                status="NO_VERIFIED_AUTHORITY",
                reason=str(exc),
            )

        ir_res = evaluate_concrete(
            spec,
            pvals,
            {
                "wages_cents": wages,
                "unearned_cents": unearned,
                "rent_cents": max(0, case.monthly_rent_or_mortgage_cents or 0),
                "countable_resources_cents": max(0, case.countable_resources_cents or 0),
            },
        )
        return ProgramDetermination(
            program="LIHEAP",
            status="ELIGIBLE" if ir_res.eligible else "INELIGIBLE",
            monthly_amount_cents=ir_res.monthly_benefit_cents if ir_res.eligible else 0,
            annual_amount_cents=ir_res.annual_benefit_cents if ir_res.eligible else 0,
            citations=ir_res.citations,
            worksheet=ir_res.worksheet,
            reason=(
                "Household meets LIHEAP income ceiling."
                if ir_res.eligible
                else "Gross income exceeds LIHEAP ceiling."
            ),
        )

    def _eval_tanf(
        self,
        by_id: dict[str, PersonFact],
        units: LegalUnitPartition,
        case: DwellingAndCaseFacts,
    ) -> ProgramDetermination:
        from policy_system.decide_eligibility.rules.ir_ast import evaluate_concrete
        from policy_system.decide_eligibility.rules.ir_programs_cash_and_care import (
            build_tanf_rule_ir,
        )

        tanf_ids = list(units.snap_member_ids) or list(by_id.keys())
        missing: list[str] = []
        wages = 0
        unearned = 0
        for pid in tanf_ids:
            p = by_id[pid]
            if p.monthly_wages_cents is None:
                missing.append(f"{pid}.monthly_wages_cents")
            else:
                wages += p.monthly_wages_cents
            if p.monthly_unearned_income_cents is None:
                missing.append(f"{pid}.monthly_unearned_income_cents")
            else:
                unearned += p.monthly_unearned_income_cents

        if missing:
            return ProgramDetermination(
                program="TANF",
                status="MISSING_FACTS",
                missing_fields=sorted(set(missing)),
                reason="Missing wage or unearned income facts for TANF.",
            )

        tanf_nf = evaluate_tanf_unit_and_time_limits(
            self._repo,
            case.jurisdiction,
            case.as_of_date,
            [by_id[pid] for pid in tanf_ids],
            as_of_recorded=case.as_of_recorded,
        )
        if not tanf_nf.unit_eligible_for_tanf and tanf_nf.timed_out_adult_ids:
            return ProgramDetermination(
                program="TANF",
                status="INELIGIBLE",
                citations=tanf_nf.citations,
                reason=tanf_nf.denial_reason or "Exceeded state TANF lifetime/periodic time-limit clock.",
            )
        if not tanf_nf.unit_eligible_for_tanf and tanf_nf.ineligible_noncitizen_ids and any(
            (p.age is not None and p.age < 18) for p in by_id.values()
        ):
            return ProgramDetermination(
                program="TANF",
                status="INELIGIBLE",
                citations=tanf_nf.citations,
                reason=tanf_nf.denial_reason or "Assistance unit does not meet TANF PRWORA 5-year bar rules.",
            )

        has_minor = tanf_nf.unit_eligible_for_tanf
        eff_tanf_res, tanf_res_led = self._compile_case_resources("TANF", list(by_id.values()), case)
        try:
            spec, pvals = build_tanf_rule_ir(
                self._repo,
                case.jurisdiction,
                case.as_of_date,
                max(1, tanf_nf.effective_assistance_unit_size or len(tanf_ids)),
                has_dependent_child=has_minor,
                tanf_county_group=case.tanf_county_group,
                as_of_recorded=case.as_of_recorded,
            )
        except (ValueError, KeyError) as exc:
            return ProgramDetermination(
                program="TANF",
                status="NO_VERIFIED_AUTHORITY",
                reason=str(exc),
            )

        ir_res = evaluate_concrete(
            spec,
            pvals,
            {
                "wages_cents": wages,
                "unearned_cents": unearned,
                "rent_cents": max(0, case.monthly_rent_or_mortgage_cents or 0),
                "countable_resources_cents": max(0, eff_tanf_res or 0),
            },
        )
        _ = tanf_res_led
        return ProgramDetermination(
            program="TANF",
            status="ELIGIBLE" if ir_res.eligible else "INELIGIBLE",
            monthly_amount_cents=ir_res.monthly_benefit_cents if ir_res.eligible else 0,
            annual_amount_cents=ir_res.annual_benefit_cents if ir_res.eligible else 0,
            citations=ir_res.citations,
            worksheet=ir_res.worksheet,
            reason=(
                f"Household qualifies for ${ir_res.monthly_benefit_cents / 100:,.2f}/mo TANF cash grant."
                if ir_res.eligible
                else (
                    "Jurisdiction does not operate Title IV-A TANF."
                    if pvals.get(("tanf_program_active", "resolved"), 1) == 0
                    else (
                        "TANF requires an eligible minor child in the assistance unit."
                        if not has_minor
                        else "Countable net income or resources exceed jurisdiction TANF standard."
                    )
                )
            ),
        )

    def _eval_ccdf(
        self,
        by_id: dict[str, PersonFact],
        units: LegalUnitPartition,
        case: DwellingAndCaseFacts,
    ) -> ProgramDetermination:
        from policy_system.decide_eligibility.rules.ir_ast import evaluate_concrete
        from policy_system.decide_eligibility.rules.ir_programs_cash_and_care import (
            build_ccdf_copay_rule_ir,
        )

        fam_ids = list(units.snap_member_ids) or list(by_id.keys())
        missing: list[str] = []
        wages = 0
        unearned = 0
        for pid in fam_ids:
            p = by_id[pid]
            if p.monthly_wages_cents is None:
                missing.append(f"{pid}.monthly_wages_cents")
            else:
                wages += p.monthly_wages_cents
            if p.monthly_unearned_income_cents is None:
                missing.append(f"{pid}.monthly_unearned_income_cents")
            else:
                unearned += p.monthly_unearned_income_cents

        if missing:
            return ProgramDetermination(
                program="Child Care Assistance (CCDF)",
                status="MISSING_FACTS",
                missing_fields=sorted(set(missing)),
                reason="Missing family income facts for CCDF child care assistance.",
            )

        kids_u13 = sum(
            1
            for p in by_id.values()
            if p.age is not None
            and (p.age < 13 or (p.age < 19 and (p.is_elderly_or_disabled or p.is_permanently_totally_disabled)))
        )
        # The subsidy pays for child care the family uses for work or training. With no child care
        # cost given, its value is not known, so no amount is counted in any total.
        care_cost = sum(max(0, by_id[pid].monthly_dependent_care_cents) for pid in fam_ids)
        if kids_u13 > 0 and (care_cost == 0 or case.dependent_care_unknown):
            return ProgramDetermination(
                program="Child Care Assistance (CCDF)",
                status="MISSING_FACTS",
                missing_fields=["child_care_expense_cents"],
                reason=(
                    "Child care help pays for child care a parent needs for work or training. "
                    "Enter the monthly child care cost to see what it could pay."
                ),
            )
        try:
            spec, pvals = build_ccdf_copay_rule_ir(
                self._repo,
                case.jurisdiction,
                case.as_of_date,
                max(1, len(fam_ids)),
                num_children_in_care=kids_u13,
                is_continuing_eligibility=case.ccdf_is_continuing_eligibility,
                has_qualifying_work_or_training=True,
                monthly_child_care_cost_cents=care_cost,
                as_of_recorded=case.as_of_recorded,
            )
        except (ValueError, KeyError) as exc:
            return ProgramDetermination(
                program="Child Care Assistance (CCDF)",
                status="NO_VERIFIED_AUTHORITY",
                reason=str(exc),
            )

        ir_res = evaluate_concrete(
            spec,
            pvals,
            {
                "wages_cents": wages,
                "unearned_cents": unearned,
                "rent_cents": max(0, case.monthly_rent_or_mortgage_cents or 0),
                "countable_resources_cents": max(0, (self._compile_case_resources("Child Care Assistance (CCDF)", list(by_id.values()), case)[0]) or 0),
            },
        )
        copay_mo = ir_res.step_values.get("family_copay_cents", 0)
        return ProgramDetermination(
            program="Child Care Assistance (CCDF)",
            status="ELIGIBLE" if ir_res.eligible else "INELIGIBLE",
            monthly_amount_cents=ir_res.monthly_benefit_cents if ir_res.eligible else 0,
            annual_amount_cents=ir_res.annual_benefit_cents if ir_res.eligible else 0,
            citations=ir_res.citations,
            worksheet=ir_res.worksheet,
            reason=(
                f"Qualifies for ${ir_res.monthly_benefit_cents / 100:,.2f}/mo net CCDF subsidy "
                f"(after ${copay_mo / 100:,.2f}/mo family co-payment)."
                if ir_res.eligible
                else (
                    "No qualifying child under age 13 (or under 19 with special needs)."
                    if kids_u13 == 0
                    else "Family income or assets exceed jurisdiction CCDF threshold."
                )
            ),
        )

