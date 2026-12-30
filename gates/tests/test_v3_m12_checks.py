"""Regression checks for publication and Stage 1."""
import unittest

from gates import published_output as pub
from gates.tests import test_v3_commitments


class Publication(unittest.TestCase):
    def check_action(self, text, expected, **submission):
        self.assertEqual(pub.compare(text, {"mode": "REAL"}, submission or {"decision_action": "hold"},
                                     [], {"otherwise": "hold_steady"}), expected, text)

    def test_prefixed_labels(self):
        valid = "Operational Action: Hold"
        for prefix in ("a non-\n", "1. ", "a non\xad\n"):
            self.check_action(prefix + valid, ["PUB_ACTION_MISMATCH"])
            self.check_action(valid + "\n\n" + prefix + "Operational Action: Expand", ["PUB_ACTION_MISMATCH"])
        for label in ("Opera\xad\ntional Action", "Operational Ac\xadtion"):
            self.check_action(valid + "\n\n" + label + ": Expand", ["PUB_ACTION_MISMATCH"])

    def test_longer_action_in_either_reading(self):
        extra = "\nOperational Action: Ho-\nld"
        self.check_action("Operational Action: Hold\nSte-\nady." + extra, ["PUB_ACTION_MISMATCH"])
        self.check_action(extra, [])

    def test_prose_typography(self):
        decision = '**Hold** "reserve" at 5-7%'
        self.check_action("Operational Action: Hold “reserve” at 5–7%.", [], decision=decision)
        self.check_action("Operational Action: Hold “reserve” at 5–7.", ["PUB_ACTION_MISMATCH"], decision=decision)


class StakeholderRejection(unittest.TestCase):
    def setUp(self):
        self.history = test_v3_commitments.History()
        self.addCleanup(self.history.doCleanups)
        self.history.setUp()
        self.history.freeze()

    def test_rejected_missing_limit(self):
        h = self.history
        for reply in ("15% of records missing is too loose.", "No, 15% of rows missing is too strict."):
            with self.subTest(reply=reply), h.fork_run():
                h.offer(reply + " Use 10%.", test_v3_commitments.TAG)
                h.gate(1)

    def test_live_statistics(self):
        h = self.history
        for reply in ("15% of records missing.", "We observed 15% of rows missing is too loose.",
                      "54.3% of records missing is too loose.",
                      "15% of records missing is too loose. That is the observed rate.",
                      "15% of records missing is too loose. We observed 15%.",
                      "15% of records missing is too loose. Found 15 rows."):
            with self.subTest(reply=reply), h.fork_run():
                h.offer(reply + " Use 10%.", test_v3_commitments.TAG)
                self.assertIn("possible live statistic", str(h.gate(1, 1)))
