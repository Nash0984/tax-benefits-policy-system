"""Reviewed Spanish text for notice drafts, from an explicit in-code catalog.

A rule explanation is translated only when the catalog holds a reviewed translation for it;
otherwise the request fails instead of guessing. Every translation must keep the source's
numbers and legal citations. Nothing here calls an outside translation service or AI model.
These drafts are separate from the 4.4.0 statutory notices in `policy_system.work_a_case.notices.generator`.
"""

from __future__ import annotations

import re
from collections import Counter

# Legal citations, amounts and engine identifiers are intentionally left unchanged.
REASONS = {
    "Household meets SNAP gross and net income standards.":
        "El hogar cumple los l\u00edmites de ingresos brutos y netos de SNAP.",
    "Countable gross monthly income exceeds the jurisdiction gross income limit.":
        "Los ingresos brutos mensuales contables superan el l\u00edmite de la jurisdicci\u00f3n.",
    (
        "Household is categorically eligible: its gross income is within the broad-based "
        "categorical eligibility limit, so no net income or resource limit applies."
    ):
        (
            "El hogar es elegible por categor\u00eda: sus ingresos brutos est\u00e1n dentro "
            "del l\u00edmite de elegibilidad categ\u00f3rica amplia, por lo que no se aplica "
            "ning\u00fan l\u00edmite de ingresos netos ni de recursos."
        ),
    (
        "The household is categorically eligible, but 30% of its net monthly income "
        "equals or exceeds the maximum SNAP allotment, so no benefit can be issued; a "
        "household of three or more gets no minimum benefit."
    ):
        (
            "El hogar es elegible por categor\u00eda, pero el 30% de sus ingresos netos "
            "mensuales iguala o supera la asignaci\u00f3n m\u00e1xima de SNAP, por lo que no "
            "se puede emitir un beneficio; un hogar de tres o m\u00e1s personas no recibe el "
            "beneficio m\u00ednimo."
        ),
    "Countable net monthly income exceeds 100% Federal Poverty Level.":
        "Los ingresos netos mensuales contables superan el 100% del nivel federal de pobreza.",
    "Cannot adjudicate SNAP until unconfirmed household, income, and shelter facts are "
    "verified (None != $0).":
        "No se puede evaluar SNAP hasta confirmar los datos del hogar, ingresos y vivienda "
        "(None != $0).",
    "Adult MAGI household income is within the jurisdiction Medicaid ceiling.":
        "Los ingresos MAGI del hogar para adultos est\u00e1n dentro del l\u00edmite de Medicaid.",
    "Household adults exceed MAGI limit or jurisdiction has not expanded Medicaid for "
    "childless non-disabled adults.":
        "Los adultos superan el l\u00edmite MAGI o la jurisdicci\u00f3n no ampli\u00f3 Medicaid para "
        "adultos sin hijos y sin discapacidad.",
    "Missing age or MAGI income facts for Medicaid evaluation.":
        "Faltan datos de edad o ingresos MAGI para evaluar Medicaid.",
    "Missing age or MAGI income facts for CHIP.":
        "Faltan datos de edad o ingresos MAGI para CHIP.",
    "No children under age 19 in MAGI household.":
        "No hay menores de 19 a\u00f1os en el hogar MAGI.",
    "Children under age 19 meet the jurisdiction CHIP MAGI income limit.":
        "Los menores de 19 a\u00f1os cumplen el l\u00edmite de ingresos MAGI de CHIP.",
    "Other children in the home qualify for Medicaid. Children under age 19 meet the "
    "jurisdiction CHIP MAGI income limit.":
        "Otros menores del hogar califican para Medicaid. Los menores de 19 a\u00f1os cumplen "
        "el l\u00edmite de ingresos MAGI de CHIP.",
    "Who buys and cooks food together is not known yet.":
        "Todav\u00eda no se sabe qui\u00e9n compra y cocina los alimentos en conjunto.",
    "Household MAGI exceeds CHIP ceiling.":
        "Los ingresos MAGI del hogar superan el l\u00edmite de CHIP.",
    "The children's income is within the Medicaid limit for children, so they qualify for "
    "Medicaid, which comes before CHIP. CHIP covers children whose income is above the Medicaid "
    "limit and within the CHIP limit.":
        "Los ingresos de los menores est\u00e1n dentro del l\u00edmite de Medicaid para menores, "
        "por lo que califican para Medicaid, que va antes que CHIP. CHIP cubre a los menores cuyos "
        "ingresos superan el l\u00edmite de Medicaid y est\u00e1n dentro del l\u00edmite de CHIP.",
    "Missing income facts for LIHEAP.": "Faltan datos de ingresos para LIHEAP.",
    "Missing earned income or dependent facts for EITC.":
        "Faltan datos de ingresos del trabajo o dependientes para EITC.",
    "Tax unit has $0 earned income or exceeds the IRC \u00a7 32(i) investment income limit.":
        "La unidad tributaria tiene $0 de ingresos del trabajo o supera el l\u00edmite de "
        "ingresos de inversiones de IRC \u00a7 32(i).",
    "Childless EITC under 26 U.S.C. \u00a7 32(c)(1)(A)(ii)(II) requires at least one filer "
    "at least age 25 and under age 65.":
        "El EITC sin hijos seg\u00fan 26 U.S.C. \u00a7 32(c)(1)(A)(ii)(II) requiere que al menos "
        "un declarante tenga al menos 25 a\u00f1os y menos de 65 a\u00f1os.",
    "Tax unit qualifies for refundable federal EITC under the IRS EIC Table method.":
        "La unidad tributaria cumple el m\u00e9todo de la tabla EIC del IRS para el EITC "
        "federal reembolsable.",
    "Income exceeds the EITC completed phase-out ceiling.":
        "Los ingresos superan el l\u00edmite de eliminaci\u00f3n total del EITC.",
    "Missing facts for Child Tax Credit.":
        "Faltan datos para el cr\u00e9dito tributario por hijos.",
    "Missing facts for Additional Child Tax Credit.":
        "Faltan datos para el cr\u00e9dito tributario adicional por hijos.",
    "No qualifying children under age 17.": "No hay hijos que califiquen menores de 17 a\u00f1os.",
    "Qualifying children under age 17 eligible under 26 U.S.C. \u00a7 24(a).":
        "Hay hijos que califican menores de 17 a\u00f1os seg\u00fan 26 U.S.C. \u00a7 24(a).",
    "Refundable portion computed under 26 U.S.C. \u00a7 24(d).":
        "La parte reembolsable se calcul\u00f3 seg\u00fan 26 U.S.C. \u00a7 24(d).",
    "No refundable Additional Child Tax Credit available.":
        "No hay cr\u00e9dito tributario adicional por hijos reembolsable disponible.",
    "Awaiting federal EITC earned income and dependent facts.":
        "Faltan datos de ingresos del trabajo y dependientes para el EITC federal.",
    "No NYS or NYC EITC payable when federal EITC is $0.":
        "No se paga EITC de NYS ni NYC cuando el EITC federal es $0.",
    "Calculated as jurisdiction percentage match of federal EITC.":
        "Se calcul\u00f3 como el porcentaje del EITC federal establecido por la jurisdicci\u00f3n.",
    "No state EITC payable when federal EITC is $0.":
        "No se paga EITC estatal cuando el EITC federal es $0.",
    "Rental or K-1 income is Out of Scope under IRS Publication 4012.":
        "Los ingresos de alquiler o K-1 est\u00e1n fuera del alcance seg\u00fan IRS Publication 4012.",
    "Schedule C with inventory or employees is Out of Scope under IRS Publication 4012.":
        "Schedule C con inventario o empleados est\u00e1 fuera del alcance seg\u00fan IRS Publication 4012.",
    "Schedule C net loss is Out of Scope under IRS Publication 4012.":
        "Una p\u00e9rdida neta en Schedule C est\u00e1 fuera del alcance seg\u00fan IRS Publication 4012.",
    "Schedule C business expenses exceed the IRS Publication 4012 scope limit.":
        "Los gastos del negocio de Schedule C superan el l\u00edmite de IRS Publication 4012.",
    "Needs more information: confirm the client signed the consent form to use their tax "
    "information (26 U.S.C. \u00a7 7216). The benefit results above do not depend on it.":
        "Confirme que el cliente firm\u00f3 el consentimiento para usar su informaci\u00f3n tributaria "
        "(26 U.S.C. \u00a7 7216). Los resultados de beneficios no dependen de ese consentimiento.",
    "Return is within IRS Publication 4012 VITA scope and IRC \u00a7 7216 consent is verified.":
        "La declaraci\u00f3n est\u00e1 dentro del alcance VITA de IRS Publication 4012 y se verific\u00f3 "
        "el consentimiento de IRC \u00a7 7216.",
    "Tax refund amount or receipt month not reported.":
        "No se inform\u00f3 el importe del reembolso tributario o el mes en que se recibi\u00f3.",
    "Federal tax refunds are excluded from income and excluded from resources for 12 months "
    "under 26 U.S.C. \u00a7 6409.":
        "Los reembolsos tributarios federales se excluyen de los ingresos y de los recursos "
        "durante 12 meses seg\u00fan 26 U.S.C. \u00a7 6409.",
    "No claimant age 65+ or adult with disabilities in household.":
        "No hay solicitantes de 65+ a\u00f1os ni adultos con discapacidad en el hogar.",
    "Eligible for PA-1000 Property Tax/Rent Rebate.":
        "Cumple las reglas del reembolso de impuestos de propiedad o alquiler PA-1000.",
    "Countable income exceeds PA-1000 ceiling.":
        "Los ingresos contables superan el l\u00edmite de PA-1000.",
    "Confirm whether property is owner-occupied primary residence.":
        "Confirme si la propiedad es la vivienda principal ocupada por su propietario.",
    "Owner-occupied Philadelphia primary residence qualifies (mutually exclusive with LOOP).":
        "La vivienda principal en Filadelfia ocupada por su propietario cumple las reglas "
        "(no se puede combinar con LOOP).",
    "Property is not an owner-occupied primary residence.":
        "La propiedad no es la vivienda principal ocupada por su propietario.",
    "Missing homeowner tenure, assessment spike, tax-compliance status, or household income "
    "facts for LOOP.":
        "Faltan datos de antig\u00fcedad de propiedad, aumento del valor fiscal, cumplimiento "
        "tributario o ingresos del hogar para LOOP.",
    "Ineligible for LOOP: property taxes must be current or in an Owner-Occupied Payment "
    "Agreement (OOPA) or installment plan.":
        "No cumple LOOP: los impuestos de propiedad deben estar al d\u00eda o en un acuerdo "
        "de pago OOPA o plan de cuotas.",
    "Ineligible for LOOP: household annual income exceeds the 120% AMI limit for family size.":
        "No cumple LOOP: los ingresos anuales superan el l\u00edmite de 120% AMI para el tama\u00f1o "
        "de la familia.",
    "Meets 10-year owner-occupancy, assessment spike, tax-compliance, and 120% AMI income "
    "criteria for LOOP (mutually exclusive with Homestead Exemption).":
        "Cumple los criterios de LOOP: 10 a\u00f1os de ocupaci\u00f3n como propietario, aumento "
        "del valor fiscal, cumplimiento tributario e ingresos de 120% AMI "
        "(no se combina con Homestead Exemption).",
    "Does not meet primary-residence, 10-year tenure, or assessment spike rules.":
        "No cumple las reglas de vivienda principal, 10 a\u00f1os de antig\u00fcedad o aumento "
        "del valor fiscal.",
    "Missing Philadelphia Wage Tax withheld amount.":
        "Falta el importe retenido del impuesto sobre salarios de Filadelfia.",
    "Eligible to petition for Schedule SP-linked Philadelphia Wage Tax refund.":
        "Cumple las reglas para solicitar el reembolso del impuesto sobre salarios de "
        "Filadelfia vinculado a Schedule SP.",
    "No Philadelphia Wage Tax withheld.":
        "No se retuvo impuesto sobre salarios de Filadelfia.",
    "Parent or caretaker relative meets the state Medicaid TP 08 monthly income limit "
    "after the 5% FPL standard MAGI disregard.":
        "El padre, madre o familiar cuidador cumple el l\u00edmite mensual estatal de Medicaid "
        "TP 08 tras la exclusi\u00f3n est\u00e1ndar MAGI de 5% FPL.",
    "Parent or caretaker countable MAGI exceeds the state Medicaid TP 08 monthly dollar "
    "limit (and state lacks ACA adult expansion).":
        "Los ingresos MAGI contables del padre, madre o familiar cuidador superan el l\u00edmite "
        "mensual estatal de Medicaid TP 08 (sin ampliaci\u00f3n ACA para adultos).",
}


