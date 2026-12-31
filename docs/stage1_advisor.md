# V3 Stage 1 advisor procedure

## Root-cause Stage 1 decision

For every root-cause decision, write these exact lines in `stage1/stage1_decision.md`, each on its own line: `Chance test: interval excludes zero`, `Minimum meaningful change: contribution threshold` and `Root cause unexplained: keep current policy and watch`. Also write one `Root cause <explanation>: <action>` line for each explanation, for example `Root cause mobile: repair`, matching the action later declared in the design. Do not paraphrase these lines or put a numeric threshold on the `Minimum meaningful change` line. Explain the agreed numeric minimum in plain business words and record that number in the brief or on a confirmed `PARAM` line. If Stage 1 was already locked without these lines, Stage 1 and all later stages must be relocked.

Help the executive make a better decision with as little work as possible. The Designer acts as advisor and recommends how to frame the decision, never which action to take.

## Executive chat and audit record

Give the executive three sentences explaining the recommended approach and why it fits, two or three bullets, then the exact four-line recap. Use a descriptive label such as `Recommended approach — Review expansion`. Reserve Option A/B/C for business actions. Keep frame letters, citation tags and PARAM declarations in the audit record. The harness can render the latest recap with `exec-brief RUN --stage 1`. Record unqualified replies such as “Let's lock it in” verbatim. A condition or question requires clarification.

## Four defaults

