"""The Stage 5 brief names the reviewed recommendation and states each fragility finding once."""
import json
import tempfile
import unittest
from pathlib import Path

from gates import executive_brief as brief

OPTIONS = """# Decision
## Options
| Option | Kind | What it would do |
|---|---|---|
| Option A — Shift Volume Now | Act | Move share toward the most reliable carriers. |
| Option B — Targeted Carve-Outs | Act | Restrict only the weak routes. |
| Option C — Hold Allocations | Wait | Keep contracts unchanged pending an audit. |

## Branches
| Branch | Condition | Action |
|---|---|---|
| Shift | Any carrier is clearly stronger | Option A, toward each such carrier |
- Option A takes priority over Option B.
"""
LOCKED = "Option A — Shift Volume Now. Move share toward the most reliable carriers."
REVIEWED = "Recommendation: shift volume now toward carriers X and Y (Option A). They led in every week."


def flip(key, action, value="failed", change=None, unit="category", baseline="met", **extra):
    return dict(dict(variable_id=key, baseline_value=baseline, unit=unit, alternative_action=action, post_hoc=False,
                     tested_range=[baseline, value], nearest_flip=dict(change=change, value=value),
                     result="flip_found"), **extra)


def steady(key):
    return dict(variable_id=key, unit="category", baseline_value="met", tested_range=["met", "failed"],
                nearest_flip=None, alternative_action=None, post_hoc=False, result="no_flip_in_range")