# Explanations written by the 4.4.0 rule engine. 4.4.0 writes "sec." where GitHub main wrote
# the section sign; both spellings are kept so either engine's text translates. Accented
# letters are written as \u escapes because the repository keeps every file 7-bit ASCII.
REASONS.update({
    "Qualifying children under age 17 eligible under 26 U.S.C. sec. 24(a).":
        "Hay hijos que califican menores de 17 a\u00f1os seg\u00fan 26 U.S.C. sec. 24(a).",
    "Refundable portion computed under 26 U.S.C. sec. 24(d).":
        "La parte reembolsable se calcul\u00f3 seg\u00fan 26 U.S.C. sec. 24(d).",
    "Childless EITC under 26 U.S.C. sec. 32(c)(1)(A)(ii)(II) requires at least one filer at "
    "least age 25 and under age 65.":
        "El EITC sin hijos seg\u00fan 26 U.S.C. sec. 32(c)(1)(A)(ii)(II) requiere que al menos "
        "un declarante tenga al menos 25 a\u00f1os y menos de 65 a\u00f1os.",
    "Tax unit has $0 earned income or exceeds the IRC sec. 32(i) investment income limit.":
        "La unidad tributaria tiene $0 de ingresos del trabajo o supera el l\u00edmite de "
        "ingresos de inversiones de IRC sec. 32(i).",
    "26 U.S.C. sec. 32(m): federal EITC requires a valid work-authorized Social Security "
    "Number for every tax filer.":
        "26 U.S.C. sec. 32(m): el EITC federal exige que cada declarante tenga un n\u00famero de "
        "Seguro Social v\u00e1lido que permita trabajar.",
    "Return is within IRS Publication 4012 VITA scope and IRC sec. 7216 consent is verified.":
        "La declaraci\u00f3n est\u00e1 dentro del alcance VITA de IRS Publication 4012 y se verific\u00f3 "
        "el consentimiento de IRC sec. 7216.",
    "Taxpayer must sign separate 26 U.S.C. sec. 7216 consent before disclosing or using tax "
    "return data for benefit screening.":
        "El contribuyente debe firmar un consentimiento aparte seg\u00fan 26 U.S.C. sec. 7216 antes "
        "de que se compartan o usen los datos de su declaraci\u00f3n para revisar beneficios.",
    "Federal tax refunds are excluded from income and excluded from resources for 12 months "
    "under 26 U.S.C. sec. 6409.":
        "Los reembolsos tributarios federales se excluyen de los ingresos y de los recursos "
        "durante 12 meses seg\u00fan 26 U.S.C. sec. 6409.",
    "Missing 26 U.S.C. sec. 6409 parameter.": "Falta el par\u00e1metro de 26 U.S.C. sec. 6409.",
    "Calculated directly via compiled QF_LIA State/Municipal Earned Income Credit Rule IR.":
        "Se calcul\u00f3 con la regla compilada del cr\u00e9dito estatal o municipal por ingreso "
        "del trabajo.",
    "Missing earned income or dependent facts for state/local EITC.":
        "Faltan datos de ingresos del trabajo o dependientes para el EITC estatal o local.",
    "No state or local EITC payable at current income/liability.":
        "No se paga EITC estatal ni local con los ingresos o el impuesto actuales.",
    "Return involves itemized Schedule A, AMT, QBI, or preferential capital-gains rate "
    "schedules outside standard Form 1040 regular-tax scope (ARCH-02 fail-closed).":
        "La declaraci\u00f3n incluye Schedule A detallado, AMT, QBI o tasas preferenciales de "
        "ganancias de capital, fuera del alcance del impuesto regular del Form 1040 "
        "est\u00e1ndar (ARCH-02 fail-closed).",
    "Household meets LIHEAP income ceiling.":
        "El hogar cumple el l\u00edmite de ingresos de LIHEAP.",
    "Gross income exceeds LIHEAP ceiling.":
        "Los ingresos brutos superan el l\u00edmite de LIHEAP.",
    "Countable net income or resources exceed jurisdiction TANF standard.":
        "Los ingresos netos o los recursos contables superan el est\u00e1ndar de TANF de la "
        "jurisdicci\u00f3n.",
    "Assistance unit does not meet TANF PRWORA 5-year bar rules.":
        "La unidad de asistencia no cumple las reglas de espera de 5 a\u00f1os de PRWORA para TANF.",
    "Exceeded state TANF lifetime/periodic time-limit clock.":
        "Se super\u00f3 el l\u00edmite de tiempo de por vida o por per\u00edodo de TANF del estado.",
    "Jurisdiction does not operate Title IV-A TANF.":
        "La jurisdicci\u00f3n no administra TANF del Title IV-A.",
    "Missing wage or unearned income facts for TANF.":
        "Faltan datos de salarios o de ingresos no derivados del trabajo para TANF.",
    "TANF requires an eligible minor child in the assistance unit.":
        "TANF exige un menor que califique en la unidad de asistencia.",
    "Minor children do not meet Title IV-A TANF citizenship / 5-year PRWORA waiting-period "
    "requirements.":
        "Los menores no cumplen los requisitos de ciudadan\u00eda o de espera de 5 a\u00f1os de PRWORA "
        "para TANF del Title IV-A.",
    "No eligible dependent child under 18 (or qualifying pregnancy) in the TANF assistance "
    "unit.":
        "No hay un menor dependiente de menos de 18 a\u00f1os (ni un embarazo que califique) en "
        "la unidad de asistencia de TANF.",
    "Family income or assets exceed jurisdiction CCDF threshold.":
        "Los ingresos o bienes de la familia superan el l\u00edmite de CCDF de la jurisdicci\u00f3n.",
    "Missing family income facts for CCDF child care assistance.":
        "Faltan datos de ingresos familiares para la ayuda de cuidado infantil de CCDF.",
    "No qualifying child under age 13 (or under 19 with special needs).":
        "No hay un menor que califique de menos de 13 a\u00f1os (o de menos de 19 con "
        "necesidades especiales).",
    "Children under age 19 do not meet CHIP immigration / 5-year bar / ICHIA requirements.":
        "Los menores de 19 a\u00f1os no cumplen los requisitos de inmigraci\u00f3n, de espera de "
        "5 a\u00f1os o de ICHIA para CHIP.",
    "No children under age 19 (and no FCEP unborn-child prenatal eligibility) in household.":
        "No hay menores de 19 a\u00f1os en el hogar (ni elegibilidad prenatal FCEP por un "
        "beb\u00e9 por nacer).",
    "No household member meets full-scope Medicaid immigration / 5-year bar / ICHIA "
    "requirements (Emergency Medicaid for labor/delivery remains available under 42 U.S.C. "
    "sec. 1396b(v)).":
        "Ning\u00fan miembro del hogar cumple los requisitos de inmigraci\u00f3n, de espera de 5 a\u00f1os "
        "o de ICHIA para Medicaid completo (Medicaid de emergencia para el parto sigue "
        "disponible seg\u00fan 42 U.S.C. sec. 1396b(v)).",
    "Awaiting PA Schedule SP eligibility facts.":
        "Faltan datos de elegibilidad para PA Schedule SP.",
    "Eligibility income exceeds the PA Schedule SP 10% forgiveness ceiling.":
        "Los ingresos de elegibilidad superan el l\u00edmite de 10% de perd\u00f3n de PA Schedule SP.",
    "Ineligible: taxpayer does not qualify for PA Schedule SP Tax Forgiveness.":
        "No cumple: el contribuyente no califica para el perd\u00f3n de impuestos de PA "
        "Schedule SP.",
    "Missing Philadelphia Wage Tax withheld and wage facts.":
        "Faltan el importe retenido del impuesto sobre salarios de Filadelfia y los datos "
        "de salarios.",
    "Missing wage or dependent facts for PA Schedule SP Tax Forgiveness.":
        "Faltan datos de salarios o dependientes para el perd\u00f3n de impuestos de PA "
        "Schedule SP.",
    "No Philadelphia Wage Tax withheld above the 1.50% discounted rate.":
        "No se retuvo impuesto sobre salarios de Filadelfia por encima de la tasa reducida "
        "de 1.50%.",
    "30% of net monthly income equals or exceeds maximum SNAP allotment.":
        "El 30% de los ingresos netos mensuales es igual o mayor que la asignaci\u00f3n m\u00e1xima "
        "de SNAP.",
    "Countable household resources exceed the applicable SNAP resource limit.":
        "Los recursos contables del hogar superan el l\u00edmite de recursos de SNAP que aplica.",
    "Missing SNAP gross limit parameter.":
        "Falta el par\u00e1metro del l\u00edmite de ingresos brutos de SNAP.",
    "No categorically eligible SNAP household members.":
        "No hay miembros del hogar con elegibilidad categ\u00f3rica para SNAP.",
})