- **D1** Exactly one Stakeholder round. The Parent counts rounds. The gate requires an executive reply before the recap. Corrections stay in this round. Restart Stage 1 only for a genuinely new decision.
- **D2** One recommended frame plus at most one real alternative. Tag every point `[BRIEF]`, `[STAKEHOLDER]`, `[OWNER]` or `[PROPOSED]`. Recommend a frame, never an action.
- **D3** Suggest a parameter value only with a source beside it. Cite the brief, a locked decision or commitment in the filtered advisor view or a named external standard or citation. Without a source, ask for the value. Only the value the Stakeholder accepts or supplies counts.
- **D4** Record the proposal in the existing `logs/stakeholder/stage1.md`. Use the [Stage 1 round record](hardened_harness.md#stage-1-round-record) for the format and the rules on action advice.

## From request to lock

1. **Listen.** The Stakeholder asks in plain words. There is no form. The Parent answers factual questions about past results from the full owner index and keeps those answers outside the Designer’s packet. Only a decision starts the five-stage run.
2. **Draft the brief.** Use the request and the data dictionary (field names and meanings only). Historical values belong only in cited proposals unless the Stakeholder’s own request contains them. For past work use only the [filtered advisor view](hardened_harness.md#optional-commitment-ledger). Never open past run folders.
3. **Check privately.** Identify the goal, levers the Stakeholder controls, hard limits, recent changes or suspected causes, available data by name only, and the decision deadline. Ask one or two short questions only if essentials are missing. Clarifications before the proposal count as part of the same round.
4. **Show the choice.** Explain why the recommended question matters and what a different frame would change. Compare acting, keeping current practice and waiting. Say what evidence would end the wait. Tag each point in the audit log. Use plain `[PROPOSED]` for nonnumeric ideas and a sourced tag for each suggested value.
5. **Record the reply.** Preserve the executive’s words on one or more `[STAKEHOLDER]` or `Choice A:` lines. The executive can choose, correct or replace the frame in everyday language. In project mode capture the actual messages in `captures/stage1_chat/` as well.
6. **Post the recap.** After the reply, send the four lines below and copy them together into `logs/stakeholder/stage1.md`. In projects capture the recap as a lead message. Write the corresponding decision and agreed question, check the receipt and show the executive the exact decision to lock.
7. **Confirm or revise.** If the executive changes anything or adds a condition, record that reply and post all four lines again. Update the decision and obtain fresh confirmation. Only the latest recap binds. Capture the unconditional lock separately, strictly after the recap and every cited message. Bind the lock to the current decision hash.

## Round record

Raise at most three relevant historical conflicts across both frames in the same confirm-or-correct round. In chat, cite the source and date in ordinary words, for example “Your December 22 LAFD decision set a 15% missing-data limit. Keep it here?” In the log, put the date in the citation only. Copy the proposed limit into the frame point without the chat introduction. The Stakeholder can accept, reject or override each proposal. Rejection here leaves the original hold active. A past value becomes a `PARAM` only when the latest recap includes it and the Stakeholder confirms that recap.

For a commitment, record a point such as `Frame A [PROPOSED from LEDGER: v2-lafd-response-metrics 2026-12-22] Consider a 15% missing-data limit.` Use the exact ID and source date from the frozen view. Repeating an ID counts once. For INDEX use the full case folder name to keep the live lookup unambiguous as rows accumulate.

Use one line per point and exactly one `Recommend` line naming an offered uppercase letter. For example, suppose the brief sets a 9% limit.

```text
Frame A [PROPOSED from BRIEF] Review expansion under the 9% limit.
Frame B [OWNER] Review staffing levels instead.
Recommend A
[STAKEHOLDER] That one. Make it 8% instead of 9%. Leave Canada out.
Frame: A — Review expansion.
Numbers: 8% limit
Exclusions: Canada
Confirm to lock: Does this match what you want to lock?
```

The last four lines are the exact template. Keep their labels, order and question. State the chosen frame in plain English. An offered letter must match the offer. For a replacement use `Owner-corrected — …`, `Custom — …` or the corrected statement itself. List active thresholds, amounts and deadlines on the Numbers line, separated by semicolons. Numbers in the frame also bind the decision. List each excluded place, group or category separately on the Exclusions line, for example `UK; Tier 2; accounts under 50 seats`. A comma list also works when there are no semicolons. Use `None` for each empty list. Markdown emphasis, headings, quotes and bullets are optional. Keep superseded values in the negotiation.

Keep factual tags separate from suggestions. Every proposed number needs one of `[PROPOSED from BRIEF]`, `[PROPOSED from INDEX: <case>]`, `[PROPOSED from LEDGER: <commitment_id> <source_date>]` or `[PROPOSED from SOURCE: <citation>]`. The gate checks brief values and the cited commitment or the locked decision cell of the unique matching index row. Review external sources manually. Never invent a value. Ask the executive if there is no source.

In the harness, save the agreed text in `stage1/stage1_decision.md` or `stage1/stage1_framing.md`. For the example, write “Review expansion under an 8% limit. Exclude Canada.” Add `PARAM limit 8%` on its own line for the supplied value. A declaration cannot authorize a discarded offer. See [harness disclosure checks](hardened_harness.md#stage-2-catalog-and-disclosure-checks).

## Confirmation and replay

“Yes”, “Approved”, “Good to lock” and “Lock it” confirm the recap. “Lock it. I’ll review the deck tomorrow.” schedules separate work and is fine. “Lock it tomorrow.” defers the lock. A condition, new number, objection, scope edit, switch of frame, partial or delegated approval, hedge or retraction requires an updated four-line recap and clean confirmation. The whole message counts even if the recorded quote is shorter. The Parent may still ask “Lock it? yes/no” and record the immediate affirmative with the question. Stages 2 and 5 keep their existing approval rules.

Real runs require a human Stakeholder. Simulated runs use the run-start setting, persona and `SIMULATED_STAKEHOLDER_LOCK` actor. Simulated approval wording is forbidden in real runs.

## What the gate checks

- `gates/stage1_advisor.py` checks the offer, recommendation, source tags and complete recap blocks. It checks advisor action advice on frame points and the recap frame. It leaves interpretation of the executive’s conversational reply to the advisor.
- A later executive turn makes the recap stale unless it is the clean lock itself. The latest captured recap must agree with the log. A yes must answer the lock prompt. Later amendments or retractions invalidate the lock, including after confirmation.
- Each recap number must come from the brief, a sourced offer or an executive message before lock. The decision must reflect the chosen frame, retain every active value and preserve explicit scope exclusions. Omit rejected numbers or mark them as excluded. Unconfirmed values cannot enter the decision, including through nested fields or parameter declarations.
- Stage 2 may use active values and unrelated brief facts. A withdrawn threshold or a value dropped from an earlier recap cannot return through a brief citation or earlier statement.
- Comparison uses normalized magnitudes and content words. Review units, dates, quoted meaning, direction of inequalities and the fit between the reply and the recap manually.

If a randomized comparison may be needed, explain why and ask whether the Stakeholder agrees during the existing conversation. Capture the reply as a statement, cite it in sources and record [experiment_agreement](stages.md#optional-experiment-mode) before the Stage 1 or Stage 2 lock. Leave the final choice to Stage 3.

If costs could change the decision, ask in one message before the Stage 1 or Stage 2 lock. “Over what period and in which currency should we compare options? What does each option cost, including continuing as usual, what is each extra unit of benefit worth, and how many units will we reach?” Capture the Stakeholder reply and cite it in [tradeoff_figures](gates.md#project-cost-and-benefit-verification).
