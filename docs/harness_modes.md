# Optional modes in the slim harness

## v3.1 framing

Stage 1 states the business rule only. Keep model labels and internal settings out of that decision. Use `python3 -m gates.harness mode-check "$run"` on the Stage 1 draft before lock. It checks business language without needing a log. Add `--spec draft.json` with the proposed `stage3/modes.json` fields before the Stage 1 lock. Model settings need a stakeholder citation on file. For an experiment, valuation or decomposition the draft lists every action in `decision_rule.branches`, and the check refuses it unless the decision has the matching line, such as `Win: expand`, `Fallback: hold` or `Root cause mobile: repair`. A missing line cannot be added after the lock without relocking Stage 1. After Stage 2 lock run the command without `--spec` to check the complete mode design.

For A or B, put `model_decision` directly in `stage3/modes.json` when neither earlier stage has a mode record. Cite an exact stakeholder or choice line. Match `minimum_kind` in the decision and `ml_design.metrics`. The default is `absolute`. With `relative`, multiply the minimum by the absolute baseline score. A zero baseline cannot qualify. Meeting the minimum is enough only with positive improvement beyond tolerance. Exact ties fail. Set `metrics.require_every_group_improvement` to true to require positive gains in each test group. Missing group readings or undefined scores fail that condition. Set `uncertainty.require_lower_bound_gt_zero` to true for a strictly positive interval lower bound. The existing `required_for_lift` setting also requires that bound to meet the minimum. In A, `score_comparison` defaults to `ge` (>=). Use `gt` (>) to send a tied unit to the below action. Use the agreed fallback if evidence cannot establish lift.

Put `require_every_group_improvement` or `require_lower_bound_gt_zero` in `model_decision` too when the Stakeholder agreed to it. `mode-check` and Gate 3 then refuse an `ml_design` that drops or changes the condition.

For root-cause analysis or decomposition, agree on a positive minimum meaningful change and a chance test before recommending action. If the measured change is below the minimum, within chance or cannot be assessed, **keep current policy and watch**. Call this the no meaningful change outcome. At Stage 3 lock the test and fallback before seeing results. The supported test uses a two-sided 95% normal interval with independent open buckets. Estimate each period's variance by deleting one bucket at a time and sum the two variances. Fewer than two usable buckets or an undefined leave-one-out rate forces fallback. Check the independence assumption before choosing this method. Both the total change and the leading contribution must reach the locked contribution threshold.

Ordinary runs omit mode files. Use this contract for model A or B, root cause, experiment, tradeoffs, or tradeoffs with one model or experiment. Decomposition runs alone. Never combine a model and experiment. The harness supports two builders. Its project counterparts have separate file layouts and additional implementations.

## Common procedure

Start with the [orchestration setup](orchestration_templates.md) and [ordinary locks](hardened_harness.md). Keep the workflow checkout, host, R and package versions fixed throughout collection and replay. For a larger fit use the complex budget from init.

```sh
harness init "$run" --brief "$prep/brief.md" --db "$prep/data.sqlite" --case-id "$case_id" --complexity-mode complex
harness stakeholder "$run" 1 --file "$prep/round.md"
# Complete the usual identity, gate and Stakeholder lock. Repeat for Stage 2.
harness feasibility "$run"
```

1. For an early agreement record, before the corresponding gate write `stage1/mode_records.json` or `stage2/mode_records.json`. Use an object containing any of `model_decision`, `tradeoff_figures` and `experiment_agreement` below. Stage 2 replaces a whole block of the same name and requires a Stakeholder round. Each `statement` is a complete, verbatim `[STAKEHOLDER] ...` or `Choice A: ...` line from that stage's latest round. Check that it affirms the actual terms. The harness checks the citation and numbers. The reviewer must check meaning, units and consent.
2. Source each threshold, model minimum, cutoff, figure and guardrail limit in the brief or on a whole `PARAM NAME value` line in the current Stage 1 decision or round. Use the threshold ID, figure ID or guardrail ID as NAME. Named values take precedence. Use ungrouped decimal numbers, with 0.05 for five percent. Keep design prose free of observed statistics. Before the first lock list each experiment or tradeoff branch on its own line in `stage1/stage1_decision.md`, for example `Win: expand`, `Loss: hold` and `Fallback: hold`. Omit loss for a standalone valuation. Run `harness mode-check "$run" --spec draft.json` to check these lines while they can still change.
3. Write `stage3/modes.json` and the named plans below. To decline a recorded experiment or valuation include `"experiment":{"mode":"none","reason":"Allocation refused"}` or the equivalent `tradeoffs` object and seek review with mode `none`. When declining all such modes use `{"active_modes":["normal"],"ml_mode":"None","status":"ready","why":"Measured decision","rejected":"Allocation refused","experiment":{"mode":"none","reason":"Allocation refused"}}`. Resolve a changed model commitment in framing. Omit unused blocks when there are no records.
4. Use the Stage 3–5 commands in the conversion example. Run `harness mode-check "$run"` before review. This checks the mode design, scans the early-stage catalog and prose for possible live statistics, and probes the specified sources. It does not replace Gate 3. Scan all plan text, including exclusion rules and notes. Use the same numeric tokens as the brief or parameters in prose, including units such as `12 months`. Put plan numbers in numeric fields. Use ISO dates and short identifiers. Keep the ordinary fixtures, adversarial declaration, design, identity, review and lock steps. All modes need declared movement ranges for every decision input. Encode the same action rule in the ranges file. Run sensitivity once the fixtures, adversarial declaration and ranges are saved, because it reads all three. Only work with fixtures until the design locks. The last lock before either live result or recorded execution must bind the current declaration, records and plans. Use numbered successors, re-review and relock. Changed plans force fallback for controlling modes. An unchanged relock preserves timing.
5. In `stage3/stage3_design.md` name every script, SQL file and helper by exact run-relative path. The Stage 3 review starts with `VERDICT: PASS`, lists each current subject hash and includes one single-line `MODE_REVIEW` JSON object. For a combination merge the review keys into that line. Include the mode records and earlier decision in the packet. The reviewer must accept each choice. Use prose without new numbers.
6. Use distinct entry scripts with different hashes. Track A must open reviewed SQL on both invocations for active modes. Save independent `stage4/track_a_result.json` and `stage4/track_b_result.json`. Keep the standard traced Track B capture. Both runners use the live and fixture environment variables shown below. The live object has `mode_outputs` mapping each declared output name to nonempty flat JSON rows sorted by all declared keys, with consistent columns and no duplicate key. Fixtures in `stage3/fixtures.json` are an array of `{"id":"...","inputs":[...],"expected":{"rows":[...]}}`. Each runner receives only the input packet and returns `{"fixture-id":{"rows":[...]}}` for these cases. Use absolute tolerances on named numeric fields only, with the continuous experiment exception below. Keys and descriptive tables compare exactly. Ordinary outputs outside the mode namespace keep ordinary harness rules.
7. For models, experiments and tradeoffs capture an additional blind execution review after both builds, before Stage 4 identity. Give the reviewer the locked plan, both source sets, metrics, checks and decisive rows. Require `VERDICT: PASS`, the SHA-256 of every current Stage 4 subject including `runners.json`, and a single `MODE_REVIEW` line as below. Use a separate session and model from the builder. Stage 4 identity names Track A as builder. The extra execution review supplements the required independent Track B capture. The capture stays under `logs/track_b_mode_review.*` and binds at Stage 4. Use template 1's restricted reviewer settings.

```sh
harness tool-run "$run" --name track_b_mode_review --tool claude --prompt "$prep/execution.md" \
  --model "$review_model" --effort high -- claude -p --model "$review_model" --effort high \
  --tools "" --restricted --strict-mcp-config --output-format text
```