# Work requirement, community engagement and consent explanations added when GitHub
# main's work-hours check and 4.4.0's engine were combined.
REASONS.update({
    "An approved record shows enrollment in an educational program at least half-time, as "
    "the school determines, which meets the rule for the month without an hour count "
    "(42 CFR 435.552(a)(4), (c)).":
        "Un registro aprobado muestra inscripci\u00f3n en un programa educativo al menos a medio "
        "tiempo, seg\u00fan lo determine la escuela, lo que cumple la regla del mes sin contar "
        "horas (42 CFR 435.552(a)(4), (c)).",
    "An approved record shows participation in a workfare program, which fulfills the work "
    "requirement without the 80-hour count (7 CFR 273.24(a)(1)(iv)). The agency confirms "
    "compliance with the workfare obligation.":
        "Un registro aprobado muestra participaci\u00f3n en un programa de trabajo a cambio de "
        "beneficios (workfare), lo que cumple el requisito de trabajo sin contar las 80 horas "
        "(7 CFR 273.24(a)(1)(iv)). La agencia confirma que se cumple esa obligaci\u00f3n.",
    "Approved SNAP and Medicaid records show at least 80 hours of work, community service, "
    "work program participation and less than half-time education, added together "
    "(42 CFR 435.552(a)(5), (e)).":
        "Los registros aprobados de SNAP y Medicaid muestran al menos 80 horas de trabajo, "
        "servicio comunitario, participaci\u00f3n en un programa de trabajo y estudios de menos "
        "de medio tiempo, sumados (42 CFR 435.552(a)(5), (e)).",
    "Approved SNAP and Medicaid records show at least 80 hours of working, work program "
    "participation, or both combined (7 CFR 273.24(a)(1)(i)-(iii)).":
        "Los registros aprobados de SNAP y Medicaid muestran al menos 80 horas de trabajo, de "
        "participaci\u00f3n en un programa de trabajo, o de ambos sumados "
        "(7 CFR 273.24(a)(1)(i)-(iii)).",
    "Medicaid community engagement applies to the 50 States and the District of Columbia, "
    "not the territories.":
        "El requisito de participaci\u00f3n comunitaria de Medicaid se aplica a los 50 estados y "
        "al Distrito de Columbia, no a los territorios.",
    "Needs more information: confirm the client signed the consent form to use their tax "
    "information (26 U.S.C. sec. 7216). The benefit results above do not depend on it.":
        "Se necesita m\u00e1s informaci\u00f3n: confirme que el cliente firm\u00f3 el formulario "
        "de consentimiento para usar su informaci\u00f3n tributaria (26 U.S.C. sec. 7216). "
        "Los resultados de beneficios de arriba no dependen de eso.",
})


