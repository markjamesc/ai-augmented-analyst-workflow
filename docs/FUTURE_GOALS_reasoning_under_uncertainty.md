# Future Goal: Reasoning Under Uncertainty

**Status:** Future goal. This note records an intended direction. It does not change current procedures, gates, templates, or approval authority, and it is not implemented.

## Goal

Add a much stronger reasoning element to the workflow: apply the principles of reasoning under uncertainty (ampliative reasoning, not deduction) so that confidence is matched to the evidence. The aim is not merely to reduce uncertainty in every case, but to move belief only as far as the evidence warrants. New evidence can also increase uncertainty, for example when a confounder is found.

## What exists today

The workflow already does the deductive half well:

- The gates check that each step follows from the locked design and that numbers recompute exactly.
- Risk review blocks claims the data cannot support.

These controls ask whether a conclusion follows from stated premises and whether figures are correct. They only partly address how sure one should be that a finding means what it appears to mean.

## Principles to bring in

The following are principles of ampliative reasoning — reasoning that goes beyond what the premises guarantee. They are future goals for how findings are formed and checked, not current requirements.

- **Induction from observed cases.** Generalize from the cases in hand, with explicit attention to how far those cases can support the generalization.
- **Inference to the best explanation.** Prefer the explanation that fits the evidence, is simpler, has broader scope, and needs the fewest ad hoc patches.
- **Bayesian updating.** Evidence should move belief by how much more likely it is if the hypothesis is true than if it is false. Evidence that is equally likely either way should not move belief.
- **Causal and counterfactual reasoning.** Support a causal claim with a mechanism, or with a design that rules out confounders, rather than with association alone.

Conclusions under this standard are graded and defeasible. They are judged by calibration, predictive accuracy, and robustness. A later period of data, or a newly identified confounder, can weaken or overturn a finding; it can also increase uncertainty rather than reduce it.

## Planned workflow changes

These changes would make reasoning under uncertainty explicit and checkable. They are proposed, not adopted.

1. **Graded conclusions.** Each finding states the strength of its evidence, the sample or period it rests on, and what would overturn it, instead of a flat statement.
2. **Rival explanations.** Before a finding counts, the design lists alternative explanations and confounders, and the analysts test them.
3. **Belief tracking across repeated data deliveries.** When data arrive in successive periods, each new period strengthens or weakens existing findings rather than only re-reporting them.
4. **Compounding premises.** Independent assumptions do not keep the same confidence when they are combined. Ten independent premises, each at 90% confidence, yield about 35% joint confidence. Findings should state how their assumptions combine.

## Pilot before adopting

Try the changes on one benchmark case before adopting them in the general workflow. Measure whether they catch more errors than the current method.

## Keep the deductive core

Probability calculations given a model still follow deductively, and the existing gates should keep checking that steps follow from the locked design and that numbers recompute exactly. The uncertain part is choosing the model, the priors, and the assumptions. This future goal adds a checkable layer for that uncertain part; it does not replace the deductive core.
