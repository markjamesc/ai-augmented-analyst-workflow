# When to reopen a stage

Keep the original evidence. Append numbered versions and repeat every dependent gate and lock. Use the latest approved inputs throughout.

| Change | Resume work |
| --- | --- |
| Live commitment ledger changes or a review date passes | Continue with the frozen view. A deliberate refresh with `--new` requires a new Stage 1 gate, lock and dependent checks. |
| Objective, options or Stakeholder threshold | Obtain a fresh Stage 1 lock and repeat all later stages. |
| Stakeholder cost, value, reach, unit or horizon changes | Reopen the supplying stage for a fresh Stakeholder lock. Repeat dependent checks, review and relock the plan. Changes after first G4b PASS take fallback unless the original plan is restored. |
| Meaning of a term or framing | Return to Stage 2 for approval, rerun feasibility and repeat dependent stages. |
| Schema only, with meanings unchanged | Repeat feasibility and replace affected downstream evidence. |
| Planned experiment reaches its outcome snapshot | Keep the plan in force at first assignment and the complete Stage 3 receipt history. Repeat G2F, G3S and G3K, refresh reviews, supersede and relock before Stage 4. A changed plan needs a new version and takes fallback if locked after assignment. |
| Approved snapshot | Initialize a fresh run, repeat source checks and feasibility, and rerun dependent execution. Keep the original run start. |
| Design, assumption or plausible range | Review and lock Stage 3 again, then repeat Stages 4 and 5. |
| Implementation or dependency | Repeat Stage 4 execution, independent rebuild and lock, then Stage 5. |
| Conclusion or claim | Repeat Stage 5 critique, Analyst sign-off and Stakeholder lock. |
| A hold trips | Read the [unsigned notice](monitoring.md). Open a review or a new request. Retain the original locked decision. |

**Mode B with a missing or undetermined input.** If a Track A input to the ordinary decision is missing or infeasible, or if rounding changes its action, Stage 4 stops with `Cannot determine ordinary action` and does not lock. Keep the original result files. If Track A failed to report a measurement that exists, correct Track A and repeat Stage 4 execution, the independent rebuild and the lock. If the measurement itself is unavailable and a new data snapshot is needed, start a fresh run. If the decision rule must change, reopen Stage 1 for a fresh Stakeholder lock, state the agreed action for missing data, and repeat every later stage. If only the Stage 3 design needs correcting, review and lock Stage 3 again and repeat Stages 4 and 5. Keep the current policy while the run is stopped. Do not fill in the missing value or copy Track B's value into Track A.

## Changed thresholds in the harness

Gate 1 scans the latest Stakeholder logs for both stages. If it flags the previous threshold in `stage2.md`, record the Stakeholder's updated Stage 2 round with `harness stakeholder "$run" 2 --file /path/round2.md` before retrying Gate 1. Keep the old round and declare only the current threshold in Stage 1. Relock Stage 1, update the question and repeat Stage 2 approval and downstream checks.

## Stage 2 handoff

Before lock, share definitions, declared keys, value-free transformations and structural lineage only. Remove defaults and examples that contain data. If the schema confirms the framing without a material surprise, the Parent can record a short confirmation and lock the first round. Once a Stage 2 log exists, every new round requires the Stakeholder.

After lock, run project G2F or `python3 -m gates.harness feasibility "$run"`. The slim check uses the frozen snapshot digest and schema for freshness and drift, table and field population for coverage, declared SQLite foreign keys for join integrity and a missingness check for referenced fields. It cannot infer a source refresh deadline or an undeclared join. Review those separately against the locked definitions.

An empty array permits Stage 3. Exit 1 returns only the term and failure type. Keep diagnostics and all quantitative evidence out of framing, including briefs and logs. Exit 2 requires investigation before retrying.

For an incomplete field whose meaning still holds, record the Stakeholder's explicit acceptance on a line such as `FEASIBILITY_ACCEPT secret field_incomplete` in the next round. Obtain a new Stakeholder lock and rerun feasibility. The line also counts in the first Stage 2 round when the Stakeholder states it explicitly and confirms the lock. When Stage 2 is locked again, only a round recorded since the previous lock counts. The simulated Stakeholder may do this in a simulation. A Parent lock cannot accept a limitation. No acceptance covers `field_majority_missing` or any other failure that leaves a term unusable. Drop or replace an unusable term and reopen Stage 1 if its required declarations change.

## Historical holds

The [optional ledger](hardened_harness.md#optional-commitment-ledger) assigns the original cases to `building_inspection`, `policing` and `emergency_response` respectively. Missing labels keep a hold visible in every domain. Overdue and undated holds remain active. The three restrictions in [legacy_holds.json](../requests/legacy_holds.json) remain active until authorized review. Each source digest covers its original index row without the newline. Run `python3 -m gates.legacy_holds` to check them. Keep V2 evidence marked `unverified_v2` and reference any new verified run separately.

## Corrections to ranges and holds

Use numbered successors such as `plausible_ranges_v2.json` and `holds_v2.json`. Before execution, correct the declaration and repeat Stage 3 review and lock. If Gate 4 is interrupted before it writes a receipt, preserve the original result files and use numbered successors. Overwriting them can hide when execution began. After execution, changing the rule or ranges also requires fresh Stage 4 execution and lock. Unchanged implementation files retain their Track B capture. A supplemental post hoc range can use the existing locked rule at Stage 5. Disclose changes and withdrawals. Regenerate fragility, repeat the existing critique for any changed finish subject and obtain new sign-off and lock. A failed registration alone needs only `register-holds`. Use the original workflow commit to replay runs with earlier runner hashes.

To retract a mistakenly added optional post hoc file, append a successor with schema_version 1 and an empty ranges list. Retain the original and review the correction in the finish packet.