_REASON_PATTERNS: tuple[tuple[str, str], ...] = (
    (
        r"No verified parameters in repository for '(.+)' on (.+): (.+)",
        "No hay par\u00e1metros verificados en el repositorio para '\\1' en \\2: \\3",
    ),
    (r"Missing (.+) parameters\.", "Faltan par\u00e1metros de \\1."),
    (r"Missing SNAP utility allowance parameter\.",
     "Falta el par\u00e1metro de la asignaci\u00f3n de servicios p\u00fablicos de SNAP."),
    ("Missing 26 U\\.S\\.C\\. \u00a7 6409 parameter\\.",
     "Falta el par\u00e1metro de 26 U.S.C. \u00a7 6409."),
    (r"Unknown jurisdiction code '(.+)'\.", "C\u00f3digo de jurisdicci\u00f3n desconocido '\\1'."),
    (r"Household meets the LIHEAP income ceiling set by (.+)\.",
     "El hogar cumple el l\u00edmite de ingresos de LIHEAP fijado por \\1."),
    (r"Gross income exceeds the LIHEAP ceiling set by (.+)\.",
     "Los ingresos brutos superan el l\u00edmite de LIHEAP fijado por \\1."),
    (r"Stacks 30% NYS EITC with (.+)% sliding-scale NYC EITC\.",
     "Combina 30% de EITC de NYS con \\1% de EITC de NYC seg\u00fan la escala."),
    (r"Household meets statutory (.+) eligibility criteria in ([a-z]+)\.",
     r"El hogar cumple los criterios legales de \1 en \2."),
    (r"Household failed (.+) guard\(s\): (.+)\.",
     "El hogar no cumpli\u00f3 las condiciones de \\1: \\2."),
    (r"Household qualifies for \$([\d,]+\.\d{2})/mo TANF cash grant\.",
     r"El hogar califica para una ayuda en efectivo de TANF de $\1 al mes."),
    (r"Qualifies for \$([\d,]+\.\d{2})/mo net CCDF subsidy \(after \$([\d,]+\.\d{2})/mo "
     r"family co-payment\)\.",
     "Califica para un subsidio neto de CCDF de $\\1 al mes (despu\u00e9s de un copago familiar "
     "de $\\2 al mes)."),
    (r"Child care help pays for child care a parent needs for work or training\. "
     r"Enter the monthly child care cost to see what it could pay\.",
     "La ayuda para el cuidado infantil paga el cuidado que un padre o una madre necesita para "
     "trabajar o capacitarse. Escriba el costo mensual del cuidado infantil para ver cu\u00e1nto "
     "podr\u00eda pagar."),
    (r"Qualifies for (\d+)% PA Schedule SP Tax Forgiveness \(\$([\d,]+\.\d{2}) PA tax "
     r"forgiven\)\.",
     "Califica para un perd\u00f3n de impuestos de PA Schedule SP de \\1% ($\\2 de impuesto de "
     r"PA perdonado)."),
    (r"Qualifies via PA Schedule SP for 1\.50% Philadelphia Wage Tax rate "
     r"\(\$([\d,]+\.\d{2}) annual refund\)\.",
     r"Califica por PA Schedule SP para la tasa de 1.50% del impuesto sobre salarios de "
     r"Filadelfia (reembolso anual de $\1)."),
    (r"No verified '([a-z0-9_]+)' parameter in repository for '([a-z]+)' on "
     r"(\d{4}-\d{2}-\d{2})\.",
     "No hay un par\u00e1metro '\\1' verificado en el repositorio para '\\2' en \\3."),
    (r"No verified 'snap_gross_limit_bps' parameter for '([a-z]+)' on (\d{4}-\d{2}-\d{2})\.",
     "No hay un par\u00e1metro 'snap_gross_limit_bps' verificado para '\\1' en \\2."),
    (r"Missing CCDF schedule for '([a-z]+)' on (\d{4}-\d{2}-\d{2})",
     r"Falta la tabla de CCDF para '\1' en \2"),
    (r"No verified TANF grant schedule for '([a-z]+)' on (\d{4}-\d{2}-\d{2})",
     r"No hay una tabla de ayudas de TANF verificada para '\1' en \2"),
    (r"Adult exceeded ([A-Z]+) TANF time limit \((\d+) lifetime / (\d+) periodic months\) "
     r"with no hardship waiver\.",
     "Un adulto super\u00f3 el l\u00edmite de tiempo de TANF de \\1 (\\2 meses de por vida / \\3 meses "
     "por per\u00edodo) sin una exenci\u00f3n por dificultad."),
)