class Brief(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.write("stage1/stage1_decision.md", OPTIONS)

    def write(self, name, data):
        path = self.root / name
        path.parent.mkdir(exist_ok=True)
        path.write_text(data if isinstance(data, str) else json.dumps(data))

    def render(self, conclusion="Operational Action: Option A\n## Limits\n- Observational only.", **submission):
        self.write("stage5/stage5_conclusion.md", conclusion)
        self.write("stage5/stage5_submission.json", dict(dict(decision_action="option_a"), **submission))
        return brief.format_stage5_executive_brief(self.root)

    def recommended(self, *args, **submission):
        return self.render(*args, **submission).splitlines()[1]


class Recommendation(Brief):
    def test_reviewed_sentence(self):
        # Only the sentence tied to the locked action is shown.
        self.assertEqual(self.recommended(recommendation=REVIEWED), "Shift volume now toward carriers X and Y (Option A).")

    def test_wording_against_the_locked_action_is_not_used(self):
        shift = "Shift volume now toward carriers X and Y"
        for text in ("Option A is not recommended. Keep allocations unchanged.",
                     "Option A should be dropped. Keep allocations unchanged.", "Take Option A off the table.",
                     "Choose Option A last.", "Halt the shift (Option A).", "Volume should stay put (Option A).",
                     shift + " (Option A). Keep allocations unchanged.", shift + " (Option A). Do this later.",
                     shift + " (Option A)?", shift + " (Option A) was rejected.", shift + " is unwise (Option A).",
                     shift + " — a poor idea (Option A).", shift + " - a poor idea (Option A).", shift + " only after the audit (Option A).",
                     shift + " unless the audit disagrees (Option A).", shift + " (Option A). Consider option b.",
                     "Shift volume now away from carriers X and Y (Option A).", "Shift volume now to no carrier (Option A).",
                     "Shift volume now (Option A).", "Shift staff now toward carriers X and Y (Option A).", shift + "."):
            with self.subTest(text=text):
                self.assertEqual(self.recommended(recommendation=text), LOCKED)
        # Later wording that nothing ties to the action is checked but not shown.
        self.assertEqual(self.recommended(recommendation=shift + " (Option A). The status quo is preferable."),
                         shift + " (Option A).")

    def test_qualifier_in_the_locked_name_is_kept(self):
        for text in ("Shift volume toward carriers X and Y after a one-year moratorium (Option A).",
                     "Shift volume toward carriers X and Y (Option A).",
                     "Shift volume later toward carriers X and Y (Option A).",
                     "Shift volume now toward carriers X and Y after a one-year moratorium (Option A).",
                     "Shift volume now toward carriers X and Y following the audit (Option A).",
                     "Shift volume now toward carriers X and Y in 2028 (Option A).",
                     "Shift volume now toward carriers X and Y in two years (Option A).",
                     "Shift volume now toward carriers X and Y (Option A). Begin after a one-year moratorium."):
            with self.subTest(text=text):
                self.assertEqual(self.recommended(recommendation=text), LOCKED)
        # A scope qualifier counts as much as timing.
        self.write("stage1/stage1_decision.md", "## Options\n- Option A — Restrict Weak Routes Only: Leave the rest alone.")
        for text, expected in (("Restrict weak routes at both hubs (Option A).",
                                "Option A — Restrict Weak Routes Only. Leave the rest alone."),
                               ("Restrict weak routes only at both hubs (Option A).",
                                "Restrict weak routes only at both hubs (Option A).")):
            self.assertEqual(self.recommended(recommendation=text), expected)

    def test_locked_name_may_contain_a_restricting_verb(self):
        self.write("stage1/stage1_decision.md", "## Options\n- Stop pilot: End it.\n- Expand: Open two sites.")
        for text, expected in (("Stop pilot at both sites.", "Stop pilot at both sites."),
                               ("Stop pilot at no site.", "Stop pilot. End it."),
                               ("Stop pilot looks premature.", "Stop pilot. End it.")):
            self.assertEqual(self.recommended("Operational Action: Stop pilot", decision_action="stop_pilot",
                                              recommendation=text), expected)

    def test_unknown_locked_wording_keeps_the_label(self):
        self.write("stage1/stage1_decision.md", "Choose.")
        self.assertEqual(self.recommended(recommendation=REVIEWED), "Option A.")

    def test_locked_option_without_a_new_field(self):
        self.assertEqual(self.recommended(), LOCKED)
        self.assertEqual(self.recommended(decision_action="SHIFT_NOW_OPTION_A"), LOCKED)
        for body in ("## Options\n- **Option A — Shift Volume Now:** Move share toward the most reliable carriers.",
                     "## Options\n- Option A: Shift Volume Now",
                     "## Frame\n- **Option A — Shift Volume Now**"):
            self.write("stage1/stage1_decision.md", body)
            self.assertIn("Shift Volume Now", self.recommended())

    def test_text_about_another_action_is_not_used(self):
        for text in ("Choose carve-outs (Option B).", "Prefer Option A over Option B.", "Do not take Option A.",
                     "We advise against Option A.", "Wait for the audit.", "", 5, ["Option A"]):
            with self.subTest(text=text):
                self.assertEqual(self.recommended(recommendation=text), LOCKED)

    def test_ambiguous_or_missing_locked_text_keeps_the_label(self):
        for body in ("Choose.", OPTIONS.replace("Option B — Targeted", "Option A — Targeted"),
                     "## Rule\n| Option A | applies when a carrier leads |"):
            self.write("stage1/stage1_decision.md", body)
            self.assertEqual(self.recommended(), "Option A.")

    def test_actions_without_option_letters(self):
        self.write("stage1/stage1_decision.md", "## Options\n- Expand: Open two sites.\n- Hold steady: Open none.")
        self.write("stage3/plausible_ranges.json", dict(rule=dict(otherwise="hold_steady", branches=[dict(action="expand")])))
        line = "Operational Action: Expand"
        self.assertEqual(self.recommended(line, decision_action="expand"), "Expand. Open two sites.")
        for text, expected in (("Expand to both sites this spring.", "Expand to both sites this spring."),
                               ("Expand later but hold steady now.", "Expand. Open two sites."),
                               ("Expansion is attractive.", "Expand. Open two sites.")):
            self.assertEqual(self.recommended(line, decision_action="expand", recommendation=text), expected)

    def test_described_action_is_unchanged(self):
        described = "Operational Action: Option A — Move share to X.\nUnproven: cause."
        self.assertEqual(self.recommended(described, recommendation=REVIEWED), "Option A — Move share to X.")


class Fragility(Brief):
    ROWS = [flip("evidence_available", "option_c"), flip("shift_found", "option_b"), steady("carve_found")]
    STATED = ("Operational Action: Option A\n## Limits\n- Observational only.\n"
              "- The fragility check found flips. If usable evidence had been missing, it would choose Option C. "
              "If no carrier were clearly stronger, it would choose Option B. "
              "If no route were clearly weak, it would still choose Option A.\n- It gives no likelihood.")

    ROUTE = ("Operational Action: Option A\n## Limits\n- Fragility: noted. "
             "If no {}route were clearly weak, it would choose Option B.")

    def record(self, *rows, **extra):
        self.write("stage5/fragility.json", dict(dict(baseline_action="option_a", withdrawn=[], results=list(rows)), **extra))
        basis = dict(evidence_available="Whether inputs are established", shift_found="Whether any carrier is clearly stronger",
                     carve_found="Whether any route is clearly weak")
        self.write("stage3/plausible_ranges.json", dict(ranges=[
            dict(id=r["variable_id"], basis=basis.get(r["variable_id"], "Correction")) for r in rows]))

    def lines(self, *args):
        return self.render(*args).split("untouched\n")[1].split("\n\n")[0].splitlines()[1:]

    def test_shared_wording_appears_once(self):
        self.record(*self.ROWS)
        self.assertEqual(self.lines(), [
            "If evidence available were failed instead of met, the rule would select Option C. "
            "If shift found were failed instead of met, the rule would select Option B. These are evidence limits.",
            "No action change for carve found within the tested range."])

    def test_findings_in_reviewed_limits_are_not_repeated(self):
        self.record(*self.ROWS)
        text = self.render(self.STATED)
        self.assertEqual(self.lines(self.STATED), [])
        # Every reviewed limit stays, word for word.
        for item in self.STATED.split("## Limits\n- ")[1].split("\n- "):
            self.assertEqual(text.count(item), 1)

    def test_unstated_findings_stay(self):
        self.record(*self.ROWS)
        wrong = "If shift found were failed instead of met, the rule would select Option B. This is an evidence limit."
        for old, new in (("it would choose Option B", "the result would differ"),
                         ("clearly stronger, it would choose Option B", "clearly stronger, it would choose Option C"),
                         ("If no carrier were clearly stronger, it would", "In another case it would")):
            with self.subTest(new=new):
                self.assertEqual(self.lines(self.STATED.replace(old, new)), [wrong])
        for old, new in (("If no carrier were", "If a carrier were"), ("If no carrier were", "If no carrier were not"),
                         ("clearly stronger, it", "clearly stronger on Mondays, it"),
                         ("clearly stronger, it would", "clearly stronger, it would not"),
                         ("clearly stronger, it would", "clearly stronger, it would still"),
                         ("choose Option B.", "choose Option B. If no carrier were clearly stronger, it would choose Option C.")):
            with self.subTest(new=new):
                self.assertEqual(self.lines(self.STATED.replace(old, new, 1)), [wrong])
        self.assertEqual(len(self.lines(self.STATED.replace("evidence had been missing", "evidence had been late"))), 1)
        self.assertEqual(self.lines(self.STATED.replace("it would still choose Option A", "it would choose Option C")),
                         ["No action change for carve found within the tested range."])
        # A limit outside the fragility statement never counts.
        self.assertEqual(len(self.lines(self.STATED.replace("The fragility check found flips. ", ""))), 2)

    def test_changed_category_must_match(self):
        self.record(*(dict(row, tested_range=["met", "failed", "unknown"]) for row in self.ROWS))
        self.assertEqual(len(self.lines(self.STATED)), 2)  # The sentences cover only one of two alternatives.
        stated = "Operational Action: Option A\n## Limits\n- Fragility: see below. If region were {}, the rule would select Option C."
        self.record(flip("region", "option_c", "south", baseline="north"))
        for value in ("south", "south instead of north"):
            self.assertEqual(self.lines(stated.format(value)), [])
        for value in ("east", "not south", "south or east", "missing"):
            self.assertEqual(len(self.lines(stated.format(value))), 1, value)

    def test_sentence_that_fits_two_inputs_hides_neither(self):
        self.record(flip("north_found", "option_b"), flip("south_found", "option_b"))
        self.write("stage3/plausible_ranges.json", dict(ranges=[
            dict(id=k + "_found", basis="Whether any route is clearly weak") for k in ("north", "south")]))
        line, = self.lines(self.ROUTE.format(""))
        self.assertIn("If north found were failed", line)
        self.assertIn("If south found were failed", line)

    def test_qualifier_in_the_basis_must_be_stated(self):
        def bases(*names):
            self.record(*(flip(k + "_found", "option_b") for k in names))
            self.write("stage3/plausible_ranges.json", dict(ranges=[
                dict(id=k + "_found", basis=f"Whether any {k}ern route is clearly weak") for k in names]))

        # One finding, so only the missing qualifier keeps the generated line.
        bases("north")
        self.assertEqual(self.lines(self.ROUTE.format("northern ")), [])
        for other in ("", "southern ", "northern regional "):
            with self.subTest(other=other):
                line, = self.lines(self.ROUTE.format(other))
                self.assertIn("If north found were failed", line)
        bases("north", "south")
        line, = self.lines(self.ROUTE.format("northern "))
        self.assertNotIn("north", line)
        self.assertIn("If south found were failed", line)
        # A narrower sentence does not state a broader finding either.
        self.record(flip("carve_found", "option_b"))
        self.assertEqual(self.lines(self.ROUTE.format("")), [])
        self.assertEqual(len(self.lines(self.ROUTE.format("northern "))), 1)

    def test_direction_and_whole_range_must_match(self):
        stated = "Operational Action: Option A\n## Limits\n- Fragility is high. {}"
        right = ("A rate lower by 0.2 points would select Option C.", "Lowering the rate by 0.2 would select Option C.",
                 "If the rate were lower by 0.2 percentage points, the rule would select Option C.")
        wrong = ("A rate higher by 0.2 points would select Option C.", "A rate lower by 0.2 points would not select Option C.",
                 "Raising the rate by 0.2 would select Option C.", "A rate of 0.2 would select Option C.",
                 "A rate lower by 0.2% would select Option C.", "A peer rate lower by 0.2 points would select Option C.",
                 "A rate lower by 0.2 points would select Option B.", "It is false that a rate lower by 0.2 points would select Option C.",
                 "A rate lower by 0.2 points would select Option C only in winter.")
        self.record(flip("rate", "option_c", "79.9", "-0.2", "percentage_points", "80.1"))
        for text in right:
            self.assertEqual(self.lines(stated.format(text)), [], text)
        for text in wrong:
            self.assertEqual(len(self.lines(stated.format(text))), 1, text)
        self.record(flip("rate", "option_c", "80.3", "0.2", "percentage_points", "80.1"))
        self.assertEqual(self.lines(stated.format(wrong[0])), [])
        self.assertEqual(len(self.lines(stated.format(right[0]))), 1)
        # One stated point never replaces a finding about the whole range.
        self.record(dict(steady("rate"), unit="percentage_points", tested_range=["-1", "1"]))
        self.assertEqual(len(self.lines(stated.format("A rate lower by 0.2 points would still select Option A."))), 1)

    def test_numbers_and_post_hoc_must_match(self):
        row = flip("rate", "option_c", "79.9", "-0.2", "percentage_points", "80.1")
        stated = ("Operational Action: Option A\n## Limits\n- Fragility is high. "
                  "A rate lower by {} points would select Option C.")
        self.record(row)
        self.assertEqual(self.lines(stated.format("0.2")), [])
        for other in ("0.21", "10.2", "0.3", "some"):
            self.assertEqual(self.lines(stated.format(other)), [
                "Smallest tested change of -0.2 percentage points for rate (to 79.9) would select Option C. "
                "This is an evidence limit."])
        self.record(dict(row, post_hoc=True), withdrawn=[dict(id="rate")])
        lines = self.lines(stated.format("0.2"))
        self.assertIn("Post hoc revision", lines[0])
        self.assertTrue(lines[1].startswith("Post hoc. Smallest tested change of -0.2"))

    def test_pair_names_another_single_action(self):
        row = dict(pair=["rate", "volume"], units=dict(rate="percentage_points", volume="count"), post_hoc=False,
                   result="flip_found", full_grid=True, alternative_action="option_c",
                   nearest_flip=dict(changes=dict(rate="-0.4", volume="-4"), values=dict(rate="79.9", volume="99")),
                   each_alone=dict(rate="option_b", volume="option_a"))
        rate, volume = (dict(steady(k), unit="count") for k in ("rate", "volume"))
        self.record(rate, volume, combined=dict(withdrawn=[], results=[row]))
        line = self.lines()[-1]
        self.assertIn("The change to rate alone would select Option B instead.", line)
        self.assertNotIn("Neither", line)
        row["each_alone"]["rate"] = "option_a"
        self.record(rate, volume, combined=dict(withdrawn=[], results=[row]))
        self.assertIn("Neither change does so alone.", self.lines()[-1])
        joint = ("Operational Action: Option A\n## Limits\n- Fragility is joint. Lowering rate by 0.4 and "
                 "volume by {} would select Option C.")
        self.assertFalse([x for x in self.lines(joint.format(4)) if "together" in x])
        self.assertTrue([x for x in self.lines(joint.format(5)) if "together" in x])
        for old, new in (("Lowering", "Raising"), ("0.4 and volume by 4", "4 and volume by 0.4"),
                         ("and volume", "and raising volume")):
            self.assertTrue([x for x in self.lines(joint.format(4).replace(old, new)) if "together" in x], new)
        # The generated line also reports a change that matters alone, which the reviewed sentence omits.
        row["each_alone"]["rate"] = "option_b"
        self.record(rate, volume, combined=dict(withdrawn=[], results=[row]))
        self.assertIn("alone would select Option B instead.", self.lines(joint.format(4))[-1])

    def test_gap_lines(self):
        row = dict(condition="own_rate > 1.1 * peer_rate", input="own_rate", compare_to="peer_rate", met=True,
                   unit="percentage_points", input_value="86.63525613", limit_value="86.02", gap="0.61525613",
                   action_at_limit="option_b", action_past_limit="option_c", post_hoc=False)
        for change, expected in (
                ({}, "Own rate (86.64) is 0.6153 percentage points above 1.1 times peer rate (86.02). "
                     "Crossing that limit would select Option C."),
                (dict(action_past_limit="option_a"), "A tie would select Option B."),
                (dict(action_past_limit="option_a", action_at_limit="option_a"), "would not change the action."),
                (dict(post_hoc=True), "Post hoc. Own rate"),
                (dict(gap="0", unit="count", input_value="123456", limit_value="123456"),
                 "Own rate (123,456) equals 1.1 times peer rate (123,456).")):
            self.record(comparisons=[dict(row, **change)])
            lines = self.lines()
            self.assertEqual(lines[0], "No changes were tested. Only the current gap is shown.")
            self.assertIn(expected, lines[1])
        # Reviewed prose never replaces the exact gap.
        self.record(comparisons=[row])
        self.assertIn("0.6153 percentage points above", self.lines(
            "Operational Action: Option A\n## Limits\n- Fragility: own rate 0.6153 above peer rate would select Option C.")[-1])
        self.record(comparisons=[], reason="input_missing")
        self.assertEqual(self.lines(), ["Fragility could not be assessed. Input missing."])


if __name__ == "__main__":
    unittest.main()
