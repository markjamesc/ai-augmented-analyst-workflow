# Changelog

All notable changes to this design draft are recorded here. Dates are America/Chicago.

## v3.1.3 (2027-01-01)

1. After an interruption, `harness resume` finishes paired gate and lock records, preserves incomplete captures and separates unfinished execution evidence. The handoff runner distinguishes refusals from interrupted work. A fresh request can acknowledge a pause line without accepting edits to earlier ledger entries. Superseded technical locks retain their withdrawal time.
2. Independent reviewers confirm the packet and checks they completed. An incomplete outside review can go to the designated fallback role. A finished rejection requires a changed packet. Timeouts stop workers even when the launcher has exited. Killing the harness stops them too. The sign-off brief records fallback checks. Review captures bind stderr to its checksum so a lost usage-limit notice cannot turn a failed attempt into a pass.
3. The procedure clarifies the ledger format, lock responsibilities, fallback commands, review costs and handling of partial Track B files. The Parent and Stakeholder handle blockers through Gate 5. The only owner request during a run is the final `signed off`.
4. Stage 1 distinguishes phrases such as “worked out” from scope exclusions. Stage 2 recognizes compact calendar days and allows extra fields on explicitly joined rows. Stage 5 accepts trailing decimal zeros on numeric movement coordinates while preserving exact categories and numeric differences.
5. The Chicago fixtures exercise local-day joins and a decision at an exact boundary. Earlier v3.1.2 evidence remains compatible. Use the original runner for a live run whose file hashes differ.
6. Gate 1 rejects “We will leave contract work out” unless the confirmed recap excludes contract work.

## v3.1.2 (2027-01-01)

1. Stages 1 and 2 take their locks from the Stakeholder round. Use a separate live Stakeholder or the simulated lock in simulation. The Parent handles repairs and locks Stages 3 and 4. Request the owner's `signed off` only after Gate 5 passes.
2. Init refuses SQLite snapshots with pending WAL data, including databases reached through links. Input errors name stray files. Source imports handle long quoted CSV fields. Evidence readers reject malformed rows and duplicate headers while allowing a leading unnamed row index.
3. Feasibility recognizes dotted columns, hyphenated source names, accented names and notes beside required fields. It checks padded column names in questions and checks the actual keys when an export lacks a unique index. Lineage counts coverage once per key group and checks repeated joins once per assessment.
4. Stage 4 reads UTF-8 in R while keeping C sort order. Trace checks recognize anonymous temporary files and sandbox shutdown. Numeric comparisons preserve large integer differences and report mismatches for finite versus infinite values. Captures and locks remain valid across time zones.
5. Plumbing now includes stress cases, owner contact checks and a five-stage repair rehearsal. The full suite also rehearses a wait decision and an ordinary CSV decision. A rehearsal announces when the host cannot run the real Stage 4 sandbox. Replay continues to accept v3.1.1 evidence.

## v3.1.1 (2026-12-31)