_LEGAL_CITATION_RX = re.compile(
    r"\b(?:(?:\d+\s+)?(?:U\.S\.C\.|CFR|C\.F\.R\.)|IRC|IRS Publication)"
    "\\s*(?:\u00a7\\s*)?[\\dA-Za-z.()]+",
    flags=re.IGNORECASE,
)

TITLES = {
    "ELIGIBLE": ("Potentially eligible", "Posible elegibilidad"),
    "INELIGIBLE": ("Does not meet the stored rule", "No cumple la regla almacenada"),
    "MISSING_FACTS": ("More information is needed", "Se necesita m\u00e1s informaci\u00f3n"),
    "OUT_OF_SCOPE": ("Outside this tool's scope", "Fuera del alcance de esta herramienta"),
    "CONSENT_REQUIRED": ("Tax consent is needed", "Se necesita consentimiento tributario"),
    "NO_VERIFIED_AUTHORITY": (
        "No verified authority is available", "No hay una fuente normativa verificada",
    ),
    "RULE_REVIEW_REQUIRED": (
        "A published rule needs review", "Una regla publicada necesita revisi\u00f3n",
    ),
}

DISCLAIMER_ES = (
    "Este borrador es para revisi\u00f3n. No es una decisi\u00f3n ni un aviso oficial de una agencia. "
    "No se inventan datos, plazos de apelaci\u00f3n ni derechos de audiencia."
)


