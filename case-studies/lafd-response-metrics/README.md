# LAFD Response Metrics

**Pause apparatus repositioning for 60 days to correct dispatch logging and timestamps.**
Unusable arrival times affected 15.21% of eligible emergency unit records, exceeding the 15% limit.
Six districts met the numerical delay thresholds, but the data-quality rule takes precedence.

## Business question

Should the Los Angeles Fire Department (LAFD) reposition apparatus toward districts with slower emergency response?

## Public dataset

LAFD’s computer-aided dispatch (CAD) response data contained **867,984 unit-dispatch rows**.
No exact duplicates were removed.
The analysis retained and disclosed 145,145 repeated unit-dispatch keys with non-identical records (164,794 excess rows).

## Approach

The primary measure was time from call to first arrival per incident.
A second calculation counted each responding unit separately to test how the choice affected results.

The arrival-time check excluded non-emergency and cancelled dispatches, where a blank arrival is expected.
Of 834,143 non-cancelled emergency unit rows, 126,885 had missing, unparseable or invalid on-scene times.
The table below reports final row classifications separately from that check.

| Final classification | Unit rows |
|---|---:|
| Invalid scope or identifier | 97 |
| Non-emergency | 33,839 |
| Emergency cancelled | 0 |
| Emergency with incomplete or invalid time | 126,849 |
| Valid emergency arrival | 707,199 |

## Key findings and data traps caught

| Call to arrival | Observations | Median | 90th percentile |
|---|---:|---:|---:|
| First arrival per incident | 215,434 | 314.2 s | 463.9 s |
| Each responding unit | 707,199 | 414.4 s | 848.1 s |

Unit records disagreed on district (`first_in_district`) for 161,798 valid emergency incidents.
Each incident took the first-arriving unit’s district.
Records also disagreed on PPE level for 55,595 incidents.
Checks identified 5,557 midnight rollovers and 18,879 missing `en_route` times.

Districts needed at least 500 observations, a 90th percentile at least 60 seconds above the benchmark
and a median at least 30 seconds above it.
Districts **19, 5, 77, 79, 91 and 92** met all three thresholds under the first-arrival rule.
Counting units separately raised that number to 24. The PDF lists those districts.

SQL and the independent R rebuild agreed on keys, list lengths, strings, booleans and integer counts across all 867,984 rows.
Floating-point results agreed within 1e-9.

## Recommendation and operational holds

**Option C takes precedence.** The recorded Option A count is zero because the quality rule blocks repositioning.
The six districts remain diagnostic leads only. Correct the CAD records and rerun the analysis to decide between Options A and B.
The target review date remains open.

Lock the arrival definition before comparing districts again.
Report non-emergency calls, cancellations and incomplete timestamps separately.
Any pilot must preserve life-safety dispatch priority and closest-unit rules.
District coverage floors must meet statutory staffing minimums.

## Verification against the published reference

After lock, the team checked LAFD’s *How We Calculate Results* methodology and citywide summary.
LAFD measures emergency response from first contact to the first standard unit on scene.
It uses the first button push, removes negative intervals and intervals over 24 hours,
and trims the highest and lowest 1% each month.

The case also separated non-emergency calls, disclosed incomplete times and used first arrival per incident.
The comparison checked definitions and scope. Different filters, trimming and periods prevent a direct comparison with published averages.

## Deliverables

[Executive report (PDF, 5 pages)](case03_lafd_response_executive_report.pdf)

![Dashboard overview](screenshots/dashboard_overview.png)

[Back to the workflow](../../README.md)
