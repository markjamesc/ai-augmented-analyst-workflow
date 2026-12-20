"""D4 ruling (2026-12-14, design owner): G5/G5P recommendation trace when the applied action is the locked rule's fallback.

if_condition_fails may equal action only when action is the decision rule's fallback and alternative_why names the rule branch
that would have produced a different action; otherwise the two must differ. Synthetic projects only."""
from __future__ import annotations

import tempfile
import unittest

from gates import stage_gates as SG
from gates.run import run_gate
from gates.tests import fixture_project as F
from gates.tests import slim_bases as B

OPTIONS = "Claim C2 trace uses locked options"
APPLIES = "Claim C2 applies the locked decision rule"


@unittest.skipUnless(F.r_available(), "Rscript and the R repo (GATES_R_REPO) are needed to build an R-certified project")
class FallbackTrace(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.projects = B.Copies(B.build_through_g4d(cls.tmp.name))

    def run_trace(self, **trace_edit):
        root = self.projects.copy()
        d = F.rj(root, SG.CLAIMS)
        d["claims"][1]["trace"].update(trace_edit)
        F.wj(root, SG.CLAIMS, d)
        rec = run_gate("G5P", root, record=False)
        return rec, B.failed(rec)

    FALLBACK = dict(action="hold", alternative="expand", if_condition_fails="hold", applied_branch="below threshold")

    def test_baseline_non_fallback_passes(self):
        _, failed = self.run_trace()
        self.assertNotIn(OPTIONS, failed)

    def test_fallback_applied_equal_values_with_named_alternative_passes(self):
        _, failed = self.run_trace(alternative_why="The above threshold branch would have produced expand.", **self.FALLBACK)
        self.assertNotIn(OPTIONS, failed)
        self.assertNotIn(APPLIES, failed)

    def test_fallback_applied_equal_values_without_named_alternative_fails(self):
        for why in ("Expanding was not warranted.", "   "):
            with self.subTest(why=why):
                rec, failed = self.run_trace(alternative_why=why, **self.FALLBACK)
                self.assertEqual(rec["result"], "FAIL")
                self.assertIn(OPTIONS, failed)

    def test_fallback_applied_naming_only_its_own_branch_fails(self):
        rec, failed = self.run_trace(alternative_why="The below threshold branch gives hold.", **self.FALLBACK)
        self.assertIn(OPTIONS, failed)

    def test_non_fallback_with_equal_values_still_fails(self):
        rec, failed = self.run_trace(if_condition_fails="expand", alternative_why="The below threshold branch would have produced hold.")
        self.assertEqual(rec["result"], "FAIL")
        self.assertIn(OPTIONS, failed)

    def test_fallback_applied_with_differing_values_still_passes(self):
        # the pre-D4 shape: if_condition_fails differs from action
        rec, failed = self.run_trace(action="hold", alternative="expand", if_condition_fails="expand", applied_branch="below threshold",
                                      alternative_why="Expanding needs the above threshold branch.")
        self.assertNotIn(OPTIONS, failed)


if __name__ == "__main__":
    unittest.main()
