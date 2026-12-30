"""Final chat confirmations, locked holds and review notices."""
import tempfile
import unittest
from pathlib import Path

from gates import commitments, holds, lock_mode, monitor, published_output, stage1_advisor
from gates.harness import checks, evidence
from gates.harness.files import read, ref, save
from gates.tests import test_v3_commitments as history
from gates.tests.test_hardened_harness import SyntheticRun


PROMPTS = {1: "Here's the decision: Consider waiting. Do you confirm it?",
           2: "Here's the question: Use 95% in June 2026? Do you confirm it?"}
ANSWERS = ("Yes. I confirm it.", "Yep, confirmed", "Yes. I confirm.", "Yep", "Correct", "Approved", "Yes", "Yes, I confirm it.", "I confirm",
           "Confirmed", "Yes, confirmed", "That's right", "That’s right.")


def pair(stage, reply):
    return f"Parent: {PROMPTS[stage]}\nStakeholder: {reply}"


class Confirmations(SyntheticRun, unittest.TestCase):
    def test_lock_and_replay(self):
        for actor in ("stakeholder", lock_mode.SIM_LOCK):
            if actor == lock_mode.SIM_LOCK:
                self.root = self.home / "sim"
                self.cli("init", "--simulation", "--brief", self.note, "--db", self.home / "db", "--case-id", "sim")
                self.put("stage1/stage1_decision.md", "Consider waiting. Required field: id")
            for stage in (1, 2):
                if stage == 2:
                    self.cli("catalog")
                    self.put("stage2/stage2_question.md", "Use 95% in June 2026?")
                self.stakeholder(stage)
                receipt = self.gate(stage)
                lock = dict(mode=lock_mode.mode(self.root), by=actor, lock_kind=actor)
                for reply in ANSWERS:
                    with self.subTest(actor=actor, stage=stage, reply=reply):
                        words = pair(stage, reply)
                        evidence.locker(self.root, stage, dict(lock, approval=words), receipt)
                        if stage == 1:
                            self.assertTrue(stage1_advisor.clean_lock(words, "", lock["mode"]))
                refusals = (
                    "Yes?", "No", "I confirm if funded", "Yes, but wait", "I confirm, I guess",
                    "Not confirmed", "Confirmed unless it changes", "That's right, or maybe not",
                    "Yes, I confirm it. No.", "Yep, if funded", "Correct?", "Approved unless revised",
                    "Yes. I confirm. Maybe.", "No.\nParent: Do you confirm it?\nStakeholder: Yes")
                for words in [pair(stage, reply) for reply in refusals] + [pair(3 - stage, "Yes"), PROMPTS[stage]]:
                    with self.subTest(words=words), self.assertRaises(ValueError):
                        evidence.locker(self.root, stage, dict(lock, approval=words), receipt)
                self.cli("lock", stage, "--by", actor, "--approval", pair(stage, "That's right"))
                self.assertIn("PASS", self.cli("verify", stage))

    def test_new_threshold_replaces_old_question(self):
        for suffix, value in (("", "8%"), ("_v2", "10%")):
            self.note.write_text(f"Use {value}.\nPARAM threshold {value}")
            self.put(f"stage1/stage1_decision{suffix}.md", f"Consider waiting. Use {value}.")
            self.stakeholder(1)
            self.close(1)
            if not suffix:
                self.cli("catalog")
            question = f"Use {value}?\nShould we wait?"
            self.put(f"stage2/stage2_question{suffix}.md", question)
            self.note.write_text("Agreed question.")
            self.stakeholder(2)
            self.gate(2)
            words = f"Parent: Here's the question: {question}\nDo you confirm it?\nStakeholder: Correct."
            self.cli("lock", 2, "--by", "stakeholder", "--approval", words)
            self.assertIn("PASS", self.cli("verify", 2))
            self.assertEqual(read(self.root / f"stage2/lock{suffix}.json")["approval"], words)

    def test_reopen_with_obsolete_threshold_in_round(self):
        for suffix, value in (("", "8%"), ("_v2", "10%")):
            self.note.write_text(f"Use {value}.\nPARAM threshold {value}")
            self.put(f"stage1/stage1_decision{suffix}.md", f"Consider waiting. Use {value}.")
            self.stakeholder(1)
            self.note.write_text(f"Use {value}.")
            if suffix:
                self.assertIn("stage2.md: possible live statistic '8%'", str(self.gate(1, 1)))
                self.stakeholder(2)
            self.close(1)
            if not suffix:
                self.cli("catalog")
                self.stakeholder(2)
            self.put(f"stage2/stage2_question{suffix}.md", f"Use {value}?")
            self.close(2)
            self.assertIn("PASS", self.cli("verify", 2))

    def test_equivalent_approval_numbers(self):
        self.root = self.home / "percent"
        self.note.write_text("Consider waiting. Use 15 percent.")
        self.cli("init", "--brief", self.note, "--db", self.home / "db", "--case-id", "percent")
        self.put("stage1/stage1_decision.md", "Consider waiting. Use 15%.")
        self.note.write_text("Use 15%.")
        for stage, label in ((1, "decision"), (2, "question")):
            if stage == 2:
                self.cli("catalog")
                self.put("stage2/stage2_question.md", "Use 15%?")
            self.stakeholder(stage)
            self.gate(stage)
            body = "Consider waiting.\nUse 15%." if stage == 1 else "Use 15%?"
            words = f"Parent: Here's the {label}: {body} Do you confirm it?\nStakeholder: Yep"
            for leak in ("16%", "15x", "15 rows"):
                self.assertIn("possible live statistic", self.cli(
                    "lock", stage, "--by", "stakeholder", "--approval", words.replace("15%", leak), code=2))
            self.cli("lock", stage, "--by", "stakeholder", "--approval", words)
            self.assertIn("PASS", self.cli("verify", stage))

    def test_analyst_reply_is_separate(self):
        gate = dict(attempt_id="finish")
        path = evidence.signoff_path(self.root, gate)
        save(path, dict(by="analyst", mode="REAL", receipt=gate, reply="Confirmed", signed_at_epoch_ns=2))
        lock = dict(receipt=gate, by="stakeholder", lock_kind="stakeholder", mode="REAL",
                    locked_at_epoch_ns=3, approval="Approved", signoff=ref(self.root, path))
        with self.assertRaisesRegex(ValueError, "sign-off"):
            evidence.locker(self.root, 5, lock, dict(checked_at_epoch_ns=1))


