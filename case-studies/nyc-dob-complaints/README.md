# NYC DOB Complaints

**Recommend a 90-day inspection pilot for unit SPOPS and Queens (QN).**
Only these two segments met the workload and delay thresholds. No building class qualified.
Queens stood out for slow inspections even though Brooklyn had more complaints.

## Business question

Should the NYC Department of Buildings (DOB) shift inspection capacity toward segments with slower responses?
If so, where?

## Public dataset

NYC Open Data supplied DOB complaints for 2022–2023 and PLUTO property records.
One duplicate tied to the same DOB run date was removed from 252,686 raw rows.
That left **252,685 complaints** in the study period.

## Approach

The division median was 8.0 days from entry to inspection and 8.0 days from entry to disposition.
A segment had to meet all three conditions to qualify.

- At least 500 complaints.
- At least 10% of the workload.
- Median time to inspection at least 7 calendar days above the division median, or 15 days in total.

## Key findings and data traps caught

The independent R rebuild read the raw CSVs and caught a `.00000000` suffix on PLUTO `bbl` identifiers.
A regular expression removed the suffix during import.
SQL and R then agreed on all live outputs and all five synthetic fixtures, with floating-point differences within 1e-9.

| Borough | Complaints across all property types |
|---|---:|
| Brooklyn | 93,018 |
| Queens | 62,218 |
| Manhattan | 51,350 |
| Bronx | 35,210 |
| Staten Island | 10,884 |

The property join gap was 7.43%. There were 233,935 footprint matches and 233,916 PLUTO matches.
Community board prefixes supplied 18,764 borough assignments.
Five complaints lacked both a PLUTO match and a valid prefix and are outside the table.

Complaint missingness was 3.07%. Checks flagged 7,664 inspections dated before entry,
99 records missing the inspection date, disposition date and disposition code, and one invalid disposition date.

## Recommendation and operational holds

- **Operations (Option A)** — Pilot the change in SPOPS and Queens.
- **Building class (Option B)** — Keep the current allocation across building classes.

Before launch, DOB Enforcement leadership and the owner must approve the codes that protect urgent and life-safety cases.
The owner must set a firm review date. It remains open.

Define before-and-after measures for timeliness, disposition lag and coverage across all five boroughs.
Maintain minimum field inspection coverage in each borough.
Roll back immediately if response times worsen in any non-target borough or for urgent or life-safety cases.

## Verification against the published reference

After lock, the team opened the NYC Comptroller’s *Audit of the New York City Department of Buildings' Enforcement of Building Codes*
(ME24-059A, April 21, 2025). It found that 311 complaints drove almost all enforcement.
Among one- and two-family properties, Queens led in complaints (31,878), violations (41%) and penalties ($14.7 million).

A post-lock count using PLUTO classes for one- and two-family homes yielded 71,846 complaints,
within 3% of the audit’s 74,035. The blind analysis flagged Queens for timeliness, while the audit highlighted volume.
The audit did not assess complaint-to-inspection time or provide a benchmark for the 8.0-day medians.
Its equity, penalty and plan review questions require internal DOB records absent from this snapshot.

The Queens overlap is consistent with the audit. The strongest evidence here concerns the integrity of the analysis process.

## Deliverables

[Executive report (PDF, 3 pages)](case01_nyc_dob_executive_report.pdf)

![Dashboard overview](screenshots/dashboard_overview.png)

[Back to the workflow](../../README.md)