1. Post-lock lineage now checks each field on the same rows as feasibility. Fields blank outside an `Across rows where` population, such as a cancellation code on flights that flew, no longer trigger `field_majority_missing`, `LINEAGE_MISSINGNESS`, `LINEAGE_UNPOPULATED` or `LINEAGE_DRIFT`. A field also named for all rows, or on no such line, is still checked over the whole table. Missingness and drift follow the populations in every run, as feasibility does. The majority test still applies only from v3.1.0.
2. An edge between two fields of the same record no longer needs a unit conversion. Both nodes must share a source and table, and the join keys must be exactly the source's `declared_keys`. Edges between sources or tables, node units and term units are checked as before.
3. `python3 -m gates.harness replay <old_run_root>` reruns the current Stage 1 and Stage 2 checks, post-lock lineage and feasibility on a scratch copy of an old run. It leaves the original unchanged, creates no locks and refuses sealed paths and symlinks. Each lock must name the latest receipt of its stage, and the attempt records and receipt history must be intact. Only the runner files and workflow version may differ from the current ones. Replaying at least one old real run is now a required [release check](docs/multi_source_lineage.md#release-replay).
4. Plumbing now takes a three-source run with fields blank by design, a view-bound join and a many-to-many match through the Stage 2 lock, lineage and feasibility. The third source joins only the second, so its path to the first is a chain.
5. A lineage node can declare that a blank means absent, for example a present-weather code left blank in fair weather. It needs both `blank_means`, the documented meaning, and `reported_with`, another reading of the same table. A blank counts as missing only where that reading is blank too. Lost reports, fields that are never filled and a feed that stops partway are still flagged. Keys, time fields and condition fields cannot vouch for a blank. See [blanks that mean absent](docs/multi_source_lineage.md#schema-for-stage2lineagejson).
6. A period column declared as `time_basis` is no longer read as a date. Season labels, month numbers and similar periods no longer trigger `LINEAGE_FRESHNESS`. A year, month or quarter now covers its whole span, where an integer year used to be read as a day about 4700 BC and could add `LINEAGE_EXPIRED_MAPPING`. In a column named for years or months, a stray number such as 0 or 9999 is ignored and the years beside it are still checked for freshness.
7. Feasibility and lineage test missingness on the same periods. Both use the declared `time_basis` first, and an edge's `effective_time` date no longer replaces it. Expect new flags where feasibility used to test another column.
8. A single row, or a period with less than 5% of the average period's rows, no longer counts as a period of its own. Its gaps still count in the overall test.
9. Older or newer rows in a lookup table no longer expire a mapping when nothing uses them. Every row of the referencing side still counts.
10. Timestamps count on the date as written, so a UTC offset no longer moves evening readings into the next day.
11. Freshness allows one day between linked sources, because an overnight flight can land the day after the weather ends. Larger gaps are flagged as before.
12. A field written as `table.field` is checked in that table alone. It is no longer scored over all rows because another table has a field of that name there, nor in unrelated tables and views. A bare name on a condition line, also inside the condition, means only the tables that have the condition fields.
13. Once the question marks fields with backticks, an unmarked ordinary word that equals a column name no longer requests a check. Mark every field you want checked. Unmarked names with an underscore, a digit or inner capitals still count.
14. Conditions with decimals, such as `rate` = 0.1, now match equal values in REAL columns.
15. The unit column is read on the same rows as the field. A long table with rain in mm and wind in knots no longer gives `LINEAGE_UNIT_MISMATCH` when the question reads one of them on an `Across rows where` line. If it reads both, repeat each condition in the `filter` of its own node. Without that, or with a wrong unit inside the rows, the mismatch stays.
16. A blank unit no longer counts where the reading is blank too. An empty unit beside a reading still does. Letter case is ignored in words such as `Minutes`, but not in symbols such as `mW` and `MW`. The same comparison applies between nodes, terms and source declarations.
17. Dictionary units such as `m3`, `ug/m3`, `quarter`, `tenths of millimeters` and `thousands of USD` pass the pre-lock scan, also where a conversion names them and in retired drafts. Numbers beside a unit are scanned as before, and phrases such as `a quarter` or `quarter late` are still refused.
18. Hold thresholds follow the written scale. “$10k” matches 10000 USD or 10 thousand USD, and 5% matches a proportion of 0.05. A bare 10 with `USD` used to pass for “$10k” and is now a mismatch. So are 5 with `proportion` for 5%, 10000 with `thousand USD` for “$10,000” and 10 with `visits` for “10k visits”.
19. Negated bounds state the limit to hold. “Must not drop below 40” is now `>=`, like “not fall below” before, and no longer `<`. Conditions such as “do not expand if coverage is below 40” stay `<`. A currency mark before the number no longer hides the bound, so “must not exceed $10k” is `<=` and the reversed operator is a mismatch. Hold drafts use the same reading.
20. A view that SQLite cannot read, such as one over a dropped table, no longer stops the catalog. Using it is refused before the lock with `FEASIBILITY_VIEW_UNREADABLE` or as an unknown lineage table.
21. Blank lines at the end of a CSV no longer break init. A blank line between records or a line of the wrong width still does, and the message names the line.
22. With more than two sources in lineage, the Stage 5 conclusion must say what each source after the first contributed, on its own line. One `Second source` line used to pass for all of them. Write `Source <source_id> changed the answer`, `confirmed it` or `added nothing`, or count on with `Third source`. If two IDs differ only in letter case, the line must match the case. The rule for two sources is unchanged. See [the wording](docs/multi_source_lineage.md#v31-checks).
23. `mode-check` finds a model's split table, the assignments of an `already_run` experiment and a decomposition dimension in the approved source that holds them, and prints which file it read. Gate 4 finds the assignments in the same way. Before, only the primary database was searched, so a table in another source was reported as unknown.
24. The Analyst sign-off brief hashes every approved source before it says the input data are unchanged, and names a changed one. It used to hash only the primary database. A reviewer trace that opened any approved source is now flagged, as for `data.sqlite`.
25. `replay` now also checks Stages 3, 4 and 5 when the old run has them. New rows cover the technical and sign-off locks, gate checks, design, analysis mode, fragility, sensitivity, reviews, isolated tracks, disclosures, sweeps, holds and hold registration. Both tracks are rerun on the scratch copy. Without a sandbox or interpreter the recorded sources, outputs, actions under the locked rule and generated adversarial cases are checked instead, and the row says so. Stages the run lacks show `not present` and do not fail. The Stage 1 and Stage 2 rows are unchanged. See [release replay](docs/multi_source_lineage.md#release-replay).
26. Replay does not fail an old run for its version. It reads Stage 4 manifests by the recorded workflow version. It accepts a saved feasibility record that passed for the current lock before the gate, without comparing it word for word, because a newer version can list more terms. A newer interpreter or library that gives the same track outputs is named in the row and does not fail it.
27. Replay stops with an error if any check changes the scratch copy.
28. Drift places numeric months such as 202612 and 202701 one step apart. The two halves used to split at the end of a year, which could hide or invent `LINEAGE_DRIFT`.

## v3.1.0 (2026-12-30)

1. Stage 1 records the business rule in the owner's words. Tool settings stay in design files.
2. Run `mode-check` on the decision draft before locking it. With `--spec` it also checks that the decision states every experiment, valuation or decomposition branch action.
3. Models support absolute or relative minimum gains, gains in every group, strict score cutoffs and an interval lower bound above zero. Either model mode can cite the agreement directly in Stage 3.
4. Practice runs write only verdicts, field identifiers and defect codes.
5. Replace malformed lineage drafts without losing the scan for leaked data.
6. The runner records v3.1.0 and applies the new requirements to new runs.
7. A decomposition must clear both a meaningful-change minimum and a chance test. Otherwise keep current policy and watch.
8. Declare a plausible range for every decision input. Register a watch condition or explain why none is needed.
9. Carry material side metrics from framing to the result, including their changes.
10. Switch sources or narrow the question if more than half the needed readings are missing overall or in a period.
11. Explain what the second source contributed to the answer.
12. Move retired drafts into each stage's indexed history with a reason, time and digest.
13. Recompute sensitivity independently in SQL and R and check that both select the same actions. When rounding would change the action, the report, both sweeps and Gate 5 keep the action on the saved values and give the reason.
14. When a controlling mode falls back, its verified action is the decision. The ranges then describe the measured rule only. Both sweeps must still agree, except that builds on opposite sides of a bar (`builds_straddle_bar`) or root-cause builds that disagree about the explanation (`attribution_disagreement`) may differ if the conclusion discloses it. Both sweeps can also record a missing baseline with its reason.
15. Explicit `FEASIBILITY_ACCEPT` lines count when the Stakeholder confirms them, including in the first Stage 2 round. They never cover `field_majority_missing`.
16. `mode-check`, Gate 1 and Gate 2 refuse framing without a `SIDE_METRIC` line.
17. Per-period missingness needs a real period column. Reading times and rows without a period no longer form periods.
18. `dry-run` works only on simulation runs, logs each call and writes outside the run.
19. Archived drafts follow the scan rules of their active family. While an older draft remains, the newest can be archived only after its successor exists. A sole remaining draft can be archived without one.
20. An acceptance condition named in `model_decision` must match `ml_design`.
21. Mode B still stops at Stage 4 when its ordinary decision input cannot determine an action. The re-entry guide documents the recovery steps.
22. The Designer declares the analysis period before Stage 2 feasibility and Stage 3 design. Date and timestamp columns count as periods only when declared as lineage `time_basis` and repeated across rows.
23. Stage 1 templates and Designer guidance list the exact root-cause lines, including `Chance test: interval excludes zero`, `Minimum meaningful change: contribution threshold` and `Root cause unexplained: keep current policy and watch`.

`python3 -m gates.harness plumbing` checks rule boundaries, the stage sequence, agreement between gates and validators, scanner exceptions and leaks, and selection of current drafts. It uses synthetic inputs and local capture stand-ins.

## v3.0.0 (2026-12-30)

V3 adds provenance and read-only Stage 4 isolation; the Stage 2 boundary and post-lock feasibility; fragility and structured holds; adversarial testing; the optional commitment ledger; the notification-only monitor; four optional analysis modes plus the mode-selection guide; and multi-source lineage.

- V3 Milestone 13 adds optional multi-source lineage for joins within and across frozen SQLite and CSV inputs. Stage 2 checks structural declarations before lock and tests join integrity and data quality afterward. Stage 4 records which sources each track opened and checks them on replay.

- V3 Milestone 12 brings model verification, experiments, root-cause analysis and tradeoffs to the slim harness, including supported combinations and a blind Stage 3 mode check. It tightens score comparisons, withdrawn-plan fallback, attribution checks and tradeoff figures.
  - Stage 4 isolation supports R through system alternatives. Feasibility can check eligible rows. Fragility compares inputs and limits robustness claims after pair withdrawals. Executive briefs name the recommendation and remove repeated findings.
  - PDF action checks handle wrapping and typography. Framing accepts more verbatim rejections and explicit confirmations. Relock checks respect current approvals, hold checks recognize attached units and monitoring distinguishes reviews across locks. The orchestration guide covers chat confirmations and Analyst sign-off.

- V3 Milestone 10 adds optional cost and benefit tradeoffs with locked Stakeholder figures, independent net benefit checks, break-even and single-figure sensitivity. Synthetic experiment and ordinary fixtures reach G5P. Mode A and B combinations have focused contract tests only.

- V3 Milestone 9 adds optional root-cause analysis with a reviewed plan, reconciled mix and rate contributions, data-quality fallback and checked Stage 5 attribution.

- V3 Milestone 8 adds optional randomized experiments with pre-launch commitments, independent effect verification and fallback decisions.

- V3 Milestone 7 adds opt-in project model verification, paired uncertainty, identification review and execution provenance. D1 now permits the single locked Mode B decision path before G4b. A documented Stage 3 duplicate-profile exemption converts only the identical-profile failure to a warning. Clean None runs retain their existing checks.

- V3 Milestone 6 adds optional Stage 3 input pairs and bounded Stage 5 joint fragility checks. Reports retain single-input results and the locked action. The full-cap calculation took 1.295 seconds for ten pairs and 100,000 tested joint points.

- V3 Milestone 5 adds a manual, notification-only hold monitor and independent missed-run check. The selected locked track runs in isolation on a fresh snapshot. Unsigned results and local review requests stay outside the run.

- V3 Milestone 4 adds an optional append-only commitment ledger, domain filtering and frozen Stage 1 citations. The owner retains the five-column index. Historical proposals require confirmation in the existing round. Rejected cited values and dates no longer trigger disclosure errors in replies. Runner identity adds the commitments schema and capability. The copied runner inventory in `test_combined_l144_and_version_check.py` includes `commitments.py`. No existing assertion changed.

- V3 Milestone 3 adds seeded adversarial coverage and synthetic sensitivity before the existing Stage 3 review. A removed numeric threshold requires a new Stakeholder lock. Gate 5 checks priority decisions against the conclusion and submission. An external publication receipt checks the locked action, restrictions, reason and simulation label in the final PDF.
- Targeted build evidence on 2026-12-29 includes 20 new tests in 58.289 seconds. The 26 independent examples and 30 generated cases ran together in four track invocations. All 26 mutation checks across 20 defect types detected their expected signals with zero clean-control alarms. Six minimized regressions are retained. In the blinded reviewer audit, Claude classified all six synthetic subjects correctly: three defective and three clean. Full discovery was outside this build.

- V3 binds plausible ranges at Stage 3, reports one-input fragility and post hoc changes in the existing Stage 5 critique, and registers approved holds with the finish lock. Project gates validate optional design declarations and require reviewed hold companions for V3 owner holds.

- V3 slim Stage 4 isolates each track with read-only inputs and verifies execution provenance separately from parity. Gate receipts preserve path order for nested results and retried attempts.
- A valid review rerun can resolve earlier crashes, missing or malformed verdicts, omitted effort or prompts, and invalid or conflicting model labels. Earlier findings and the first response hash are retained. Evidence tampering and use of the builder model still block review.
- Replay V2 slim runs with their recorded workflow commit. V3 never reinterprets a V2 approval as a V3 approval.
- V3 development adds review identity records, post-lock feasibility, Stage 4 project provenance checks and an active register of V2 restrictions.

- Added collaborative Stage 1 decision framing, modular tidyverse Track B guidance and Stage 4 complexity modes. Bound captures to CLI names, expanded disclosure and lock checks, restricted scratch files to reviewed code and inputs, and capped track timeouts at 86,400 seconds.

- Added the [hardened five-stage harness](docs/hardened_harness.md) with replay of current passes, role-checked locks, catalog and disclosure checks, captured review and Track B evidence, and fixture and live execution of both delivered entry points.
- **Stage 5 recommendation trace when the fallback action is taken (D4, local, 2026-12-14).** Design-owner ruling. The G5/G5P check "Claim <id> trace uses locked options" required if_condition_fails to differ from action. When the applied action is the locked decision rule's fallback (case03: "stop after the current cycle") no different action exists, so a true recommendation could never pass. Now if_condition_fails may equal action only when action equals decision_rule.fallback and alternative_why is non-empty and names a locked rule branch (a decision_rule.branches key) whose action differs from action, i.e. the branch that would have produced a different action. When the action is not the fallback, if_condition_fails must still differ from action; alternative must still differ from action in every case. Files: gates/stage_gates.py (recommendation_trace_checks), gates/tests/test_d4_fallback_trace.py (6 tests). Found by a rehearsal at 177b706. Nothing pushed.
- **Stage 3 declared forward references (D1, local, 2026-12-14).** Design-owner ruling (gate changes delegated by the owner). The R design contract (dd7dc47) requires the locked design to name Stage 4 files before they exist; the rc2 M8 reference lint failed them, so no real run could lock Stage 3. Now a missing path is accepted at Stage 3 when, and only when, the locked design's methodology declares it in operational.validation_components (R-A, R-B builder scripts, harness, configuration, input extract), receipt_dependencies or replay_outputs; it is listed as FORWARD <path> (package lint output "forward", and the G3/readiness lint detail). Every other missing path still fails at Stage 3. G4d adds "Declared forward references (D1) exist at Stage 4" and fails while any declared path is still missing. Declared forward paths are outside the Stage 3 package closure (package manifest), so the Stage 3 technical lock stays valid when Stage 4 creates them (without this the rehearsal's G4a failed "Stage 3 technical lock valid": package manifest not current). Files: gates/package.py (declared_forward, missing_forward, lint_full, closure), gates/stage_gates.py (G4d), gates/tests/test_d1_forward_refs.py (6 tests). Found by a rehearsal at 839dccd. Nothing pushed.
- **Baseline v1 docs (local, 2026-12-14).** First-patch wording from the 10-case Grok-only comparison (patched 9 of 10 right answers vs old 7 of 10): each `applies_when` condition is marked `source: locked` or `source: analyst`, and an analyst-added check with no recorded result is a carried limit, not a fallback trigger; a randomized assignment with passed balance checks meets the causal premise for the ITT effect; a decisive condition is an owner threshold or locked condition; the claims ledger covers decision-bearing or numeric sentences. Files: docs/stages.md, docs/judgment_checks.md, docs/roles/lead-designer.md, risk-reviewer.md, second-designer.md (docs/rules.md unchanged). The r2 wording round was tried and dropped; the interval and printed-inputs checks stay in gate code. The docs-wording test in gates/tests/test_grounded_stages_235.py now pins the patched phrases (`every decision-bearing or numeric sentence`, `A locked condition that has failed takes the recorded fallback`). Frozen copy: the frozen v1 baseline. MANIFEST.sha256 is regenerated for the baseline v1 changes only; nothing is pushed.
- **G4c: interval method match and printed decision inputs.** Two optional-field checks on the Stage 4 results against the Stage 3 design receipt (`gates/design_inputs.py`, documented in docs/gates.md); a field the design does not declare gives a WARN, not a FAIL. Gate code only; no role or stage wording changed. MANIFEST.sha256 is regenerated by the baseline v1 commit below.

## 0.9.1 — 2026-12-06

- **G5 rate label aligned with Stage 5 causal claims.** A claim typed `causal` that states a rate or difference passes the rate check only when its ground is a `locked-rule` citing a Stage 3 rule that declares `causal_design` (`randomized` or `intervention`, with a written basis), and `applies_when_checked` lists every `applies_when` output of that rule. Without that ground it still fails as before; descriptive and associational labeling is unchanged. The check is on shape only. G3 checks that a declared `causal_design` is well formed (the rule lists `causal` in `claim_types`, a valid kind and a written basis).

## 0.9.0 — 2026-12-06

- **Stage 2:** invented test records test where a definition's boundary falls; they never ground it. A term counts as grounded only when traced to real data fields (structured or unstructured), the ultimate ground.
- **Stage 3:** each judgment rule declares `applies_when` conditions tied to Stage 4 output records, checked before the rule is used; a failed or uncertain condition takes the recorded fallback. The Risk Reviewer writes one fixture where all else passes but `applies_when` fails. Every coverage, completeness or selection assumption the computation does not check is listed in `assumptions[]` with `if_wrong` (not only causal ones). G3 checks the shape only.
- **Stage 5:** every declarative sentence carries a typed ground (`record`, `derived`, `calc` or `locked-rule`) and ungrounded sentences are cut (G5 and G5P check the shape on the claims ledger). The sentence saying costs and uncertainty were weighed is removed; such a sentence must cite the lock or capture record. The review question is now whether the action is the one the locked rule selects, or the recorded fallback, and whether any causal claim is stated separately and grounded in the design. Causal sentences need a supporting design (the claim is made when the locked design warrants it, for example randomized assignment with passed balance checks; otherwise it is reworded as associational; exploratory subgroups never become gates the owner did not set). Finding (warrant) and action (locked rule, branch, owner lock record) are stated separately, with no fresh argument for the action. Each `applies_when` is checked against the sealed records before the rule is applied; failed or uncertain takes the fallback.
- **Optional tools (rule 45):** any role may run Codex CLI or Claude Code on the computer for speed; Grok alone stays fully valid. The role stays accountable; the tool gets only that role's own packet; the run record logs tool, model, effort and prompt hash; the Database Connector remains the sole database access. README framing updated.

## 0.8.3 — 2026-12-06

- Final review pass: a judgment-rule term must be a locked Stage 2 term; each causal rule has its own weaker-claim fallback; a share branch’s action must match the Stage 1 result it binds; leftover Stage 5 wording no longer invites a review on the merits of the action.

## 0.8.2 — 2026-12-06

- Stage 5 applies the Stage 3 `decision_rule` to the warranted finding. The recommendation trace names `decision_rule_ref` and `applied_branch`. A recommendation that contradicts the locked mapping fails, unless a recorded gap takes the fallback. Governing questions for Stages 2, 3 and 5 sit near the top of the stage instructions and in the README.

## 0.8.1 — 2026-12-06

- Stage 3 is headed “One rule per kind of judgment.” Each rule grounds its inputs, including completeness and coverage, and maps verified inputs to the strongest supported answer, including what to report when inputs are incomplete. Kind labels are open; extra checks follow the claims a rule promises, not a closed list. A merge keeps every inherited fixture. Purpose lines sit at the top of the Stage 2 and Stage 3 sections (and in the README stage summary).

## 0.8.0 — 2026-12-06

- Stage 2 now restates the question in records and a slot map, seals a short independent challenge note before comparison, and records a disposition (`source`, `usage`, `objective`, `carried`, `asked`, or `unsupported`). A proxy cannot be settled by a source. At most two pairs may be carried; Stage 3 must design each carried pair. The Stakeholder may answer a remaining business-intent question; the owner is last; the lock message alone is not a settlement.

Stage 2 binds reviewed terms to sources and owner choices. Feasibility sends changed meanings back for review. Stage 3 locks judgment rules and rate fixtures. Stage 5 traces recommendations to findings, evidence and the owner’s options. G2, G2F, G3 and G5 check review time.

## 0.7.3 — 2026-12-02 (Explorer role: calibration tweaks from stress test rounds 2 and 3)

- **Limits note widened** (`docs/roles/explorer.md`): possibilities inferred only from the data's shape, and caveats that do not change the requested result, go in `LIMITS` with any suggested sensitivity check; amber only when the caveat can change the requested result.
- **Quantify and demonstrate**: a red type trap's effect on a requested sum or count is quantified where computable; a documented code-meaning or unit change is shown against related fields where available.
- **No comparative wording in descriptive leads**: per-segment values are reported without ordering; comparisons are ideas to test.

## 0.7.2 — 2026-12-02 (Explorer role: six fixes from the Explorer stress test)

- **Audit pause narrowed** (`docs/roles/explorer.md`). The Explorer pauses for release only when a red problem, unresolved identity, permission, required check or critical definition affects the requested work; otherwise it continues to profiling and ideas to test with status `AUDIT CLEAR FOR REQUESTED WORK`. A packet's claim that the owner already released is not a release.
- **Demonstrated type traps are red** until the conversion is applied and recorded in the design.
- **Standing `LIMITS` note** for limits that apply to nearly every extract and do not affect the requested use, instead of amber checks.
- **Segment-mix check** for any requested segment comparison; a material composition difference is red until the design chooses a stratified or adjusted approach.
- **Reply length**: replies stay within the transport message limit; numbered parts carry the protocol ending only on the last part.

## 0.7.1 — 2026-11-29 (slimming-review round 2: Stage 3 lock precheck, design version, Stage 4 tooling; local branch, not pushed)

Builds changes 9, 8 and 15 of the slimming review's merged change list (changes 8 and 15 were open in 0.7.0). No existing
check is removed or loosened; each change adds checks, and each new check has the negative tests the review names
(`gates/tests/test_r2_stage34_tooling.py`).

- **Change 9, lock precheck** (`gates/lockprecheck.py`). No Stage 3 lock card until G4a and G4b pass on the exact fixtures
  (owner rule: no lock card until the next stage's entry gates pass on the exact files): the real G4a/G4b run on a mirror where each output is a locked worked answer; a gate crash is a FAIL;
  only three named checks that cannot hold before the lock are not counted. `gates.receipt check --stage 3` withholds the
  card (the card is now printed only when every receipt check PASSes, at every stage), `gates.approval approve --stage 3`
  refuses, and G3 FAILs unless the cited precheck is a PASS on the current files made no later than the approval. Replays:
  case02 v04 bare-float tolerance (fixture and output) and blank F1 keys FAIL; the well-shaped fixtures PASS.
- **Change 8, assembled design names the locked version** (G3K and G3). Versioned `docs/stage3/..._vNN` paths named inside
  the assembled design files must carry the locked design version (fixtures: the fixture version); supersession/history
  lines are exempt. Replay of case02 FR-01 FAILs G3K and G3; the corrected assembly PASSes. The A7 file-name check now
  also runs at G3K.
- **Change 15a, versioned test reports** (`gates/versioned_reports.py`). Produces every report m_validation requires (20
  with eight metamorphic relations) from recorded evidence, bound to the locked validation components; failing evidence is
  written as FAIL; write-once reports and a new methodology receipt.
- **Change 15b, packet-kind completeness** (`gates/packet_kind.py`, inside G0). Stage 4 build packets carry the locked
  contract sections (equal to the locked design) and accepted code, and no peer or comparison output; review packets ask
  for must fix / advisory. An ACC002-style incomplete packet FAILs before send and `packet promote` refuses it.
- **Change 15c, stale FAIL receipts** (`gates/stage4_receipts.py`, inside G4d). A FAIL receipt left beside the cited PASS
  receipt FAILs G4d until it is superseded in `artifacts/stage4/receipt_supersessions.json`.
- **Docs.** gates.md records the Lead ruling on the "strictly later than the previous stage" order (Stage 3: later of R
  framing completion and the Stage 2 owner lock, else the Stage 2 lock; Stage 5: R execution completion, else the Stage 3
  approval) and that a Stage 5 approval may equal the R finish time; README, gate-runner role updated.

Known limits (not built; recorded so no one assumes they are covered):
- Change 5: nonce-bound review replies and operations ledgers written at dispatch/intake are not built; replies are still
  matched by `ANSWERED <id>` and the ledgers are written by the operations role.
- Change 6: templates' exact required lines and one parser shared by Parent preflight and G0 are not built.
- Change 12: soft size budget and findings-only reviews are procedure text only; nothing measures or enforces them.
- Change 13: the docs and schema alignments (capacity_stance, who supplies review_subjects, owner_holds example,
  decision_thresholds number/value, Stage 1-2 role mapping, Sunday questions in packets) are not all done; only the items
  documented in gates.md are.
- Change 14: the R framing review-subject pattern is not added; R `complete framing` PASS is not framing closure, and G2
  stays mandatory.
- Change 17: the Sunday accuracy rows are not all enforced by gates (decision-flip fixtures and rounding tolerances are;
  Stage 1 status-quo/defer rows, Stage 2 alternative explanation, Stage 5 best-justified action and separate causal claim
  are not).
- Change 19: companion and status-word checks exist from case03, but the number-word replay (case02 C74-C79) and the full
  G5P/G5 cross-check row were not built or re-verified here.
- Change 20: Stage 4 gate records are not sealed, the harness result is not a G4c input, and G4d does not bind G4a/G4b by
  hash beyond "PASS and current".
- The design-lock placeholder guard still false-alarms on a real sentence such as "Replace every NNN suffix..." (it is a
  port of the R check; fixing it needs an R change for parity).
- The G2F owner decision is still a bare `approval_ok` (non-placeholder text and a timestamp), not the captured-words
  approval used for Stages 3 and 5.

## 0.7.0 — 2026-11-29 (slimming-review fixes, local branch, not pushed)

Fixes called for by the accuracy-first slimming review of Stages 2-5 (2026-11-23) and the lock-receipt step draft. No
check that caught a real defect is removed; every change below adds or narrows a check, and every new check has a planted
failure in the tests.

- **Number trace (G1 and G2).** Clock times (9:41, 09:41:05 am) are not read as numbers; the brief and owner-authorised
  quotes are read with spelled numbers ("twelve" traces 12, "ten" traces 10). Invented numbers are still untraced, and the
  wait-trigger-in-threshold defect still FAILs G2. Ends the v03 ST1-20/ST1-23 false alarms and probe P5.
- **Structured receipt step** (`gates/receipt.py`). The owning role writes the receipt JSON; the view is rendered from it;
  `gates.receipt check` prints the owner card from the files. Lock and approval tools refuse unless the check PASSes;
  G1, G2, G3, G5 and G6 verify the stored precheck still matches the current receipt and view.
- **Stage 1-2 lock** (`gates.stakeholder lock`). `--expect-sha256` (required on the CLI) binds the owner-approved digest;
  the lock must be strictly later than every capture it relies on (probe P6 tie now FAILs); captures need seconds; the
  tool refuses a non-plain lock quote and a lock that is not strictly later.
- **Stage 3 and 5 approvals** (`gates/approval.py`). Owner-captured words, plain approval words, seconds-precision time
  equal to the capture, strictly later than the previous stage and not in the future, receipt precheck stored. Probes
  P1-P4 (refusal text, 2020 timestamps) now FAIL G3/G5; G6 applies the same checks. The older exact-hash checks stay.
- **G2F term confirmations.** A question-level "yes" with a term confirmed partly/no FAILs unless an owner_decision exists
  (case01 RR-2F-01).
- **Tests.** `gates/tests/test_slim_review_fixes.py` (regressions), `gates/tests/test_planted_defects_v01.py` (5 planted
  defects), `gates/tests/slim_bases.py`; the synthetic fixture now renders receipt views and writes approvals in the
  hardened form.

Cuts (procedure only; no gate check is removed, no code needed):
- Extra post-capture G0 and any G0 between G5 and G6: re-checks unchanged files; `packet promote` runs G0 itself and one
  fresh G0 before every close stays (review 1A row 9, 4A row 5).
- Second G0 around each Database Connector exchange: the exchange is outside the packet index (review 1A row 12).
- Per-intermediate-gate Coordinator go (G3K, G3S, G4a-c) and separate activation rounds: no recorded catch; decided once at
  the stage-closing gate (review 1A row 1, 2A row 4).
- Full re-review of wording-only revisions becomes confirm-only; the whole current file is still sent because review
  coverage binds the current hash (review 1A row 6).

Not in this change (open): nonce/ledger-writing intake tooling (change 5), template/derivability parser unification
(change 6), G3K locked-version naming (change 8), Stage 4 versioned-report tool and packet-kind completeness (change 15),
G4c sealed records (change 20), the R framing review-subject pattern (change 14; G2 stays mandatory), the methodology
"Replace..." placeholder false alarm (R-ported check; needs an R change for parity).

## 0.6.4 — 2026-11-22 (repair round 4)

Fixes for false passes the third independent review reproduced on 0.6.3 (e1f257a). Lessons L47–L50.

- **One read per judgement:** G0 (current G5P record), G6 (every earlier gate record) and G5P (the ledger) judge and record the hash of the same bytes (`read_json_strict`, `gate_record_read`; `Gate.load` records the parsed bytes' hash).
- **Docs:** explainer gives G1 and G3S to the Gate Runner and the SQL execution to the Database Connector.
- Tests: `gates/tests/test_sunday_fixes_r4.py`.
- **Known limits (accepted limits of the frozen version, not open redesign):**
  1. **Stage 4 execution records do not bind outputs to the snapshot actually used.** G3S checks the snapshot the connector actually opened, but an R or SQL output could be computed from another snapshot while `outputs.json` names the checked one. Closing this would need an execution record that links each output to the snapshot it was computed from.
  2. **Gate records are not signed or writer-restricted.** Records are plain files under `artifacts/gates/`. Anyone who can write both a current record and its matching history copy can make a PASS that the gates accept. The design relies on only the Gate Runner writing there. Closing this would need signed records or storage that only the Gate Runner can write.
  3. **The R final certificate omits companion files.** The R procedure gate is in the separate R repo, and its certificate lists only the finish deliverables. The Python G6 checks and records the companions' hashes.
  Also noted, same class as limit 2 (no gate can see a file that is swapped and restored while it reads it): a report or companion swapped only while G5P reads it for the content checks, then restored, is not detected. The gates assume nothing but the Gate Runner writes the project while a gate runs.

## 0.6.3 — 2026-11-22 (repair round 3)

Fixes for results an independent review reproduced on 0.6.2 (584ad98). Lessons L43–L46.

- **G5P** hashes the ledger before parsing it.
- **G0** records the current G5P record as an input (a later G5P run makes G0, and so G6, stale) and accepts an attached precheck when the current G5P record is a PASS for the same ledger and reports.
- **G5** refuses an R finish completion recorded later than G5.
- **Docs:** remaining G1, capture and sealing instructions assigned to the Gate Runner.
- Tests: `gates/tests/test_sunday_fixes_r3.py`.

## 0.6.2 — 2026-11-22 (repair round 2)

Fixes for false passes an independent review reproduced on 0.6.1 (9035ebd). Lessons L37–L42.

- **G3S / sqlite connector:** queries a private copy whose hash it reports; the URI path is fully percent-encoded.
- **G0:** a Stage 5 review packet must carry the current G5P record and exactly the prechecked package (no unchecked ledger or report; no prechecked report omitted).
- **G5P:** fails when a reviewed file changes while it runs.
- **G6:** records the inputs of every chain gate and the companions, so an old G6 attempt goes stale when any of them changes.
- **Attempt check:** one read of the current record.
- **Finish order enforced** in G5 and G6 from the recorded times; test fixtures approve before G5 and rerun R `finalize` after G5.
- **Docs:** the G1 check, SQL execution and sealing of first answers are assigned to the Gate Runner and Database Connector everywhere.
- Positive Stage 5 review-packet tests now attach every prechecked report (the reviewer covers the whole package).
- Known limits (accepted for the frozen version, not open redesign; listed in full under 0.6.4): records an actor with write access to `artifacts/gates/` could fabricate (needs signed or out-of-band records); Stage 4 outputs computed from another snapshot but declared as the checked one (needs execution records binding outputs to the snapshot used); companions in the R final certificate (R repo).
- Tests: `gates/tests/test_sunday_fixes_r2.py`.

## 0.6.1 — 2026-11-22 (repair round 1)

Fixes for the false passes an outside review reproduced on 0.6.0 (3faeb07). Lessons L33–L36.

- **G3S verifies the snapshot the connector actually opened** (id and sha256 returned with every result); a clean result on another snapshot FAILs.
- **G5P records every deliverable and companion it reviewed**, as `deliverables` and as inputs; G0 rejects a Stage 5 review packet whose reports changed after G5P.
- **Exact-threshold fixture:** customer c3 totals exactly 10 and the summary carries the decision; a >= 10 implementation fails G4a and G4b.
- **Operational roles** (docs/roles/coordinator.md, gate-runner.md, database-connector.md): gate runs, captures, seals and closes belong to the Gate Runner, read-only SQL execution to the Database Connector, stage advancement on a PASS for the requested attempt to the Coordinator. The README role table no longer names a bot.
- Tests: `gates/tests/test_sunday_fixes_r1.py`; base fixture data and the tests that quote it updated.

## 0.6.0 — 2026-11-22

Owner-approved workflow changes: the four known fixes and the stage refinements, inside the existing roles and gates (lessons L29–L32; standing rules 37–44). Not adopted: feasibility before the Stage 2 lock, a model-family switch, the 750-run benchmark.

- **Attempt ids (new `gates/attempt.py`; `gates/run.py`).** Every gate run has an attempt id; every recorded outcome, TOOL_ERROR included, is written once to `artifacts/gates/attempts/<id>.json`, and a TOOL_ERROR becomes the current record. `python3 -m gates.attempt <GATE> <root> <id>` exits 0 only for a PASS of that attempt that is still current. A reused id is refused.
- **Snapshot binding (G3S, G4a, G4b).** The G3S manifest names the snapshot by `id` and `sha256`, recorded in the G3S result; `artifacts/stage4/outputs.json` names the snapshot Stage 4 ran on, and G4a/G4b fail unless it is the one the current G3S PASS checked.
- **Precheck by record (G0, G5P).** G5P records the exact `ledger`; a Stage 5 review packet must carry a runner-written G5P PASS for the ledger in the same packet, with unchanged inputs. A file named "precheck" no longer passes.
- **Finish order** aligned in docs/stages.md (summary table), gates/README.md, docs/gates.md and the parent role: owner approves the exact finish package -> R `complete finish` -> G5 -> R `finalize` -> G6.
- **G3:** `decision_flip_fixtures` for the exact threshold, pooling, missing values and duplicate joins; a non-zero tolerance needs `rounding_reason`.
- **Process (role text and docs/judgment_checks.md v03):** Stage 1 keep-current and wait/defer options and no presupposed conclusion; the two Stage 2 review questions; Stage 4 known answers even when the implementations agree; Stage 5 best justified action with no change as an option and causal claims stated separately; checkable reviewer tasks; first independent answers kept; three separate claims; light review-cost log.
- Tests: `gates/tests/test_sunday_changes.py` (35 tests); `test_case02_changes.py` precheck test updated (a file name alone now fails). Base fixtures carry the snapshot id, the Stage 4 snapshot and decision-flip declarations.

## 0.5.0 — 2026-11-16 (draft, not merged)

Owner-approved process change: a live Stakeholder for Stages 1 and 2 (lesson L28). Stages 3, 4 and 5 are unchanged.

- **Stakeholder role (new, docs/roles/stakeholder.md).** Plays the business person in a group chat with the owner and the parent, in Stages 1 and 2 only. Reads only the public brief and a persona the parent writes from it. Never approves a lock, never changes a rule, never does the analysis. Standing rule 32.
- **Stage 1 and Stage 2 run as a conversation.** The Stakeholder opens, the parent asks clarifying questions, the owner weighs in or adds twists; the Lead Designer writes the decision document (`agreed_question`) and the framing from the brief and the captures; the owner locks each in his own words (docs/stages.md).
- **Exact captures (new tool `python3 -m gates.stakeholder`).** init, capture, statement, lock. One write-once, read-only file per message under `captures/stage<N>_chat/`, sha256 from the file, `SHA256SUMS` regenerated from the files, conversation record `artifacts/stage<N>/conversation.json`, owner locks `artifacts/stage<N>_owner_lock.json` bound to the exact decision-document or framing hash. Standing rule 31.
- **G1 and G2 check the conversation.** Capture integrity, Stakeholder isolation, Stakeholder opening/participation, statements in captures, preference never a brief fact, rule/threshold/definition changes only with an owner capture, Stakeholder numbers traced to the brief, `sources` citing the brief and the captures, framing threshold traced, owner-only locks (Stakeholder approval never counts). Standing rules 33–35.
- **Freeze counts restart at zero** with the first case run this way (standing rule 36).
- Tests: `gates/tests/test_live_stakeholder.py`. The base fixtures now carry a synthetic captured conversation, so every existing good path still passes.

## 0.4.0 — 2026-11-16

Process changes from the fourth head-to-head case (no case content or answers). Lessons L21–L27 in docs/lessons.md.

- **Stage close check (new, `gates/close.py`).** `python3 -m gates.close <closing gate> <root>` exits 0 only if the closing gate, every gate it depends on and G0 are PASS with current inputs, and no packet is sent but unanswered or captured but not promoted. A FAIL can no longer be sealed as closed. Standing rule 25.
- **Captured replies (G0).** New packet status `captured`: every reply and derivability check runs, but the packet stays unanswered (and is listed in `captured`) until `python3 -m gates.packet promote <root> <id>` moves it to `answered` on a G0 PASS. Standing rule 26.
- **Next stage's entry check at lock (G3).** Each fixture's worked answer is compared with itself by the G4a compare, every tolerance must have the G4a/G4b shape (no bare number), and output keys must be non-blank. Standing rule 27.
- **Design version check (G3).** Versioned docs/stage3 files named by the locked design (deliverables, stage_records) must carry the design version (fixtures: the fixture version).
- **Derivability.** `MISSING INPUT: none.` (any case, with or without a full stop) is not a missing input.
- **Stage 5 companions and status words (G5P, G5).** Companion files (declared in the ledger or approval `companions`, or `companion <path> sha256 <hash>` in the approval text) must be current and are review subjects of both Stage 5 reviews. A report or companion that calls an open G4c finding resolved/closed/fixed fails, and every finding the Stage 4 triage disposes of as carried must be carried. Standing rule 28.
- **Stage 5 review records (G5).** `uncovered_claims` is `[]` or claim ids; the two reviews may not share a finding id (role prefixes SD5-, RR5-, X5-). Standing rule 29.
- **Stale nested references (G3, G5P, G5).** A `{path, sha256}` inside a sent JSON attachment that no longer matches must be resolved by an H1 historical-send record with an archived copy. Standing rule 30.
- **Docs and code agree.** Thresholds accept `number` or `value` (both must agree when given); exposure sentences ("has been computed or seen") and `methodology.exposure` / `results_seen` are not read as rate bans; the owner_holds shape is in the Lead Designer role; the Stage 1 review mapping and the real Stage 5 order are in docs/stages.md, docs/gates.md and the reviewer roles.
- Tests: `gates/tests/test_case03_changes.py` (47 tests). The base fixture's Stage 5 reviews now use role-prefixed ids.

## 0.3.0 — 2026-11-15

Process changes from the third head-to-head case (no case content or answers). Lessons L14–L20 in docs/lessons.md.

- **G3 lock completeness.** G3 fails a locked design missing any Stage 3 field the R Workflow Gate reads at G4d (`ml_mode`, `fixture_version`, `fixture_ids`, `reconciliation_critical_fields`, `ranking_contract` under a hard attention budget, and the required core fields). G3 also requires `decision_thresholds` [{id, value, statement}] in the Grok design, and checks any `owner_holds` for an owner source and a decision output that keeps the rule's action beside the hold.
- **G5 evidence numbers.** CSV/TSV evidence is read cell by cell; a row such as `x,6,3,0.5` no longer reads as one number.
- **G5P precheck (new).** Runs exactly the G5 claim and content checks on any ledger (`ledger=`), before review and placement. G0 fails a Stage 5 Second Designer or Risk Reviewer packet that does not carry a precheck log.
- **Per-claim deliverable check.** G5/G5P fail a claim whose `deliverable` is not one of the ledger's deliverables.
- **Builder corrections log.** G4c checks `artifacts/stage4/corrections.json` (when present): each entry has old/new hash (new = current file), role, reason and time, and the log is a subject of the G4c review. Replaces unlock/re-freeze.
- **Report content.** G5/G5P require each decision threshold as a number with its id on one deliverable line, and a triggered owner hold reported on the same line as the rule's action values and the hold id. The owner's stop test is unchanged; only its reporting is checked.
- Docs: standing rules 18–24, stage notes, handoff additions, role text for all child roles and the parent. Fixture design declares `TH1`; the fixture decision deliverable states it.

## 0.2.1 — 2026-11-10

Process fixes from the second head-to-head case (no case content or answers). Lessons in docs/lessons.md.

- **Public-file derivability check (new GD, also inside G0).** A role may stop on a missing input or mapping only after the public schema, brief and bundle files were checked. A reply that stops writes `MISSING INPUT: <item>`; a reply that settled it writes `DERIVED: <item> from <path>: <how>` and continues. The parent records each check in `artifacts/derivability.json`. GD/G0 fail an unchecked stop, a derivable item that did not continue, and a "not derivable" item when a public file mentions its search terms and the record does not explain why that file does not settle it. Only non-derivable items are escalated to the owner.
- **Labeled descriptive rates allowed and expected.** New standing rule. G3 fails a design that bans rates or differences outright (a sentence that only restricts causal wording is fine). G5 fails a claim that states a rate or difference without a descriptive/associational label.
- **Template placeholder references rejected early.** G0 rejects a packet input that is a template `*.example.json` or a JSON file holding placeholder references (all-zero or `NOT_SET` hashes), and G3 rejects them anywhere in the design files and the JSON files they reference, with a message naming the fix. Before this, only R `finalize` (evidence dependency closure) caught them, at the end of the run.
- **Supersession in G0.** A packet row may be marked `superseded_by` (a packet in the index, no cycle), `superseded_reason` and `superseded_at`. It keeps its sealed hash but is no longer content-checked or counted as unanswered, so a replaced packet no longer blocks G6.
- New module `gates/guards.py` (shared checks) and `gates/derivability.py`; regression tests in `gates/tests/test_finish_gates.py` and `gates/tests/test_stage_gates.py`. No R gate logic changed, so R-vs-Python parity is unaffected.

## 0.2.0 — 2026-11-10

- Implemented and tested **G0 packet integrity** (`gates/packet.py`): every packet in `artifacts/packets/index.json` must keep its sealed hash once sent, carry every handoff field, list whole current inputs (hash and byte count, every part of a split input), take nothing from a forbidden or answer-key path, name the answer key under NOT ALLOWED TO SEE, contain no `TEMPLATE` text or unfilled placeholders, and require `ANSWERED <PACKET_ID>`. An answered packet needs a sealed reply whose last line is `ANSWERED <PACKET_ID>` and whose produced-files list is not blank and covers every expected output. A file on disk is not a completed send.
- Implemented and tested **G5 claims**: the R `complete finish` checks (including the R claim ledger), plus a claims ledger in which every claim is quoted verbatim from a deliverable, sits within the locked claim ceiling, is tied to evidence sealed by a current PASS gate, and has every number traced to that evidence or a declared derivation; Second Designer and Risk Reviewer reviews must cover the current ledger and deliverables.
- Implemented and tested **G6 certificate**: G0–G5 all PASS and current, in dependency order; every packet answered; owner approval of the exact finish package; and the R Procedure Gate `finalize` certificate, with every hash it recorded still current. The G6 record is the Grok certificate.
- G4d no longer overwrites a Workflow Gate report that the R Procedure Gate already recorded. It recomputes every check and requires that report unchanged.
- New R-certified test fixture built with the R Procedure Gate CLI; R parity of the stage checks inside G1/G2/G3/G4d/G5 and of the `finalize` verdict.
- Process corrections from the Case B head-to-head run: re-review the current file after a repair before its gate; children must reply to the parent and end with a produced-files list and `ANSWERED <PACKET_ID>`; never send a template; Stage 5 order G5 → owner finish approval → R `finalize` → G6; the first framing states the capacity/loss rule and the decision unit. New lessons L5–L9.

## 0.1.4 — 2026-11-10

- Added the Python gates and R-vs-Python parity tests. Implemented and tested: G1, G2, G2F, G3S (SQLite engine only), G3K, G3, G4a, G4b, G4c, G4d and GP (assembly regression), plus the repair cap (3, then escalate). G1, G2, G3 and G4d include ported R stage checks, and G4d includes the whole ported R Workflow Gate; those ports pass parity on the R repo's own test suites.
- G0 (packet integrity), G5 (claims) and G6 (certificate) were not yet implemented at 0.1.4; they were added in 0.2.0.
- Removed the gate skeleton stub (`gates/gate_stub.py`). The test suite now requires `GATES_R_REPO` and an `Rscript` on `PATH`, and fails clearly if either is missing. Added a `.gitignore` for Python cache files.

## 0.1.3 — 2026-11-09

- Expanded the Risk Reviewer to Stages 2, 3, 4, and 5: Stage 2 framing check (alongside the Second Designer) and G2F review; Stage 3 design red-team and SQL source-gate review; Stage 4 post-reconciliation evidence review (new G4c); Stage 5 audit of every number, with arithmetic recomputation from sealed results allowed and no access to the answer key. Findings are classed must fix (required revision) or advisory. Output paths are named in each packet.
- Clarified Stage 1: the Lead Designer writes the Stage 1 decision document; the parent pins the workflow and checks it at G1. The Second Designer still has no Stage 1 role.
- Moved SQL source gates to Stage 3 as G3S (extraction completeness, keys, joins, counts). The SQL Analyst writes them against the design; the parent runs them. G3K remains the parent-owned Python early key/count checks. In Stage 4 the SQL Analyst runs independent SELECT-only queries on the frozen hashed snapshot (not live systems); the parent reconciles SQL against R.
- Relabeled Stage 4 gates: former G4a (source gates) is now G3S; former G4b (fixtures) is now G4a; former G4c (reconciliation) is now G4b; new G4c is the post-reconciliation review; G4d remains the release gate.

## 0.1.2 — 2026-11-09

- Clarified the Second Designer's Stage 3 job: it first writes its own independent design from the Stage 3 inputs, without seeing the Lead Designer's draft or reasoning, then compares against the lead's design and reports differences.
- Removed the Second Designer from Stage 1. Stage 1 has no Second Designer role; the parent runs G1. The Second Designer is active in Stages 2, 3, and 5 only.

## 0.1.1 — 2026-11-09

- Corrected the approved post-benchmark change list to all ten items. Item 7 (feasibility gate sees structure and quality only, not values or the answer key) is now listed separately from item 3 (the data-feasibility gate itself).
- Locked Stage 5 to reuse the existing bots: the Lead Designer writes the interpretation, the Second Designer checks the inference, and the Risk Reviewer audits the numbers. No dedicated finish bots.
- Recorded copyright: the owner holds copyright; no LICENSE file; no license is granted.
- Recorded scoring and lock rules: the earlier key preparer from the ChatGPT (Version 1) side holds the private key and scores blind; Version 2 seeks an official lock; Version 1 is scored on accuracy only.
- Recorded the run cap: one attempt per version on Case B, a maximum of 3 repair rounds, stop and report after about a day of work per side, and retry up to 3 times if blocked.

## 0.1.0 — 2026-11-09

- Initial local design of the multi-agent team workflow: parent plus six child roles, five stages, gate list, handoff format, and comparison protocol.
- Incorporates the approved post-benchmark changes as design requirements (Python gates with parity tests, analysis in R, data-feasibility gate, fewer clearer rules, greater autonomy, persistent lessons, large outputs in parts, early key/counting checks with a 3-round repair cap, and the explainer).
- Gate code and parity tests are specified only and marked **NOT IMPLEMENTED**. No tests were run.
- Public-scope rule added: method only; no keys, case data, evidence packets, account identifiers, or private paths.