def translate_reason(reason: str) -> str:
    translated = REASONS.get(reason)
    if translated is None:
        for pattern, replacement in _REASON_PATTERNS:
            if re.fullmatch(pattern, reason):
                translated = re.sub(pattern, replacement, reason)
                break
    if translated is None:
        raise ValueError(
            "This rule explanation has no Spanish translation in the catalog. "
            "Request English or add and review the missing translation."
        )
    original_numbers = Counter(re.findall(r"\d+(?:[.,]\d+)*", reason))
    translated_numbers = Counter(re.findall(r"\d+(?:[.,]\d+)*", translated))
    if translated_numbers != original_numbers:
        raise ValueError("Draft translation did not preserve the source explanation's numbers.")
    original_citations = Counter(
        citation.rstrip(".") for citation in _LEGAL_CITATION_RX.findall(reason)
    )
    translated_citations = Counter(
        citation.rstrip(".") for citation in _LEGAL_CITATION_RX.findall(translated)
    )
    if translated_citations != original_citations:
        raise ValueError("Draft translation did not preserve the source explanation's citations.")
    return translated


GLOSSARY = {
    "MAGI": {
        "en": "Modified adjusted gross income. The program's rules decide which tax-based "
              "income amounts and household members count.",
        "es": "Ingreso bruto ajustado modificado. Las reglas del programa determinan qu\u00e9 "
              "ingresos tributarios y miembros del hogar se cuentan.",
    },
    "FPL": {
        "en": "Federal poverty level. Programs may use a percentage of a federal poverty "
              "guideline as an income threshold.",
        "es": "Nivel federal de pobreza. Los programas pueden usar un porcentaje de una "
              "gu\u00eda federal de pobreza como l\u00edmite de ingresos.",
    },
    "EITC": {
        "en": "Earned Income Tax Credit. Federal, state and local credits have distinct rules.",
        "es": "Cr\u00e9dito tributario por ingreso del trabajo. Los cr\u00e9ditos federales, estatales "
              "y locales tienen reglas distintas.",
    },
    "SNAP": {
        "en": "Supplemental Nutrition Assistance Program. A rule check is not an agency "
              "decision or an application.",
        "es": "Programa de Asistencia Nutricional Suplementaria. Una evaluaci\u00f3n de reglas "
              "no es una decisi\u00f3n de una agencia ni una solicitud.",
    },
}
