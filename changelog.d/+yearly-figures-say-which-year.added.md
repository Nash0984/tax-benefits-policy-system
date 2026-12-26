Pages and results now say which year's amount a yearly figure uses when it may be out of date
(`rules/figure_years.py`). 1,752 figures that change every year by law, such as Medicare Savings
Program resource limits, state median income, state tax brackets and unemployment maximums, hold
one amount for several years. A result card, chapter page, chat source or rule map step dated
outside the year the figure's source names says "This uses the 2025 amount of ... The amount for
2026 is not confirmed."; this covers an earlier year's amount used for a later date and a later
year's amount used for an earlier date, such as the 2027 Medicare Savings resource limits stored
from 2025. Where the source names no year, the note gives the date the figure was last checked.
Every dollar figure is placed in one group: yearly by law, changed by a legislature or agency, or
fixed. Tests stop a new yearly figure from being stored without an end date or for several years.