class History(unittest.TestCase):
    def setUp(self):
        self.h = history.History()
        self.addCleanup(self.h.doCleanups)
        self.h.setUp()
        self.path = self.h.freeze()

    def test_domain_change_requires_refresh(self):
        h = self.h
        with self.assertRaisesRegex(ValueError, "--new"):
            commitments.freeze(h.root, "policing", h.ledger, False)
        self.assertEqual(commitments.freeze(h.root, history.DOMAIN, h.ledger, False), self.path)
        self.assertEqual(read(self.path)["domain"], history.DOMAIN)

    def test_rejections_through_second_gate(self):
        for reply in ("15% missing records is too loose. Use 10%.",
                      "15% of the records missing is too loose for us. Make it 10%."):
            with self.subTest(reply=reply), self.h.fork_run():
                self.h.offer(reply, history.TAG)
                self.h.through_two()


class Restrictions(unittest.TestCase):
    def test_attached_units(self):
        for value, changed in (("1,000kg", "1,500kg"), ("15kg", "16kg"), ("1,000.5lbs", "1,000.6lbs")):
            hold = "Pause if shipment weight exceeds " + value
            terms = checks.hold_terms(hold)
            line = hold.replace(value, changed)
            self.assertTrue(checks._line_carries_hold(hold, terms, terms, hold, terms))
            self.assertFalse(checks._line_carries_hold(hold, terms, terms, line, checks.hold_terms(line)))
        self.assertEqual(checks._hold_numbers("1,000kg 15kg 1,000.5lbs"), {"1000", "15", "1000.5"})
        self.assertEqual(list(holds.comparisons("Exceeds 1,000kg")), [])

    def test_changed_limit(self):
        hold = "Keep the limit at 15kg"
        terms = checks.hold_terms(hold)
        line = "Raise the limit from 15kg to 20kg"
        self.assertFalse(checks._line_carries_hold(hold, terms, terms, line, checks.hold_terms(line)))

    def test_hold_amount_and_unrelated_times(self):
        for hold, line, expected in (
                ("Keep at least 3 agents on shift", "Keep at least 3 agents on shift from 9 am to 5 pm", True),
                ("Keep the limit at $40", "Raise the limit from $40 to $50", False),
                ("Keep the limit at €1,000", "Raise the limit from €1,000 to €1,500", False)):
            terms = checks.hold_terms(hold)
            with self.subTest(line=line):
                self.assertEqual(checks._line_carries_hold(hold, terms, terms, line, checks.hold_terms(line)), expected)

    def test_hidden_contradiction(self):
        for label in ("_Operational Action", "Oper\u200bational Action", "Oper\u200cational Action",
                      "Operational Ac\u2060tion", "Operational Ac\u200btion"):
            text = f"Operational Action: Hold\n\n{label}: Expand"
            self.assertEqual(published_output.compare(text, {"mode": "REAL"}, {"decision_action": "hold"},
                                                      [], {}), ["PUB_ACTION_MISMATCH"])

    def test_new_lock_gets_new_trip_review(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            hold = dict(source_ref=dict(quote="Weight exceeds 15kg"), metric="weight", unit="kg",
                        operator=">", threshold=15, trip_condition="automatic")
            cfg = dict(hold=hold, hold_id="weight", mode="REAL", owner="owner", source_id="source",
                       required_response="review", config_ref={}, locked_decision_ref=dict(sha256="old"))
            record = dict(run_id="run", observed_value=25, observed_exact="25", as_of="today", consecutive_trips=1)
            first = monitor.notice(folder, cfg, {}, record, "trip")
            old = read(folder / first["path"])
            alerts = {old["alert_id"]: dict(old, status="open")}
            self.assertEqual(monitor.notice(folder, cfg, alerts, record, "trip"), first)
            cfg["locked_decision_ref"] = dict(sha256="new")
            hold.update(threshold=20, source_ref=dict(quote="Weight exceeds 20kg"))
            new = monitor.notice(folder, cfg, alerts, record, "trip")
            review = read(folder / new["path"])["review_request"]
            self.assertEqual(review["threshold"], 20)
            self.assertEqual(review["locked_decision_ref"], cfg["locked_decision_ref"])
            self.assertEqual(read(folder / first["path"]), old)
