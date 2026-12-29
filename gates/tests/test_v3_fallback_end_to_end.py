"""The priority condition survives execution, critique, sign-off and publication."""
import json
import unittest
from pathlib import Path

from gates import published_output as pub, review_identity
from gates.adversarial import INVARIANTS
from gates.harness.files import read
from gates.tests import pdf_renderer
from gates.tests.test_hardened_harness import SyntheticRun, PYTHON, R
from gates.tests.test_v3_fragility import fixture

REASON = "The site roster was not certified complete."
HOLD = "Preserve staffing floors."
LIMIT = "The analyst balance check was not recorded."
TRACE = dict(action="hold", applied_branch=0, rejected_alternative="expand",
             decisive_inputs=["roster_status"], reason=REASON)


class Publication(SyntheticRun, unittest.TestCase):
    def design(self):
        subjects = super().design()
        d = fixture()["declaration"]
        rule = d["rule"]
        rule["otherwise"] = "hold"
        rule["inputs"]["roster_status"] = dict(unit="category", pointer="/roster_status")
        rule["branches"].insert(0, dict(action="hold", when=[
            dict(input="roster_status", operator="!=", threshold="met")]))
        d["ranges"].append(dict(id="roster_status", kind="category", alternatives=["met"], unit="category",
                                source_ref="Roster", basis="Certified roster", constraints=[]))
        subjects[-1].write_text(json.dumps(d))
        subjects[1].write_text(json.dumps([dict(id="edge", inputs=[1], expected=self.live)]))
        with subjects[0].open("a") as stream:
            stream.write("\nUse roster_status as certification evidence. Hold unless met.")
        coverage = {k: dict(not_applicable="Outside the design.") for k in INVARIANTS}
        coverage["failed_applies_when"] = dict(fixtures=["edge"])
        subjects[-2].write_text(json.dumps(dict(schema_version=1, status="declared", classes=coverage)))
        subjects.insert(-1, Path(self.cli("sensitivity").strip()))
        return subjects

    def exercise(self, control):
        self.root = self.home/"publisher"
        self.note.write_text("Require 95% in June 2026. Require 80%.")
        self.cli("init", "--brief", self.note, "--db", self.home/"db", "--case-id", "pdf",
                 *(["--simulation"] if control else []))
        self.put("stage1/stage1_decision.md", "Consider waiting. Required field: id\n## Holds\n- " + HOLD)
        self.live = (dict(rate=85, roster_status="met", balance_check="not_recorded", action="expand")
                     if control else dict(rate=85, roster_status="failed", action="hold"))
        live = json.dumps(self.live)
        py = PYTHON.replace('{"answer":1}', live)
        r = R.replace('{"answer":1}', live).replace('[{"id":"edge","answer":1}]', '{"edge":'+live+'}')
        self.tracks(py, r)
        for t in "ab":
            self.put(f"stage4/track_{t}_result.json", live)
        if not control:
            for both, code in ((False, "live parity"), (True, "FRAG_ACTION_MISMATCH Stage 4 action")):
                with self.fork_run():
                    for t in ("ab" if both else "a"):
                        self.put(f"stage4/track_{t}_result.json", dict(self.live, action="expand"))
                    self.put("stage4/run_track_a.py", py.replace("hold", "expand", 1))
                    if both:
                        self.put("stage4/track_b.R", r.replace("hold", "expand", 1))
                    failure = self.gate(4, 1)["stage4"]
                    self.assertEqual(failure["provenance"]["verdict"], "PASS")
                    self.assertIn(code, failure["parity"]["detail"])
        self.close(4)
        report = read(Path(self.cli("fragility").strip()))
        self.assertEqual(report["baseline_action"], self.live["action"])
        if not control:
            rate, status = report["results"]
            self.assertEqual(rate["result"], "no_flip_in_range")
            self.assertEqual(status["alternative_action"], "expand")
        body = f"Operational Action: {self.live['action'].title()}\n{HOLD}\n" + (LIMIT if control else REASON)
        body += "\nObservational only."
        data = dict(decision_action=self.live["action"])
        if not control:
            data["decision_trace"] = TRACE
        self.put("stage5/stage5_conclusion.md", body)
        self.put("stage5/stage5_submission.json", data)
        self.cli("holds")
        if not control:
            for code, new_body, submission in (
                    ("FRAG_ACTION_MISMATCH", body, dict(data, decision_action="expand")),
                    ("FALLBACK_ACTION_LINE", body.replace("Hold", "Expand"), data),
                    ("FALLBACK_TRACE_REQUIRED", body, dict(decision_action="hold")),
                    ("FALLBACK_TRACE_MISMATCH", body, dict(data, decision_trace=dict(TRACE, applied_branch=1))),
                    ("FALLBACK_TRACE_MISMATCH", body, dict(data, decision_trace=dict(TRACE, rejected_alternative="hold")))):
                with self.fork_run():
                    self.put("stage5/stage5_conclusion.md", new_body)
                    self.put("stage5/stage5_submission.json", submission)
                    if code == "FALLBACK_TRACE_REQUIRED":
                        self.assertIn(code, self.cli("holds"))
                    self.review(review_identity.subjects(self.root, 5), stage=5)
                    self.assertIn(code, str(self.gate(5, 1)))
        self.review(review_identity.subjects(self.root, 5), stage=5)
        self.close(5)
        lock = read(self.root/"stage5/lock.json")
        self.assertIn("signoff", lock)
        pdf, out = self.home/"published.pdf", self.home/"receipts"
        text = pdf_renderer.publish(self.root, pdf)
        self.assertIn(LIMIT if control else REASON, pub.extract(pdf.read_bytes(), None))
        self.assertEqual(read(pub.check(self.root, pdf, out))["verdict"], "PASS")
        changes = ([("PUB_MODE_MISSING", text.replace("SIMULATION", ""))] if control else [
            ("PUB_ACTION_MISMATCH", text.replace("Hold", "Expand")),
            ("PUB_ACTION_MISMATCH", text + "\nOperational Action: Expand"),
            ("PUB_HOLD_MISSING", text.replace(HOLD, "")),
            ("PUB_REASON_MISSING", text.replace(REASON, ""))])
        for code, planted in changes:
            pdf.write_bytes(pdf_renderer.render(planted))
            self.assertEqual(read(pub.check(self.root, pdf, out))["signals"], [code])
        pdf.write_bytes(b"")
        self.assertEqual(read(pub.check(self.root, pdf, out))["verdict"], "TOOL_ERROR")
        for a, b in ((self.root/"input/brief.md", out), (pdf, self.root)):
            with self.assertRaisesRegex(ValueError, "outside run"):
                pub.check(self.root, a, b)
        self.put("stage5/stage5_conclusion_v2.md", "Operational Action: Expand")
        self.assertEqual(read(pub.check(self.root, pdf, out))["signals"], ["PUB_NOT_LOCKED"])

    def test_partial_condition_fixture(self):
        self.root = self.home/"partial"
        self.note.write_text("Require 95% in June 2026. Require 80%.")
        self.cli("init", "--brief", self.note, "--db", self.home/"db", "--case-id", "partial")
        self.put("stage1/stage1_decision.md", "Consider waiting. Required field: id")
        self.live = dict(rate=85, roster_status="failed", action="hold")
        subjects = self.design()
        rows = read(subjects[1])
        rows.append(dict(id="partial", inputs=[2], expected=dict(rate=85, action="hold")))
        subjects[1].write_text(json.dumps(rows))
        subjects[-2] = Path(self.cli("sensitivity").strip())
        self.review(subjects)
        self.assertEqual(self.gate(3)["verdict"], "PASS")

    def test_hidden_action_labels(self):
        valid = "Operational Action: Hold\n\n"
        for extra in ("Operational Ac-\ntion: Expand", "word-\nOperational Action: Expand",
                      "Operational Action: Ex-\npand", "word-\nOper-\national Action: Expand"):
            self.assertEqual(pub.compare(valid + extra, {"mode": "REAL"}, {"decision_action": "hold"},
                                         [], {}), ["PUB_ACTION_MISMATCH"], extra)

    def test_action_layout(self):
        paragraph = "The evidence supports the current\nstaffing level."
        for following, expected in (("Rationale\nDetails", []), ("• Preserve staffing floors.", []),
                                    ("\n" + paragraph, []), ("The current\nstaffing levels.", ["PUB_ACTION_MISMATCH"]),
                                    ("Steady", ["PUB_ACTION_MISMATCH"])):
            errors = pub.compare("Operational Action: Hold\n" + following, {"mode": "REAL"},
                                 {"decision_action": "hold"}, [], {"otherwise": "hold_steady"})
            self.assertEqual(errors, expected, following)
        self.assertFalse(pub.compare("Operational Action: Hold\n" + paragraph, {"mode": "REAL"},
                                     dict(decision_action="hold", decision_trace=dict(reason=paragraph)), [], {}))
        self.assertEqual(pub.compare("Operational Action: Hold steady today", {"mode": "REAL"},
                                     {"decision_action": "hold_steady"}, [], {}), ["PUB_ACTION_MISMATCH"])

    def test_decision_symbols(self):
        for value in ("> +5.2%", "< +5.2%", "> -5.2%", "> +5.2", "> +5,2%"):
            errors = pub.compare("Operational Action: Expand if\nvacancy " + value, {"mode": "REAL"},
                                 {"decision": "Expand if vacancy > +5.2%"}, [], {})
            self.assertEqual(errors, [] if value == "> +5.2%" else ["PUB_ACTION_MISMATCH"], value)
        self.assertFalse(pub.compare("Operational Action: Hold steady", {"mode": "REAL"},
                                     {"decision_action": "hold_steady"}, [], {}))

    def test_line_normalization(self):
        for text in ("Operational Action: Hold steady", "Operational Action: Hold steady today"):
            self.assertEqual(list(pub.f.action_lines(text, {"hold", "hold_steady"})), ["hold_steady"])
        self.assertFalse(pub.compare("Operational Action: Ex-\npand", {"mode": "REAL"},
                                     {"decision_action": "expand"}, [], {}))
        self.assertEqual(pub.normalize("Staﬃng   re-\nstriction"), "staffing restriction")

    def test_wrapped_decision(self):
        decision = "Keep current staffing levels until the site roster is certified"
        wrapped = "Keep current staffing\nlevels until the site roster\nis certified"
        lock = {"mode": "REAL"}
        for value in (wrapped, "\n" + wrapped, wrapped + " for all sites", "Do not " + wrapped,
                      wrapped.replace("current", "reduced"), wrapped + "\nfor all sites",
                      wrapped + "\nFor All Sites"):
            text = "Operational Action: " + value
            extracted = pub.extract(pdf_renderer.render(text), None)
            expected = [] if value.strip() == wrapped else ["PUB_ACTION_MISMATCH"]
            self.assertEqual(pub.compare(extracted, lock, {"decision": decision}, [], {}), expected, value)
        for value in ("Hold steady", "Hold\nsteady", "Do not hold"):
            self.assertEqual(pub.compare("Operational Action: " + value, lock, {"decision_action": "hold"},
                                         [], {"otherwise": "hold_steady"}), ["PUB_ACTION_MISMATCH"])
        self.assertEqual(pub.compare("Operational Action: Hold", lock, {}, [], {}), ["PUB_ACTION_MISMATCH"])

    def test_quote_typography(self):
        source = ("Keep the site's `on-call` team.", "The team's `cross-check` failed.")
        printed = ("Keep the site’s on-\ncall team.", "The team’s cross‐\ncheck failed.")
        for (hold, reason), (quote, why) in ((source, printed), (printed, source)):
            holds = [dict(status="active", source_ref=dict(quote=hold))]
            submission = dict(decision_action="hold", decision_trace=dict(reason=reason))
            text = f"Operational Action: Hold\n{quote}\n{why}"
            for body, errors in ((text, []), (text.replace("Keep", "Release"), ["PUB_HOLD_MISSING"]),
                                 (text.replace("failed", "passed"), ["PUB_REASON_MISSING"])):
                self.assertEqual(pub.compare(body, {"mode": "REAL"}, submission, holds, {}), errors)

    def test_real(self):
        self.exercise(False)

    def test_simulated_control(self):
        self.exercise(True)
