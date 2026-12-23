# Austin Open Policing

**Hold vehicle search policy changes and conduct a 90-day supervisory audit.**
Stop type was missing for 22.82% of stops, above the 15% ceiling.
The stops missing a type included 2,425 searches whose scope could not be verified.
Relying on labeled vehicle stops alone risks selection bias.

## Business question

Should Austin change its vehicle search policy based on how often officers conduct discretionary searches and how often those searches find contraband?

## Public dataset

The Stanford Open Policing Project recorded **483,255 traffic stops** in Austin, Texas, from 2006 through 2016.
Of those, 372,991 were labeled vehicular and 110,264 lacked a stop type.

## Approach

The analysis separated discretionary searches from mandatory searches, including inventory searches and searches incident to arrest.
The search rate measures how often a stop led to a discretionary search.
The hit rate measures how often a discretionary search found contraband.

These comparisons are descriptive. Higher search rates alone cannot establish bias.
Average hit rates can also hide differences in the threshold for deciding whom to search, a limitation called *infra-marginality*.

## Key findings and data traps caught

| Group in labeled vehicle stops | Discretionary search rate | Rate relative to White drivers | Contraband hit rate |
|---|---:|---:|---:|
| Black | 8.06% | 3.06× | 26.46% |
| Hispanic | 7.56% | 2.87× | 27.41% |
| White | 2.63% | 1.00× | 24.21% |

The overall discretionary hit rate was 25.79%.
No segment met the primary rule for a hit-rate gap against the overall benchmark. In a separate comparison with the largest peer group, 2006 met both thresholds, but neither comparison authorizes Option A or Option B.

Of 16,831 conducted searches, 16,614 were discretionary, 215 mandatory and 2 unclassified.
The analysis also disclosed 46 mixed-basis searches separately.

Additional checks found several reporting problems.

- 35,718 rows matched exactly on the recorded attributes.
- Raw search indicators contained 22 unrecognized patterns for true or false values.
- Two stops used the undocumented value `other` in `search_basis`.
- Drug contraband may have gone systematically unrecorded in 2006–2009. This needs verification.

## Recommendation and operational holds

Both evaluations selected **Option C**. Hold policy changes, run a 90-day supervisory audit and correct the reporting gaps.
Verify the missing stop types and obtain definitions for undocumented codes before interpreting them.
The target review date remains open.

Preserve officer-safety exceptions for mandatory and other non-discretionary searches.
This recommendation authorizes no live system changes, officer discipline or public releases.

## Verification against the published reference

After lock, the team compared the analysis with Pierson et al. (2020), *Nature Human Behaviour*.
The paper’s municipal search analysis covered Nashville, New Orleans, Philadelphia, Plano, San Diego and San Francisco.
**Austin was outside that six-city analysis.**

Both approaches independently excluded non-discretionary searches from the outcome test and recognized the limits of average hit rates.
The paper’s data-quality cautions also support taking the missing stop types seriously.

Across the six cities, search rates were 9.5% for Black drivers, 7.2% for Hispanic drivers and 3.9% for White drivers.
Hit rates were highest for White drivers (18.2%), followed by Black (13.9%) and Hispanic drivers (11.0%).
Austin’s hit rates went in the opposite direction. The recommendation follows Austin’s records and their limitations.

## Deliverables

[Executive report (PDF, 5 pages)](case02_austin_policing_executive_report.pdf)

![Dashboard overview](screenshots/dashboard_overview.png)

[Back to the workflow](../../README.md)
