Federal regular tax on taxable income under $100,000 now comes from the IRS Tax Table, as the
Form 1040 instructions require: each row ($25 wide to $3,000, then $50 wide) is taxed at its
midpoint and rounded to the dollar. The Navigator taxed the exact amount, so a head of household
with $11,850 of taxable income owed $1,185 instead of $1,188, and the Child Tax Credit and
Additional Child Tax Credit split was off by $3. The screener and the rule map's calculation
share `tax_table_income_cents`; conformance vector 16 now expects $1,188 and $3,212.