8. Read the latest passing `gates/stage4_gate.json` (or numbered successor). Use `stage4.modes.action` for both `decision_action` in `stage5/stage5_submission.json` and the single `Operational Action: ...` line in `stage5/stage5_conclusion.md`. Quote that line as the sole recommendation and use `stage4.modes.state` as its applied branch. Cite findings by unique ID. Include all required disclosures, limitations and ordinary holds. Run the usual fragility, holds, critique, signoff and lock steps. When the mode falls back, the locked ranges describe the measured rule only and may select another action. Follow the mode. The SQL and R sweeps must still agree unless the fallback reason is `builds_straddle_bar` or root-cause `attribution_disagreement`. In either case, disclose `tracks_disagree` and what each track found. See the [replay contract](hardened_harness.md#independent-stage-5-replay). Check the brief against the verified state. Copy each line in `stage4.modes.prior_reviews` verbatim into the conclusion. This surfaces earlier unstable definitions and unsuccessful or qualified execution reviews even after a successful retry. Explain what changed. Include the earlier captures for critique. The critique must check all prose. Outside decomposition the harness warns on unlisted causal wording. Inside noncausal claim quotes it rejects terms such as “because”, “driver”, “due to” and “caused”. Keep the locked action line exact. Put required reviewer and engine disclosures on separate lines outside claims.

Keep all recorded plans. Before the first Stage 3 lock and before results, withdraw a mistaken draft with a numbered successor such as `stage3/root_cause_plan_v2.json` containing `{"retracted":true,"reason":"Insufficient coverage"}`. Update the selection, explain any unused commitments, and include the withdrawal in the independent review and first lock. This does not release a Stakeholder model commitment or permit dropping a locked plan. Reframe withdrawn commitments with the Stakeholder.

The [synthetic runs](../gates/tests/test_harness_optional.py) supply executable examples of the remaining modes. Run `python3 -B -m unittest gates.tests.test_harness_optional` with the harness test environment. The examples use local test doubles for captures. In a project use independent reviewers.

## Worked example — conversion after launch

Use the [ordinary run and lock procedure](hardened_harness.md) and [capture commands](orchestration_templates.md). The example is executable in `gates/tests/test_harness_modes.py` with synthetic sessions, SQL and R. Run it with `python3 -B -m unittest gates.tests.test_harness_modes`. The frozen SQLite table is `sessions(id INTEGER PRIMARY KEY, bucket TEXT, device TEXT, channel TEXT, converted INT)`. Each row is a session. Bucket is an ISO UTC day, and converted is zero, one or unknown. For expensive runs add `--complexity-mode complex` at init. Use fixed input order and the same runtime throughout replay.

### Before the locks

Ask which change matters, what explanations would change the response, what to do if none holds and the smallest contribution worth acting on. Record the metric, direction, periods and candidate actions in the Stakeholder round and decision. The example brief gives a minimum contribution of 0.02 in proportion units. Otherwise record a whole `PARAM BAR 0.02` line in the current Stage 1 round or decision and confirm it in the recap. Alternatively use `PARAM BAR 2%` with the same JSON value 0.02. Repeat the exact numeric token in the recap. Writing “2 percentage points” alongside only `PARAM BAR 0.02` may fail Gate 1. A named PARAM takes precedence over the brief. Write exactly one line per branch in `stage1/stage1_decision.md` before locking.

```text
Root cause mobile: repair
Root cause paid: hold
Chance test: interval excludes zero
Minimum meaningful change: contribution threshold
Root cause unexplained: keep current policy and watch
SIDE_METRIC none
```

The chance test and the minimum meaningful change must both pass before any branch other than `unexplained` can apply. Here the minimum is the 0.02 contribution threshold. Name each side metric on its own line in both framing files, or write `SIDE_METRIC none`.

Confirm the question in `stage2/stage2_question.md`. Here we ask which changes in device conversion or channel mix explain the decline. Run feasibility after the second lock. Stay blind to observed effects.

### Stage 3

The Designer writes the following two JSON files. The first binds the decision and reconciliation contract. The second uses the project plan schema. The fixed paths replace project file references. Use numbered successors such as `root_cause_plan_v2.json` for revisions.

**stage3/modes.json**

```json
{
  "active_modes": ["root_cause"],
  "ml_mode": "None",
  "status": "ready",
  "why": "Conversion fell after launch and the response depends on the explanation.",
  "rejected": "No randomized comparison.",
  "root_cause": {"mode": "decompose", "rule": "contribution"},
  "decision_thresholds": [{"id": "BAR", "value": 0.02}],
  "decision_rule": {"branches": {"mobile": "repair", "paid": "hold", "unexplained": "keep current policy and watch"}, "fallback": "keep current policy and watch"},
  "allowed_claim_types": ["finding", "recommendation"],
  "judgment_rules": [{"id": "contribution", "claim_types": ["finding"], "applies_when": [{"output": "root_cause_coverage"}, {"output": "root_cause_result"}]}],
  "fixtures": [{"id": "F-RC-D", "applies_when_fails": true, "keys": ["period", "bucket"], "tolerance": {"fields": [], "absolute_tolerance": 1e-09}}, {"id": "F-RC-R", "applies_when_fails": false, "keys": ["dimension", "value"], "tolerance": {"fields": ["mix_effect", "rate_effect", "contribution"], "absolute_tolerance": 1e-09}}],
  "reconciliation": {"outputs": [{"name": "root_cause_coverage", "keys": ["period", "bucket"], "tolerance": {"fields": [], "absolute_tolerance": 1e-09}}, {"name": "root_cause_result", "keys": ["dimension", "value"], "tolerance": {"fields": ["mix_effect", "rate_effect", "contribution"], "absolute_tolerance": 1e-09}}]}
}
```

**stage3/root_cause_plan.json**

```json
{
  "metric": {"id": "conversion", "definition": "Converted sessions over known sessions by UTC date", "kind": "ratio", "direction": "decrease"},
  "periods": {"grain": "day", "baseline": {"start": "2026-01-15", "end": "2026-01-28", "basis": "Prior fortnight"}, "comparison": {"start": "2026-01-29", "end": "2026-02-11", "basis": "Launch fortnight"}, "check": {"start": "2026-01-01", "end": "2026-01-14", "basis": "Earlier fortnight"}},
  "dimensions": [{"id": "device", "definition": "Recorded session device"}, {"id": "channel", "definition": "Recorded session channel"}],
  "explanations": [{"id": "E1", "statement": "Mobile checkout friction", "branch": "mobile", "predicts": [{"dimension": "device", "value": "mobile", "component": "rate"}]}, {"id": "E2", "statement": "Paid traffic mix", "branch": "paid", "predicts": [{"dimension": "channel", "value": "paid", "component": "mix"}]}, {"id": "E3", "statement": "Competitor promotion", "untestable_reason": "No market observations"}],
  "method": "midpoint_mix_rate",
  "chance_test": "bucket_jackknife_95",
  "minimum_meaningful_change": 0.02,
  "min_contribution": {"threshold": "BAR", "value": 0.02},
  "data_checks": {"min_records": 1, "max_unknown_share": 0.05, "max_volume_shift": 0.2, "on_volume_shift": "fallback"},
  "causal_claim": {"supported": false, "reason": "Observational sessions"}
}
```

For event-count totals lock `"on_volume_shift":"report"` before viewing results. A change in volume is the finding. Choosing `fallback` can veto that finding. See the [project root-cause contract](gates.md#project-root-cause-verification). Keep `causal_claim.supported` false and give a reason. The harness cannot check additional causal premises.

A total uses open buckets as denominators. A ratio uses known exposure. For monthly windows use first-of-month dates and `grain: "month"`. An unavailable check uses `{"not_available":"Explain why"}`. Optional `closed` holds `weekdays` (ISO integers for daily plans), `dates` and a written `reason`. Add `"source":"sessions.device"` to a dimension to check predicted labels before review. Only absent predictions are printed. The check never lists observed groups or counts. Labels such as `18-24` or `Zone 3` may look like live statistics. Define digit-safe labels such as `age_18_24` or `zone_3` in advance. Use identical recoding in both builds and fixtures. The source probe compares literal stored values, so omit an optional source for a derived label.

Mirror the decision in `stage3/plausible_ranges.json`, using normalized action identifiers such as `keep_current_policy_and_watch`. Every rule input needs a movement range. This rule reads the two predicted cells and gives the larger drop priority. Rows are sorted, so `device,mobile` is row 4 and `channel,paid` is row 2. Source the signed threshold too, for example with `-0.02` in the brief.

**stage3/plausible_ranges.json**

```json
{
  "schema_version": 1, "status": "declared", "rule_id": "largest_drop",
  "rule": {
    "inputs": {
      "mobile_rate": {"unit": "number", "pointer": "/mode_outputs/root_cause_result/4/rate_effect"},
      "paid_mix": {"unit": "number", "pointer": "/mode_outputs/root_cause_result/2/mix_effect"}
    },
    "branches": [
      {"action": "repair", "when": [{"input": "mobile_rate", "operator": "<=", "threshold": -0.02}, {"input": "mobile_rate", "operator": "<=", "compare_to": "paid_mix"}]},
      {"action": "hold", "when": [{"input": "paid_mix", "operator": "<=", "threshold": -0.02}]}
    ],
    "otherwise": "keep_current_policy_and_watch"
  },
  "ranges": [
    {"id": "mobile_rate", "kind": "input", "unit": "number", "lower_change": -0.01, "upper_change": 0.02, "step": 0.005, "constraints": [], "basis": "Late session corrections", "source_ref": "Session dictionary"},
    {"id": "paid_mix", "kind": "input", "unit": "number", "lower_change": -0.01, "upper_change": 0.02, "step": 0.005, "constraints": [], "basis": "Channel relabelling", "source_ref": "Session dictionary"}
  ],
  "combination_policy": "one_at_a_time"
}
```

Write `stage3/adversarial.json` as described in [adversarial coverage](hardened_harness.md#adversarial-coverage-and-synthetic-sensitivity), and keep ordinary adversarial fixtures and checks. Name all entry points and SQL in `stage3/stage3_design.md`. Include `stage3/stage3_fixtures.py` and these worked cases in `stage3/fixtures.json`. Record the following fixture scopes in `stage3/stage3_design.md` for both builders. The blind builder sees the inputs and design, never the expected rows.

* `F-RC-R` uses baseline and comparison with the supplied sessions only. Return the overall and device decomposition. Omit channel and coverage.
* `F-RC-D` covers only the first two days of the check window, including the empty second day. Return coverage only, with no dimensions.
* Live runs use every planned bucket and both locked dimensions. The shortened fixture scopes never apply to live data.

```json
[
  {"id": "F-RC-R", "inputs": [{"id": 0, "bucket": "2026-01-15", "device": "mobile", "channel": "paid", "converted": 1}, {"id": 1, "bucket": "2026-01-29", "device": "mobile", "channel": "paid", "converted": 0}], "expected": {"rows": [{"dimension": "all", "value": "all", "baseline_numerator": 1, "baseline_denominator": 1, "comparison_numerator": 0, "comparison_denominator": 1, "mix_effect": 0, "rate_effect": -1, "contribution": -1, "status": "locked"}, {"dimension": "device", "value": "mobile", "baseline_numerator": 1, "baseline_denominator": 1, "comparison_numerator": 0, "comparison_denominator": 1, "mix_effect": 0, "rate_effect": -1, "contribution": -1, "status": "locked"}]}},
  {"id": "F-RC-D", "inputs": [{"id": 0, "bucket": "2026-01-01", "device": "mobile", "channel": "paid", "converted": 1}], "expected": {"rows": [{"period": "check", "bucket": "2026-01-01", "records": 1, "unknown": 0, "numerator": 1, "denominator": 1}, {"period": "check", "bucket": "2026-01-02", "records": 0, "unknown": 0, "numerator": 0, "denominator": 0}]}}
]
```

Use the shell function from the orchestration templates.

```sh
harness mode-check "$run"
# Sensitivity reads the ranges, fixtures and adversarial declaration, so save all three first.
harness sensitivity "$run"
# Capture the Stage 3 review, including sensitivity.json, and copy stdout as in template 1.
harness identity "$run" --stage 3 --builder-tool "$tool" --builder-model "$model"
harness gate "$run" 3
harness lock "$run" 3 --by parent --approval Approved
```

The independent reviewer checks the action mapping, metric, bar, assumptions, fixtures and predicted cells against the locked question. Include both new files and hashes in the packet. In addition to the usual verdict and hashes, require exactly one line like this in the captured response. Use a digit-free reason.

```text
MODE_REVIEW {"root_cause_review":{"mode":"decompose","verdict":"accepted","reason":"Windows match launch"}}
```

Do not save live results until the plan locks. The latest Stage 3 lock before the earliest saved result or recorded execution must bind both current file digests. Identical relocks are safe. A changed declaration or plan requires fresh review and locks and forces `plan_locked_late` fallback. Never overwrite recorded files.

### Stage 4

Give each builder the reviewed plan and contracts independently. Stage 3 files are unavailable inside execution. Implement the parameters in each builder's own source. Track A runs `stage4/track_a.sql` from `stage4/run_track_a.py` against read-only SQLite. Track B reads the snapshot independently with DBI and RSQLite in `stage4/track_b.R` and groups in R. Use this `stage4/runners.json`.

```json
{"track_a":{"cmd":["python3","stage4/run_track_a.py"],"results":"a.json"},
 "track_b":{"cmd":["Rscript","stage4/track_b.R"],"results":"b.json"}}
```

Run both entries in their own disposable directories. Give each builder only the reviewed contract, the fixture input packet and its own source. Give the frozen snapshot only for live execution. Do not share the other builder's code or results. The exporter preserves each result after the blind build. Keep source and results under the reviewed paths. Both entry commands must tolerate appended `--fixtures ABS_JSON --fixture-out ABS_DIR` flags. Standard and complex budgets are 120 and 300 seconds per invocation respectively. Test fixture cost before running live.

In fixture mode use only the supplied `inputs` in `HARNESS_FIXTURES`. Write an object keyed by fixture ID with values `{"rows":[...]}` to the named JSON file in `HARNESS_FIXTURE_OUT`. For live runs write `{"mode_outputs":{"root_cause_coverage":[...],"root_cause_result":[...]}}` plus any ordinary top-level outputs to `HARNESS_LIVE_OUT`. Save each build as `stage4/track_a_result.json` or `stage4/track_b_result.json`. The gate re-executes both commands in isolation and requires exact replay of each saved result.

* Coverage uses the fixture fields in lexical `period,bucket` order. Include every calendar bucket, even closed or missing days. Count all records and unknown outcomes separately.
* Results use the fixture fields in lexical `dimension,value` order. Include `all,all` and each locked dimension, with missing labels named `(missing)`. Mark additional dimensions `exploratory`. For each period compute cell share of the overall denominator and cell rate. For an absent cell carry over the other period's rate. Mix equals the share change times the difference between midpoint cell and midpoint overall rates. Rate effect equals midpoint share times rate change. Contribution is their sum. Use zero effects if an overall denominator is zero.
* The gate recomputes both builds and compares decisions. Use JSON numbers, integer record counts and stable rounding. Absolute tolerances apply only to named fields in the corresponding table or fixture, capped at the smaller of 0.000001 and the bar divided by 1000. Use zero relative tolerance. Disagreement about attribution within tolerance gives `attribution_disagreement` and fallback. If the Stage 5 sweeps then differ, keep the fallback and disclose `tracks_disagree` with what each track found; do not claim the result is robust. That disagreement alone does not require repeating Stage 4.

The independent Track B capture (`harness tool-run`, name `track_b_codex`, with tracing as in the templates) must include its usual verdict and one line like this. Use false if definitions changed.

```text
MODE_REVIEW {"root_cause_review":{"definitions_stable":true,"verdict":"accepted","reason":"Same session definition"}}
```

```sh
harness identity "$run" --stage 4 --builder-tool "$tool" --builder-model "$model"
harness gate "$run" 4
harness lock "$run" 4 --by parent --approval Approved
harness fragility "$run"
harness holds "$run"
```

### Stage 5

Read `stage4.modes` in the latest `gates/stage4_gate.json`. In this example conversion falls from 0.10 to 0.07 on every open day, so the change clears both the chance test and the minimum meaningful change. Mobile rate contributes −0.03. Include that state, the relevant rows and any flags in the critique packet. Use this `stage5/stage5_submission.json` alongside the normal submission fields.

```json
{
  "decision_action": "repair",
  "no_holds_reason": "The repair ships once and needs no watch condition.",
  "mode_claims": [{"id": "rate", "type": "finding", "quote": "The mobile rate was a likely contributor.", "result_rows": [{"dimension": "device", "value": "mobile"}], "evidence": ["root_cause_result"]}, {"id": "action", "type": "recommendation", "quote": "Operational Action: repair", "trace": {"applied_branch": "mobile", "action": "repair", "findings": ["rate"]}}]
}
```

**stage5/stage5_conclusion.md**

```text
The mobile rate was a likely contributor.
Operational Action: repair
Explanation E1: supported
Explanation E2: weakened
Explanation E3: undetermined
These are not proven causes.
The repair ships once and needs no watch condition.
```

Give either an active hold in `stage5/holds.json` or a `no_holds_reason` that the conclusion repeats verbatim. Report each named side metric beside the result. Save both [independent sweeps](hardened_harness.md#independent-stage-5-replay) and list all Stage 5 subjects in the critique.

Every claim quote must occur verbatim. Cite result rows by key and evidence by output name. Report all verified contributors and label exploratory rows. Include exactly one operational action and each explanation verdict. A decomposition alone never proves cause. Causal support is refused here. Put every attribution inside a finding. The line-by-line check also scans headings and bullets outside quotes. “Likely contributors” as an unquoted heading and ordinary “due to” language can fail. The error identifies the match. Use neutral headings such as “Findings”. The critique must check wording, unlisted claims and whether the cited rows actually support each sentence.

With incomplete windows the result can instead be `unexplained`. Use `keep current policy and watch` in the action, trace and submission, trace the recommendation to a coverage finding citing **both** `root_cause_coverage` and `root_cause_result` with `"result_rows":[{"dimension":"all","value":"all"}]`, replace all three verdicts with `undetermined`, and include `Result: unexplained` on its own line. Explain every emitted reason and flag with its exact code, including `missing_data`. Do not recommend the rejected branch.

The same average drop with large day-to-day swings gives `within_chance`. The measured rule still selects `repair`, and `fragility.json` reports its nearest flips with `mode_fallback` beside them. The decision is `keep current policy and watch`. State `within_chance` and `Result: unexplained`, and keep a watch condition or explain why none is needed. `WithinChance` in the test file above runs this case through Gate 5.

```sh
harness exec-brief "$run" --stage 5
# Capture and copy the critique using template 2, then record identity.
harness identity "$run" --stage 5 --builder-tool "$tool" --builder-model "$model"
harness gate "$run" 5
harness signoff "$run" --file "$prep/reply"
harness lock "$run" 5 --by stakeholder --approval "$approval"
```

For a model or valuation, use the same Stage 3–5 sequence and add the execution review between both completed builds and Stage 4 identity. Use the actual Analyst reply and Stakeholder approval. In simulation use the normal simulated lock actor. The executive brief uses the verified action even while the submission is being drafted.

## Worked model A — prioritize customers

The snapshot has `units(row_id TEXT, time_value TEXT, group_id TEXT, x1 REAL, y REAL, gain INTEGER)`. Use unique, stable IDs, ISO dates and pre-outcome predictors. Predict response `y`. The brief permits 0 improvement as a minimum and a score cutoff of 5. Positive lift above recomputation tolerance is still required. Record the Stakeholder line in the latest round, then put this in `stage2/mode_records.json`.

```json
{
  "model_decision": {
    "mode": "A",
    "statement": "[STAKEHOLDER] Use triage if verified. At 5 or above expand, below hold. Otherwise hold.",
    "minimum": 0,
    "minimum_param": "MIN",
    "threshold": "CUT",
    "value": 5,
    "above": "expand",
    "below": "hold",
    "fallback": "hold",
    "action": "triage"
  }
}
```

### Designer files

Include the minimum and the ZERO threshold in the brief or bind both to zero with separate named parameters. Use this `stage3/modes.json`. The plan lives inside `ml_design`. Include a substantive comparison with the nonmodel alternative and name each solver. Declare `split.source_table` at the grain of the modeling frame, with every eligible row and no extra population. For temporal splits use a source `time_column` with ISO calendar dates and inclusive train and validation cutoffs. For grouped or random splits use a deterministic `assignment_rule` and a frozen `partition_column` containing train, validation or test. Prepare these columns before init. Check the rule against both builders. `mode-check` verifies source shares without revealing counts. It requires nonempty partitions and an absolute difference within `proportion_tolerance` (at most 0.10). Gate 4 checks the actual manifest, group separation and time order. Resolve blind split failures before saving either live output.

When repeated profiles are expected, for example with a few categorical predictors and a binary outcome, add `"duplicate_profiles":{"expected":true,"reason":"Finite category combinations repeat across independent customers"}` inside `ml_design` before locking. Otherwise identical feature and target tuples across partitions fail the leakage check. This exception never excuses repeated row IDs, shared groups or target leakage.

Lock `ml_design.rounding_digits` (integer from 0 to 14) for derived numeric features and measured rates. Both builders round once to that many decimal places, nearest with ties to even, before fitting or serializing. Agree on units, missing values, deterministic aggregation order and a tie fixture. For SQL aggregates return integer numerators and denominators and round in the entry when the SQL rounding rule differs. Shared inputs and measured outputs must match exactly. Check the rounding implementation in review. Score tolerance does not apply to these fields.

```json
{
  "active_modes": ["model"],
  "ml_mode": "A",
  "status": "ready",
  "why": "Customer prioritization depends on predicted response.",
  "rejected": "A uniform rule ignores variation in prior demand.",
  "decision_thresholds": [{"id": "ZERO", "value": 0}],
  "decision_rule": {"fallback": "hold"},
  "allowed_claim_types": ["finding", "recommendation", "predictive"],
  "judgment_rules": [],
  "reconciliation": {
    "outputs": [
      {"name": "gain", "keys": ["segment"]},
      {
        "name": "scores",
        "keys": ["row_id"],
        "tolerance": {"fields": [".pred"], "absolute_tolerance": 1e-08, "rounding_reason": "Independent solvers"}
      }
    ]
  },
  "fixtures": [
    {"id": "gain", "keys": ["segment"]},
    {
      "id": "probe",
      "keys": ["row_id"],
      "tolerance": {"fields": [".pred"], "absolute_tolerance": 1e-08, "rounding_reason": "Independent solvers"}
    }
  ],
  "ml_design": {
    "model_decision": {"use_model": true, "mode": "A", "justification": "Prioritize units", "no_model_alternative": "A constant rule"},
    "prediction_unit": "customer",
    "rounding_digits": 8,
    "target": {"column": "y", "kind": "continuous"},
    "features": {"allowed": ["x1"], "forbidden": [{"column": "customer_score", "reason": "computed after the outcome"}]},
    "split": {
      "kind": "temporal_grouped",
      "source_table": "units",
      "row_id_column": "row_id",
      "time_column": "time_value",
      "group_column": "group_id",
      "proportions": {"train": 0.6, "validation": 0.2, "test": 0.2},
      "proportion_tolerance": 0.03,
      "time_order": "train_before_validation_before_test",
      "test_use": "final_evaluation_once",
      "train_end": "2024-02-06",
      "validation_end": "2024-02-18"
    },
    "leakage_rules": [
      {"id": "LK1", "kind": "target", "statement": "no feature derived from y"},
      {"id": "LK2", "kind": "time", "statement": "train dates before validation dates before test dates"},
      {"id": "LK3", "kind": "group", "statement": "Groups never cross partitions"},
      {"id": "LK4", "kind": "preprocessing", "statement": "scaling fit on train rows only"},
      {"id": "LK5", "kind": "tuning", "statement": "tuning uses train and validation rows only"}
    ],
    "preprocessing_fit": "train_only",
    "tuning": {"method": "none", "uses": "train_and_validation_only"},
    "target_leak_abs_corr_max": 0.98,
    "baseline": {"kind": "train_mean", "description": "mean of y over the train rows"},
    "metrics": {"primary": "rmse", "higher_is_better": false, "secondary": [], "min_improvement_over_baseline": 0.0},
    "reproducibility": {"seed": 4242, "rerun_tolerance": 1e-09},
    "model_class": "linear_reg",
    "fallback_when_no_lift": "hold",
    "fixtures": {"known_prediction_cases": ["probe"]},
    "uncertainty": {
      "method": "paired_bootstrap",
      "statistic": "improvement_over_baseline",
      "unit": "group",
      "level": 0.95,
      "replicates": 200,
      "seed": 4242,
      "use": "report_only"
    },
    "identification": {
      "claim_type": "predictive",
      "statement": "Forecast unit response",
      "causal_rule": null,
      "assumptions": [{"id": "scale", "text": "Stable scale", "if_wrong": "Withhold score", "check": "Compare units"}]
    },
    "model_only": {"outputs": ["scores"], "fixtures": ["probe"], "decision_inputs": [], "score_fields": [".pred"]},
    "engines": {"track_b": "qr", "track_a": "covariance"}
  }
}
```

Use these cases in `stage3/fixtures.json`. The prediction fixture fits a line with slope 2 and evaluates at 4. Use realistic feature and transformation edge cases in addition.

```json
[
  {"id": "gain", "inputs": [{"gain": 2}], "expected": {"rows": [{"segment": "all", "estimate": 2}]}},
  {
    "id": "probe",
    "inputs": [{"x1": 0, "y": 0}, {"x1": 1, "y": 2}, {"x1": 2, "y": 4}],
    "expected": {"rows": [{"row_id": "probe", ".pred": 8}]}
  }
]
```

Stage 3 acceptance and Stage 4 execution review respectively use the following lines. Replace the reviewer model label with the captured label.

```text
MODE_REVIEW {"model_review":{"mode":"A","verdict":"accepted","reason":"Forward split matches deployment"}}
MODE_REVIEW {"model_review":{"reviewer":{"tool":"claude","model":"review-model"},"validity":{"verdict":"accepted","reason":"Inputs precede response"},"assumptions":[{"id":"scale","verdict":"accepted","reason":"Units agree"}]}}
```

### Two builds and replay

Track A uses RSQLite to run the reviewed `stage4/track_a.sql` for frame, split and measured outputs. Its own R entry fits the closed-form slope from training covariance and variance. Track B reads the raw table and derives the same frame and split independently, then fits a QR regression via parsnip. Use separate implementations of data preparation, fitting and delivery. Only the shipped usage logger is required in common. See the [SQL and script assembly](../gates/tests/test_harness_optional.py) and [R examples](../gates/tests/r/harness_modes/). The synthetic example shares delivery and bootstrap scaffolding. For an actual build audit both implementations for common errors.

```sh
for t in a b
do
  mkdir -p "$run/stage4/track_$t"
  cp gates/r/ml_usage_log.R "$run/stage4/track_$t/ml_usage_log.R"
done
```

Name both helpers, entries and SQL in the reviewed design. Use this `stage4/runners.json`.

```json
{"track_a":{"cmd":["Rscript","stage4/track_a.R"],"results":"result.json"},
 "track_b":{"cmd":["Rscript","stage4/track_b.R"],"results":"result.json"}}
```

Each entry sources its own helper. Use `ml_usage_new(manifest,"none")`, take rows through `ml_rows(state,frame,step_id,step_kind)`, and call `ml_usage_write(state,file.path(tempdir(),"usage_log.csv"))` once. Fit on train, check validation, then evaluate test once at the end. Keep fit and scratch CSVs in the disposable temporary directory. Save only the final JSON in Stage 4. During fixtures read the supplied cases and the reviewed SQL on A. Never read the live snapshot for fixtures.

Set `OMP_NUM_THREADS`, `OPENBLAS_NUM_THREADS` and `MKL_NUM_THREADS` to 1 when generating saved results, as in the gate. Fix RNG kind and seeds, locale C, UTC, sort order and serialization precision. Avoid timestamps, randomized output order and automatic parallel workers. Use `jsonlite::write_json(..., auto_unbox=TRUE, digits=NA)` with lists for singleton arrays. Use the same versions throughout. Every gate replay checks the saved payload exactly and checks the fresh output hash against the original execution. A tolerance never licenses nondeterministic replay.

### Payload

Use `mode_outputs.gain` with a row `{"segment":"all","estimate":60}` for the measured total and `mode_outputs.scores` with rows such as `{"row_id":"R049",".pred":6.25}`. Deliver scores even on fallback. Also include top-level `model_evidence` in each model build. The following fields are required unless marked conditional.

| Field | Content |
|---|---|
| `engine`, `seed`, `feature_list` | Locked engine string, integer fit seed, ordered feature names as an array |
| `split_manifest` | CSV string with header `row_id,partition,time_value,group_id`. Partitions are train, validation and test |
| `modeling_frame` | CSV string with `row_id`, time and group columns when used, exact feature columns and target |
| `usage_log` | Shipped helper CSV string with `step_id,seq,step_kind,row_id` |
| `predictions` | CSV string with `row_id,.pred,.pred_baseline`, including every test ID |
| `metrics` | Object such as `{"partition":"test","n":12,"primary":"rmse","model":{"rmse":3.2},"baseline":{"kind":"train_mean","rmse":4.1}}`. Use actual unrounded values |
| `uncertainty_draws` | CSV string with `replicate,improvement`, IDs starting at 1, pairing both scores on each resample |
| `uncertainty` | Copy every locked uncertainty field and add numeric `estimate`, `lower`, `upper`. Use interpolated percentile bounds. Group splits resample whole groups |
| `assumptions_status` | Array such as `[{"id":"scale","status":"held","evidence":"Same units"}]`. Cover every ID with held, failed or uncertain |
| `claim` | Object such as `{"type":"predictive","statement":"Forecast response"}` |
| `claims_beats_baseline`, `lift_supported`, `fallback_applied` | Boolean recomputed lift, lift after uncertainty requirement and A's local fallback. Omit fallback for B |
| `disclosure` | Written limitation for unsupported lift, fallback or unresolved assumptions. Required also on the review object for any uncertain verdict |

The gate checks the shared frame, partitions, features, seed, usage, leakage, train baseline, test metrics, predictive agreement and intervals. It checks draws against the reported bounds. The reviewer checks the actual bootstrap generation, preprocessing and engine independence. Use only `train_mean` for RMSE or MAE, `train_prevalence` for AUC, log loss or Brier, or `majority_class` for accuracy or AUC. Accuracy cannot drive A. For A use numeric predictions. A tolerance naming `.pred` needs a rounding reason and no relative term. Start with 1e-8 for double precision and tighten against fixture evidence. A single unit straddling the cutoff within tolerance sends the whole population to fallback. The project caps are 1e-3 for RMSE and MAE and 1e-4 for bounded scores and log loss. Check conditioning and rescale large targets. If a seeded forest or boosted tree needs the same engine, set `model_class` to `random_forest` or `boosted_trees`, give `shared_engine_reason` and repeat it in the conclusion. The check then establishes independent preparation and agreement, with shared algorithm risk.

For a disjoint current population use a distinct single key such as `customer_id` instead of `row_id`. The gate compares the two current score tables and checks the held-out predictions separately. The reviewer must trace population membership and the scoring transform. Use stable text or integer keys, sorted by the declared key. Preserve leading zeros as text. Every overlapping ID must match its test prediction regardless of key name. Every `row_id` must match. For each affected track with unmatched IDs require a specific acceptance inside the execution `model_review`, for example:

```json
{"unchecked_scores":{"track_a":{"verdict":"accepted","reason":"Checked current cohort and training transform in SQL and R"},"track_b":{"verdict":"accepted","reason":"Rebuilt scores on the current cohort independently"}}}
```

The reviewer must check that the same fitted model and preprocessing were used and inspect out-of-sample scoring code. Each report under `stage4.modes.model.reports` records `scores_checked` and `scores_total`. Copy the generated “n of N scores checked” disclosures and reasons exactly. Agreement alone cannot verify a disjoint population's link to the fit.

### Action and disclosure

The example's verified action is `triage`. Units at or above 5 get `expand`, others `hold`. The gate computes an ordered row list such as `[{"unit":"R049","action":"expand"},{"unit":"R050","action":"hold"}]`. Unit IDs in this list are strings. Copy `stage4.modes.model.unit_actions` into the submission as `unit_actions` and check it against the operating list. On no lift, unresolved assumptions, uncertain review, late plan or a threshold disagreement, the gate uses the single agreed fallback for every unit. The harness supports a constant fallback. The disclosed status is exactly `Model: verified` or `Model: fallback`. Repeat each model reason code and every string in `model.disclosures`, including any `Test looks track_b: 2` line. These counts distinguish saved and executed evidence variants per builder. Unrecorded looks remain outside the check.

Keep the complete unit list on disk. Copy it programmatically from the verified receipt and compare the delivered IDs against the intended operating population. For example, use `Operational Action: triage`, a limits sentence, and `The rule was evaluated.` in the conclusion. Set `decision_action` to `triage` and include these `mode_claims` in addition to the complete unit list. For critique use [the bounded extraction procedure](orchestration_templates.md#programmatic-stage-4-extraction-rule) on the current results and submission. Retain the full files and hashes for the gate.

```json
[{"id":"chosen","type":"finding","quote":"The rule was evaluated.","evidence":["scores"]},
 {"id":"action","type":"recommendation","quote":"Operational Action: triage",
  "trace":{"action":"triage","applied_branch":"verified","findings":["chosen"]}}]
```

## Worked model B — check a measured rule

Expand when the share of units with `gain=1` exceeds 0.25. Otherwise hold. The requested diagnostic forecasts response. Use `{"model_decision":{"mode":"B","minimum":0,"minimum_param":"MIN","statement":"[STAKEHOLDER] Check the forecast separately."}}` before the lock. Confirm the measured decision and threshold at Stage 1.

Start with the A design. Set both mode values to B and use `"engines":{"track_b":"qr"}`. Remove `model_only`, `model_class`, `fallback_when_no_lift` and the inner `fixtures` from `ml_design`. Add `"builder":"rb"` and `"decision_output":{"path":"stage4/track_a_result.json","reconciliation_output":"gain"}` there. Remove the scores output and probe fixture everywhere. Use the same reviews with design mode B. Only B stages and reads the helper and supplies model evidence. A uses a model-free SQL entry, such as `SELECT avg(gain) FROM units` via `stage4/track_a.py`. Use `["python3","stage4/track_a.py"]` for its command. Round the SQL average in Python with `round(value, 8)`. B independently uses `round(mean(units$gain), 8)`. Both builds must match gain exactly. Replace the gain fixture with `{"id":"gain","inputs":[{"gain":0},{"gain":0},{"gain":1}],"expected":{"rows":[{"segment":"all","estimate":0.33333333}]}}`.

Use the following `stage3/plausible_ranges.json`. Once it, the fixtures and `stage3/adversarial.json` are saved, run `harness sensitivity "$run"` before review. Include the resulting `stage3/sensitivity.json` among the hashed subjects.

```json
{"schema_version":1,"status":"declared","rule_id":"gain","combination_policy":"one_at_a_time",
 "rule":{"inputs":{"gain":{"pointer":"/mode_outputs/gain/0/estimate","unit":"number"}},
 "branches":[{"action":"expand","when":[{"input":"gain","operator":">","threshold":0.25}]}],"otherwise":"hold"},
 "ranges":[{"id":"gain","unit":"number","kind":"input","constraints":[],"basis":"Variation","source_ref":"gain",
 "lower_change":-0.1,"upper_change":0.1,"step":0.01}]}
```

With 20 positive indicators among 60 units the measured rate is 0.33333333 and the action remains `expand` even if the model fails to improve. In the A submission example replace triage with expand, scores with gain and verified with supplementary. Omit `unit_actions`. State `Model: supplementary` and give the model disclosures. Never cite the diagnostic as the basis for a decision.

## Worked experiment — randomized purchase offer

Before locking, record `{"experiment_agreement":{"agreed":true,"statement":"[STAKEHOLDER] Agree to random allocation of the offer."}}` in `stage1/mode_records.json` or `stage2/mode_records.json`. The brief specifies a zero effect threshold. Record win, loss and fallback in the Stage 1 decision as above. The init database describes the eligible population. Plan a closed export with the assignment and outcome columns needed for both builds.

Use this `stage3/modes.json`. The project name `r_only` identifies the effect calculation. The harness still requires both tracks to deliver it.

```json
{
  "active_modes": ["experiment"],
  "ml_mode": "None",
  "status": "ready",
  "why": "Random assignment answers the expansion question.",
  "rejected": "Prior correlation cannot identify impact.",
  "decision_thresholds": [{"id": "ZERO", "value": 0}],
  "decision_rule": {"fallback": "hold", "branches": {"win": "expand", "loss": "hold", "fallback": "hold"}, "inputs": ["estimate", "lower", "upper"]},
  "allowed_claim_types": ["finding", "recommendation"],
  "judgment_rules": [
    {
      "id": "contrast",
      "claim_types": ["causal"],
      "causal_design": {"kind": "randomized", "basis": "Independent allocation before exposure"},
      "applies_when": [{"output": "experiment_summary"}, {"output": "experiment_result"}]
    }
  ],
  "reconciliation": {
    "outputs": [
      {
        "name": "experiment_summary",
        "keys": ["arm", "segment", "measure"],
        "tolerance": {
          "fields": ["total", "sum_squares"],
          "absolute_tolerance": 1e-09,
          "relative_tolerance": 0,
          "rounding_reason": "Independent floating-point summation"
        },
        "applies_when_fails": true
      },
      {
        "name": "experiment_result",
        "keys": ["measure", "segment"],
        "tolerance": {
          "fields": ["estimate", "lower", "upper"],
          "absolute_tolerance": 1e-09,
          "relative_tolerance": 0,
          "rounding_reason": "Interval arithmetic"
        }
      }
    ]
  },
  "fixtures": [
    {
      "id": "F-EXP-S",
      "keys": ["arm", "segment", "measure"],
      "tolerance": {
        "fields": ["total", "sum_squares"],
        "absolute_tolerance": 1e-09,
        "relative_tolerance": 0,
        "rounding_reason": "Independent floating-point summation"
      },
      "applies_when_fails": true
    },
    {
      "id": "F-EXP-R",
      "keys": ["measure", "segment"],
      "tolerance": {
        "fields": ["estimate", "lower", "upper"],
        "absolute_tolerance": 1e-09,
        "relative_tolerance": 0,
        "rounding_reason": "Interval arithmetic"
      }
    }
  ],
  "experiment": {
    "mode": "randomized",
    "effect_rule": "contrast",
    "r_only": {
      "outputs": ["experiment_result"],
      "fixtures": ["F-EXP-R"],
      "interval_methods": ["primary_effect"],
      "decision_inputs": ["estimate", "lower", "upper"]
    }
  },
  "interval_methods": [{"id": "primary_effect", "estimate": "purchase", "method": "wald_unpooled"}]
}
```

Use this `stage3/experiment_design.json`. Set actual windows before review. The example has no guardrail. For a guardrail supply a metric with `id,label,kind,higher_is_better,max_harm,on_breach` where the response is `fallback` or `report`. Retain the locked missing-data policy, balance and sample-size checks. For continuous outcomes use `welch_t` and a baseline SD. See the [project experiment contract](gates.md#project-experiment-verification) for alternative stopping rules and assignments.

```json
{
  "timing": "planned",
  "assignment": {
    "unit": "customer",
    "method": "independent fair coin",
    "table": "assignments",
    "unit_column": "id",
    "arm_column": "arm",
    "assigned_at_column": "assigned_at"
  },
  "arms": [{"id": "control", "value": "control", "share": 0.5}, {"id": "treatment", "value": "treatment", "share": 0.5}],
  "primary_metric": {
    "id": "purchase",
    "kind": "binary",
    "higher_is_better": true,
    "definition": "Customer purchases above the order threshold",
    "missing_outcome": "unresolved"
  },
  "guardrails": [],
  "segments": [],
  "sample_size": {
    "baseline": {"value": 0.1, "source": "prior cohort"},
    "mde": 0.03,
    "power": 0.8,
    "minimum_per_arm": {"control": 1700, "treatment": 1700}
  },
  "stopping": {"kind": "fixed_sample", "planned_start": "2027-01-01T00:00:00Z", "planned_end": "2027-02-01T00:00:00Z"},
  "analysis": {"method": "wald_unpooled", "interval_level": 0.95},
  "balance": {"covariates": [{"id": "prior", "kind": "continuous"}], "max_smd": 0.1, "alpha": 0.001},
  "exclusions": {"policy": "itt"},
  "decision_bar": {"win": {"lower_above": "ZERO"}, "loss": {"upper_below": "ZERO"}},
  "thresholds": {"ZERO": 0},
  "actions": {"win": "expand", "loss": "hold", "fallback": "hold"},
  "none_reason": "No other outcomes"
}
```

For `F-EXP-S` and `F-EXP-R` the executable example uses fixture input tuples `[arm,assigned,purchases,prior_events]` with `[["control",100,10,50],["treatment",100,20,50]]`. See `experiment_fixtures()` for all expected rows. Exercise missingness and unequal arms before launch. The worked effect is 0.1 with bounds 0.002001800773 and 0.197998199227. Use the following review lines in order.

```text
MODE_REVIEW {"experiment_review":{"mode":"randomized","verdict":"accepted","reason":"Design matches the adoption question"}}
MODE_REVIEW {"experiment_review":{"verdict":"accepted","reason":"Allocation and outcome coverage checked"}}
```

### Freeze after collection

Wait for Stage 3 lock before assignment. Freeze the first export before saving either live result or attempting Gate 4. An earlier result or receipt prevents first intake. Collect outside the run. Export a closed, checkpointed SQLite file containing the complete analysis snapshot. For the example use `assignments(id INTEGER PRIMARY KEY, arm TEXT, assigned_at TEXT, purchase INTEGER, prior INTEGER)` with UTC timestamps, control or treatment, and binary purchase and prior indicators. Include all assigned units. Create a cumulative JSON array in `$prep/looks.json` such as `[{"at":"2027-02-01T01:00:00Z","by":"analyst","purpose":"effect"}]`. Use actual completed look times with zones. Include safety looks with purpose `safety` and every effect look in order.

```sh
harness outcomes "$run" --db "$prep/complete.sqlite" --looks "$prep/looks.json"
# For a correction, retain prior looks and supply a reason.
harness outcomes "$run" --db "$prep/corrected.sqlite" --looks "$prep/all_looks.json" --reason "Restored missing export rows"
```

Run only the first command for a normal freeze. It creates read-only `outcomes/v1/outcomes.sqlite` and `outcomes/v1/receipt.json` with `sha256,at_ns,looks,lock,previous,reason`. Each correction increments the directory number and links the prior receipt. A replacement after live results or execution counts as another effect look. For a fixed test this triggers `peeked`. Preserve all prior artifacts and regenerate both results, review and later locks for a correction. There is no monitoring of off-run looks.

Only the live sandbox sees the selected export at its usual `input/data.sqlite` mount. Supply that same export in each builder's disposable working copy. The host's original `input/data.sqlite` remains frozen and unchanged. Do not add a file under `input/`. The export must include any required original columns. No automatic join or linkage verification is performed. Check assignment eligibility against the approved population in review. Stage 4 and later bind the intake history. Each execution manifest names its `snapshot.origin` and records before, opened and after hashes. The experiment gate queries assignment counts and dates from the export independently.

The win action must differ from both loss and fallback. For an experiment completed before init, use the complete export at init, `"timing":"already_run"` in the plan and `experiment.looks` in the declaration. Skip intake. Use `mode-check` to confirm the physical assignment table and every referenced column, including the filter. A completed experiment always takes fallback with `design_locked_late`. Include “locked after the experiment ran” in the conclusion. A planned trial assigned before its governing lock also takes fallback.

### Build and finish

Track A groups by arm in SQL and computes intervals in its entry. B independently derives summaries and effects. The example uses Python entries `stage4/track_a.py` and `stage4/track_b.py`, commands `["python3","stage4/track_a.py"]` and `["python3","stage4/track_b.py"]`, and `"results":"result.json"` on each track.

* `experiment_summary` has `arm,segment,measure,units_assigned,units_excluded,units_known,total,sum_squares`. Cover each arm for all metrics and covariates on segment `all`, plus locked primary segments. Use integer counts. When the summary contains continuous measures, `total` and `sum_squares` in this table and `F-EXP-S` may specify `relative_tolerance` up to 1e-12 in addition to the absolute cap of 1e-9. Counts remain exact.
* `experiment_result` has `measure,segment,estimate,lower,upper,method,interval_level,status,bar_result`. Use treatment minus control. Use `"NA"` for unavailable estimates and bounds. Mark predeclared rows `locked` and extra rows `exploratory`. Only the primary all-segment row gets win, loss or inconclusive. Others get `not_applicable`. The gate recomputes each interval, allows at most 1e-9 absolute error and applies timing, power, balance, missingness, guardrails and the decision bar.

With 200 and 400 purchases in equally sized arms of 2000 and matching baseline covariates, the lower bound is above zero. The example returns win and expand. Use this submission with each quote and a limits sentence in the conclusion.

```json
{"decision_action":"expand","mode_claims":[
 {"id":"primary","type":"finding","quote":"Purchase rates differed.","rule":"contrast","evidence":["experiment_result"],
  "result_row":{"measure":"purchase","segment":"all"}},
 {"id":"action","type":"recommendation","quote":"Operational Action: expand",
  "trace":{"action":"expand","applied_branch":"win","findings":["primary"]}}]}
```

Explain each experiment reason by exact code and include `Breach: Refunds` on its own line for a breached guardrail labeled Refunds. Label exploratory findings. For causal wording also allow `causal` in the declaration, set the finding type to causal and add `"ground":{"type":"locked-rule","ref":"contrast","applies_when_checked":["experiment_summary","experiment_result"]}`. Verify the premises. Never claim causation when allocation, coverage or timing makes it unsafe.

## Worked tradeoffs — annual store expansion

The example considers 5 additional orders per store, 50 stores, USD 25 per order and USD 6000 incremental annual cost. The brief or Stage 1 parameters include each amount, the zero bar and the horizon of 12 months. Before locking, copy the following plan's entire `figures` object into `mode_records.json` under `tradeoff_figures`. Record its statement in that round. For unknown amounts use JSON null and a written `reason`. Such a figure forces `figure_missing`.

**stage3/tradeoff_plan.json**

```json
{
  "figures": {
    "currency": "USD",
    "benefit_unit": "order",
    "reach_unit": "store",
    "horizon": "12 months",
    "figures": [
      {
        "id": "value",
        "role": "value",
        "amount": 25,
        "unit": "USD per order",
        "statement": "[STAKEHOLDER] Value 25 per order, reach 50 stores, expansion cost 6000, hold cost 0."
      },
      {
        "id": "reach",
        "role": "reach",
        "amount": 50,
        "unit": "store per 12 months",
        "statement": "[STAKEHOLDER] Value 25 per order, reach 50 stores, expansion cost 6000, hold cost 0."
      },
      {
        "id": "offer_cost",
        "role": "cost",
        "amount": 6000,
        "unit": "USD per 12 months",
        "statement": "[STAKEHOLDER] Value 25 per order, reach 50 stores, expansion cost 6000, hold cost 0.",
        "option": "expand"
      },
      {
        "id": "hold_cost",
        "role": "cost",
        "amount": 0,
        "unit": "USD per 12 months",
        "statement": "[STAKEHOLDER] Value 25 per order, reach 50 stores, expansion cost 6000, hold cost 0.",
        "option": "hold"
      }
    ]
  },
  "formula": "value*benefit-(cost-reference_cost)",
  "reference": "hold",
  "direction": "increase",
  "effect_unit": "order per store",
  "horizon_basis": "Annual commitment",
  "ranges": [
    {"id": "value", "lower_change": -10, "upper_change": 10, "step": 1, "basis": "Check local changes", "source_ref": "value"},
    {"id": "reach", "lower_change": -50, "upper_change": 50, "step": 5, "basis": "Check local changes", "source_ref": "reach"},
    {
      "id": "offer_cost",
      "lower_change": -5000,
      "upper_change": 5000,
      "step": 500,
      "basis": "Check local changes",
      "source_ref": "offer_cost"
    }
  ],
  "options": [
    {
      "option": "expand",
      "branch": "win",
      "label": "Wider offer",
      "effect": {"output": "gain", "row": {"segment": "all"}, "estimate": "estimate"}
    }
  ],
  "bar": {"threshold": "ZERO", "value": 0, "use": "estimate"},
  "no_interval_reason": "Full census"
}
```

**stage3/modes.json**

```json
{
  "active_modes": ["tradeoffs"],
  "ml_mode": "None",
  "status": "ready",
  "why": "Net gains determine expansion.",
  "rejected": "Volume ignores the cost.",
  "decision_thresholds": [{"id": "ZERO", "value": 0}],
  "decision_rule": {"fallback": "hold", "branches": {"win": "expand", "fallback": "hold"}},
  "allowed_claim_types": ["finding", "recommendation", "predictive"],
  "judgment_rules": [
    {
      "id": "margin",
      "claim_types": ["finding"],
      "fixtures": ["F-TR-R"],
      "assumptions": [{"if_wrong": "Revisit reach"}],
      "applies_when": [{"output": "tradeoff_result"}, {"output": "gain"}]
    }
  ],
  "reconciliation": {"outputs": [{"name": "gain", "keys": ["segment"]}, {"name": "tradeoff_result", "keys": ["option"]}]},
  "fixtures": [{"id": "gain", "keys": ["segment"]}, {"id": "F-TR-R", "keys": ["option"]}],
  "tradeoffs": {"mode": "net_benefit", "rule": "margin"}
}
```

**stage3/fixtures.json**

```json
[
  {"id": "gain", "inputs": [{"id": 1}], "expected": {"rows": [{"segment": "all", "estimate": 1}]}},
  {
    "id": "F-TR-R",
    "inputs": [{"option": "expand", "estimate": 2}],
    "expected": {
      "rows": [
        {"option": "expand", "benefit": 100, "added_cost": 6000, "net_benefit": -3500},
        {"option": "hold", "benefit": 0, "added_cost": 0, "net_benefit": 0}
      ]
    }
  }
]
```

Use the same Python runner arrangement as the trial. Track A counts sales in SQL. B counts separately. Both emit `gain` and `tradeoff_result`. Review units, assumptions and every source row. Use these review lines.

```text
MODE_REVIEW {"tradeoff_review":{"mode":"net_benefit","verdict":"accepted","reason":"Horizon and units match"}}
MODE_REVIEW {"tradeoff_review":{"verdict":"accepted","reason":"Checked costs and effects"}}
```

If an operating condition is uncertain outside an experiment, include `"condition":"uncertain"` in the accepted Stage 4 `tradeoff_review`. The gate takes fallback. Carry `condition_uncertain` into the conclusion and use `"condition":{"status":"uncertain"}` in the fallback trace. If discovered later, repeat execution review and the gate before submitting.

The reference row is all zeros. The expansion row has `benefit=250`, `added_cost=6000`, `net_benefit=250`. Carry available effect bounds through `benefit_lower,benefit_upper,net_benefit_lower,net_benefit_upper`. Omit uncomputable options. Net benefit must be positive and meet the bar. Enter these lines in the conclusion, with a limitation about reach.

```text
The cost and value figures came from the Stakeholder.
Net benefit Wider offer: 250
Break-even Wider offer: 24
Sensitivity value: flips at 24
Sensitivity reach: flips at 45
Sensitivity offer_cost: flips at 6500
Net benefit is positive.
Operational Action: expand
```

Use the verified sensitivity for each figure, with `no flip in range` or `not assessable` in place of the flip phrase when applicable. For bounds use `Net benefit Wider offer: estimate (lower to upper)` with numbers, or `not available` for an unavailable row. Use `none` for an undefined break-even. Disclose all reason codes. The break-even uses added cost plus the bar divided by the benefit used by that bar.

```json
{"decision_action":"expand","mode_claims":[
 {"id":"net","type":"finding","quote":"Net benefit is positive.","rule":"margin","evidence":["tradeoff_result"]},
 {"id":"action","type":"recommendation","quote":"Operational Action: expand",
  "trace":{"action":"expand","applied_branch":"win","findings":["net"],"condition":{"status":"held"}}}]}
```

## Combinations

Merge the record blocks, active mode names, fixtures, outputs, rules, thresholds, plan files and both sets of review keys. Use the valuation branch and action from the gate for the single recommendation. Include both sets of disclosures. Declare ranges for every input to the controlling rule. Report the valuation's single-figure sensitivity and avoid joint robustness claims.

* **A plus tradeoffs.** The example values measured gain as above. A failed fit gives hold even when measured gain clears the bar. To value a forecast instead use an effect such as `{"output":"scores","row":{"customer_id":"current"},"estimate":".pred"}` with compatible units and a locked single-key score table. Retain the model's agreed fallback in the valuation rule. On a veto every unit receives that fallback.
* **B plus tradeoffs.** Use the same measured gain example. Only the measured `decision_output.reconciliation_output` may supply effects. Even an uncertain diagnostic leaves the valuation unchanged. A score source is refused.
* **Experiment plus tradeoffs.** Keep the experiment's three actions. Use only the win option and an effect of `{"output":"experiment_result","row":{"measure":"purchase","segment":"all"},"estimate":"estimate","lower":"lower","upper":"upper"}`. Match the metric direction. Set `tradeoff_plan` inside `stage3/experiment_design.json` to `{"path":"stage3/tradeoff_plan.json","sha256":"..."}` using the actual current relative path and digest. Freeze that reference before assignment. The test values 10000 customers at USD 30 per purchase with USD 2000 setup and USD 0.10 per customer. An effect of 0.10 gives USD 27000 net benefit. Apply the lower-bound bar to decide. An excessive bar vetoes a win, and extra looks force hold even with positive net benefit. Cite both the primary and valuation finding IDs in the recommendation.
