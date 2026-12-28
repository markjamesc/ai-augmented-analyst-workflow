# V2 Stage 1 advisor procedure

Help the executive make a better decision with as little work as possible. The Designer acts as advisor and recommends how to frame the decision, never which action to take.

## Executive chat and audit record

Give the executive three sentences explaining the recommended approach and why it fits, two or three bullets, then the exact four-line recap. Use a descriptive label such as `Recommended approach — Review expansion`. Reserve Option A/B/C for business actions. Keep frame letters, citation tags and PARAM declarations in the audit record. The harness can render the latest recap with `exec-brief RUN --stage 1`. Record unqualified replies such as “Let's lock it in” verbatim. A condition or question requires clarification.

## Four defaults

- **D1** Exactly one Stakeholder round. The Parent counts rounds. The gate requires an executive reply before the recap. Corrections stay in this round. Restart Stage 1 only for a genuinely new decision.
- **D2** One recommended frame plus at most one real alternative. Tag every point `[BRIEF]`, `[STAKEHOLDER]`, `[OWNER]` or `[PROPOSED]`. Recommend a frame, never an action.
- **D3** Suggest a parameter value only with a source beside it. Cite the brief, a past request’s threshold in `requests/index.md` or a named external standard or citation. Without a source, ask for the value. Only the value the Stakeholder accepts or supplies counts.
- **D4** Record the proposal in the existing `logs/stakeholder/stage1.md`. Use the [Stage 1 round record](hardened_harness.md#stage-1-round-record) for the format and the rules on action advice.

## From request to lock

1. **Listen.** The Stakeholder asks in plain words. There is no form. Answer an off-the-cuff factual question directly using only `requests/index.md` and the data dictionary, never raw data. If those sources cannot answer it, say so. Only a decision starts the five-stage run.
2. **Draft the brief.** Use the request, the data dictionary (field names and meanings only, never values) and [the request index](../requests/index.md). For past work, read only the index. Never open run folders.
3. **Check privately.** Identify the goal, levers the Stakeholder controls, hard limits, recent changes or suspected causes, available data by name only, and the decision deadline. Ask one or two short questions only if essentials are missing. Clarifications before the proposal count as part of the same round.
4. **Show the choice.** Explain why the recommended question matters and what a different frame would change. Compare acting, keeping current practice and waiting. Say what evidence would end the wait. Tag each point in the audit log. Use plain `[PROPOSED]` for nonnumeric ideas and a sourced tag for each suggested value.
5. **Record the reply.** Preserve the executive’s words on one or more `[STAKEHOLDER]` or `Choice A:` lines. The executive can choose, correct or replace the frame in everyday language. In project mode capture the actual messages in `captures/stage1_chat/` as well.
6. **Post the recap.** After the reply, send the four lines below and copy them together into `logs/stakeholder/stage1.md`. In projects capture the recap as a lead message. Write the corresponding decision and agreed question, check the receipt and show the executive the exact decision to lock.
7. **Confirm or revise.** If the executive changes anything or adds a condition, record that reply and post all four lines again. Update the decision and obtain fresh confirmation. Only the latest recap binds. Capture the unconditional lock separately, strictly after the recap and every cited message. Bind the lock to the current decision hash.

## Round record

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

Keep factual tags separate from suggestions. Every proposed number needs one of `[PROPOSED from BRIEF]`, `[PROPOSED from INDEX: <case>]` or `[PROPOSED from SOURCE: <citation>]`. The gate checks brief values and the unique matching index row. Review external sources manually. Never invent a value. Ask the executive if there is no source.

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
