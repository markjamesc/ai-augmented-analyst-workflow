# Designer mode-selection guide

## v3.1 decision boundary

For root-cause analysis or decomposition, agree on a positive minimum meaningful change and a chance test before recommending action. If the measured change is below the minimum, within chance or cannot be assessed, **keep current policy and watch**. Call this the no meaningful change outcome. At Stage 3 lock the test and fallback before seeing results. Use the [decomposition template](harness_modes.md#before-the-locks).

For every root-cause decision, write these exact lines in `stage1/stage1_decision.md`, each on its own line: `Chance test: interval excludes zero`, `Minimum meaningful change: contribution threshold` and `Root cause unexplained: keep current policy and watch`. Also write one `Root cause <explanation>: <action>` line for each explanation, for example `Root cause mobile: repair`, matching the action later declared in the design. Do not paraphrase these lines or put a numeric threshold on the `Minimum meaningful change` line. Explain the agreed numeric minimum in plain business words and record that number in the brief or on a confirmed `PARAM` line. If Stage 1 was already locked without these lines, Stage 1 and all later stages must be relocked.

See the [slim harness mode contract](harness_modes.md) for mode records, independent builds, outcome intake and worked examples.

## Purpose and timing

In Stage 3 the Lead Designer chooses the mode. The reviewer checks it against an [independent choice](orchestration_templates.md#blind-mode-check) sealed by the Gate Runner before the reviewer sees the design. **Choose the mode from the locked decision and question before seeing any results. Never change it to fit the results.**

## Quick procedure

1. Read both locks, including the decision rule and any `experiment_agreement` and `tradeoff_figures`.
2. Default to normal. A name alone is insufficient.
3. Choose at most one base mode.
   - Explain one metric’s change between periods → `root_cause`.
   - Measure an effect through random assignment → `experiment`, unless refused.
   - A model score determines action → `model`, A.
   - The question explicitly requires a supplementary model or model check → `model`, B.
   - Otherwise → `normal`.
4. Add `tradeoffs` when extra benefit’s value minus added cost determines action. Replace `normal` if applicable.
5. Check the combination table. If incompatible modes are needed, name the supported set answering the locked question and return to framing to split it.
6. Check records. Name the required mode even when records are missing.
7. Complete and justify the answer block.

## Answer format

```text
active_modes: <normal | model | experiment | root_cause | tradeoffs, comma-separated>
ml_mode: <None | A | B>
timing: <planned | already_run>   (only when experiment is active)
records: experiment_agreement=<state>; tradeoff_figures=<state>
status: <ready | confirm_records | return_to_framing>
why: <one sentence citing the locked decision and question>
rejected: <nearest alternative and why it does not fit>
```

Give one supported set in any order. `normal` stands alone. Include `model` exactly when `ml_mode` is A or B.

Exclude refused experiments (`refused`). Mark other existing records `locked`. Explain nonuse in `why` or `rejected`. For unnecessary records use `not_needed` if confirmed absent, `not_shown` if unknown.

Missing requirements (`missing`) or incompatible modes mean `return_to_framing`. Otherwise, any unseen record (`not_shown`) means `confirm_records`. Else use `ready`.

## The modes

### Normal run (default)

**Choose when** a reconciled rule decides from rates, totals, trends, group comparisons, before-and-after differences or threshold checks. Reconciled means independent calculations agree on the outputs the rule uses.

**Stay with the normal run when** observed fields suffice.

**Must already be recorded** — Stage 1 and 2 locks.

**What it cannot do** — turn an observed difference into a causal claim. Keep findings descriptive or associational unless a locked causal rule meets its existing premises.

### Model verification, Mode A

**Choose when** the locked rule uses a score predicting an unknown outcome to select an action per customer, site or period.

**Stay with the normal run when** a simple rule on observed fields suffices, or no locked action uses a prediction. For a requested supplementary model, see Mode B.

**Must already be recorded** — score threshold from the brief or a Stage 1 statement, actions on both sides and fallback for no lift (no sufficient improvement over baseline).

**What it cannot do** — establish causation through prediction alone.

### Model verification, Mode B

**Choose when** the locked question explicitly requests a diagnostic or supplementary model and the reconciled rule still decides.

**Stay with the normal run when** a model would merely be interesting or is only the named method for an ordinary answer. A requested check counts as a requirement.

**Must already be recorded** — a decision rule that works without the model.

**What it cannot do** — select an action or change the rule, membership, holds or recommendation.

**If the score changed, could the locked action change?** Yes means A. No means B for a requested model check or supplement, otherwise normal.

### Experiment (A/B testing)

**Choose when** the decision depends on whether an action causes an outcome and randomly assigned groups supply the evidence.

**Stay with the normal run when** assignment was not random, a trial is only a possible action, or the Stakeholder refused random assignment.

**Must already be recorded** — `experiment_agreement` with `agreed: true`.

**What it cannot do** — compare more than two arms, assign units or monitor collection.

Use `planned` only when the plan locks before both assignment and access to outcomes. Otherwise use `already_run`, including for an agreed randomized test that has ended. **`already_run` always takes the locked fallback and cannot support a causal claim in this mode.**

### Root-cause analysis

**Choose when** the question asks why one ratio or total rose or fell between two periods. Lock only when explanations lead to different actions.

**Stay with the normal run when** the question asks whether or how much a metric changed, why groups differ within one period, or whether a difference followed one named action.

**Must already be recorded** — metric, direction, action for each testable explanation, action if unexplained and smallest contribution worth acting on.

**What it cannot do** — prove causes through decomposition, which breaks a change into contributions. Describe findings as “likely contributors”.

### Cost and benefit tradeoffs

**Choose when** the rule compares options by incremental net value. Multiply extra benefit by its unit value and subtract added cost relative to a reference option.

**Stay with the normal run when** the question describes cost or checks one amount against a cap or budget.

**Must already be recorded** — `tradeoff_figures`.

**What it cannot do** — establish that the option caused the benefit. Outside experiments, the calculation assumes the measured difference would follow from the choice.

## Combinations

Only these sets are supported.

| Active modes | `ml_mode` | Condition |
| ---|---|--- |
| normal | None | Default |
| model | A | Score has a locked decision role |
| model | B | Score is supplementary |
| experiment | None | No model and no `ml_design` |
| root_cause | None | Runs alone |
| tradeoffs | None | Values a reconciled measured output |
| model, tradeoffs | A | Values a reconciled Mode A forecast or measured output. If the model falls back, so does the tradeoff decision |
| model, tradeoffs | B | Values a three-way measured output, never the Mode B forecast |
| experiment, tradeoffs | None | One candidate, mapped to the win branch. Uses the primary all-segment contrast with both bounds and matching direction. The experiment plan binds the tradeoff plan before launch |

A reasoned `none` preserves standalone status. Tradeoffs can veto a win but cannot rescue a nonwinning experiment.

| Refused | Reason to give |
| ---|--- |
| root_cause with model A or B | Decomposition runs alone |
| root_cause with experiment | Decomposition runs alone |
| root_cause with tradeoffs | A contribution to a past change is not the incremental benefit of an option. Value the option separately |
| experiment with model A or B, with or without tradeoffs | The locked primary contrast decides. No model may accompany it |

If needed modes cannot combine, follow step 5. Never silently drop one.

## Stakeholder questions and records before lock

Ask only about likely modes in plain words within the single round. Collect records in Stage 1 where possible, Stage 2 at latest. Choose in Stage 3.

| Likely mode | Stage 1 question | Stage 2 question |
| ---|---|--- |
| Normal | What will you do on each side of the threshold? | Are these the right groups, dates and measures? |
| Model A | What action follows a high or low score? At what cutoff? What if a simple rule works equally well? | What are we predicting, for whom, and when must the prediction be available? |
| Model B | Should the model only check the existing rule? | Which result should the model check? |
| Experiment | Do you agree to assign units randomly to the new action or current practice? What result would make you adopt or reject it? | Which unit, primary outcome, period and harms matter? Do you still agree? |
| Root cause | Which explanations do you suspect? What action follows each? How large must a contribution be? | Which metric, two periods and breakdowns? |
| Tradeoffs | Which period and currency? What does each option cost, including current practice? What is each extra benefit unit worth? How many units will we reach? | Are units, periods and options correct for each amount? |

### Experiment agreement

In `experiment_agreement`, record `agreed` (`true` or `false`) and `statement` (captured statement ID). Capture the Stakeholder’s own statement before lock and cite it in that document’s `sources`. Stage 2 takes precedence.

### Cost and value figures

Record `tradeoff_figures` with `currency`, `benefit_unit`, `horizon` and, when applicable, `reach_unit`. The `figures` list requires exactly one positive value (currency per benefit unit), at most one positive reach (reach units per horizon) and nonnegative costs for every option compared, including the reference (currency per horizon or per reach unit).

Each row needs a unique lowercase `id`, `role`, `amount`, `unit` and `statement`. Cost rows also need `option`. Cite each statement in `sources`. Each known amount must appear in a captured Stakeholder quote predating the lock. “Free” can document zero cost. Stage 2 takes precedence. Never convert units.

### Missing, refused or unused records

| Situation | Required action |
| ---|--- |
| Experiment needed, agreement missing | Name experiment with `return_to_framing`. Ask, capture and obtain a fresh lock before activating it |
| Experiment refused | Exclude it. Use the remaining supported mode, normally a normal run with associational wording |
| Agreement true in either stage, experiment unused | Record `none` with a reason. Omission fails G3 |
| Net value needed, figures missing | Name tradeoffs with `return_to_framing`. Obtain figures and a fresh lock |
| One amount unknown | Ask first. A `null` amount with a reason forces fallback (`figure_missing`) |
| Figures recorded, net value unused | Record `none` with a reason. Omission fails G3 |
| Model threshold, action map or explanation branch missing | Name the mode with `return_to_framing`. Never invent the missing requirement |

## Look-alikes

Examples follow answer order.

| Deciding question | Answers | Example |
| ---|---|--- |
| Explain change over time or compare groups? | root_cause / normal | Why did returns fall from May to June? Which region had more returns? |
| Random assignment or before-and-after comparison? | experiment / normal | Randomize reminders to measure their effect. Compare orders before and after universal reminders. |
| Is the trial evidence or a possible action? | experiment / normal | Randomize the offer to decide adoption. Start a trial for gaps above threshold. |
| Does action require a prediction or an observed fact? | model A / normal | Call customers above a churn-risk cutoff. Call customers whose last order predates the cutoff. |
| Could a different score change the locked action? | Yes → model A. No, with a requested model check → model B; otherwise normal | Predicted-risk scores select inspection sites. The rule selects sites and a requested model checks the pattern. |
| Weigh added value against cost or describe cost? | tradeoffs / normal | Is faster shipping worth its extra cost? What did shipping cost last quarter? |
| With the mode name removed, does the decision or a requested check still need that mode? | No → normal. Yes → the required mode | “Use machine learning to report sales by store.” “Use machine learning to target stores by predicted demand.” |
| Is a win sufficient or must gains cover costs? | experiment / experiment, tradeoffs | Adopt on a randomized conversion win. Adopt only if that win also pays for delivery. |

## Recording the choice

In the Stage 3 design sent for review, include the block, quote both locks, cite Stakeholder statement IDs and justify the rejection.

Always set `ml_mode` in the Stage 3 design receipt. For A or B, include `ml_design` with `model_decision` containing `use_model: true`, `mode`, `justification` and `no_model_alternative`. For None, omit `ml_design`.

Set `experiment.mode` to `randomized`, `root_cause.mode` to `decompose` and `tradeoffs.mode` to `net_benefit` when active. For unused modes give `none` with a reason or omit the field where G3 permits.

Feasibility findings about structure and quality are not results. If they rule out the required mode, return to framing. For genuine errors, supersede the Stage 3 lock, repeat review, relock and disclose the change. After launch or the first G4b PASS, a plan change can force fallback. See [experiment recovery](stages.md#optional-experiment-mode), [root-cause recovery](gates.md#project-root-cause-verification) and [tradeoff recovery](gates.md#project-cost-and-benefit-verification). Treat ideas prompted by results as exploratory or start a new project.

## Reviewer checklist

1. My answer block was submitted and sealed before I saw the lead’s design.
2. Blocks match or each difference became a numbered finding resolved before lock.
3. Quoted requirements justify the choice without mode names.
4. The combination is supported.
5. Required Stakeholder records are authentic, predate lock and support the interpretation.
6. Every required `none` has a specific reason.
7. I fairly considered a simpler normal run.
8. For A or B, I independently derived split and leakage rules and verified the score’s role.
9. For root cause, I independently chose periods and challenged selective periods and omitted explanations.
10. Experiment timing is correct. Balance and allocation checks remain effective.
11. For tradeoffs, each amount matches its role, option, unit and horizon.
12. **Choose the mode from the locked decision and question before seeing any results. Never change it to fit the results.**
13. `experiment_review`, `root_cause_review` and `tradeoff_review` exist wherever their matching design fields appear, including `none`. Each gives the matching `mode`, `verdict: accepted` and a reason.

## Details

- [Stages and recovery](stages.md)
- [Plan fields and tolerances](gates.md)
- [Stage 1 records](stage1_advisor.md)
