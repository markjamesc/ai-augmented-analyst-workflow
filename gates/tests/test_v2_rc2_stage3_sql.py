"""Regression: gate 3 rejects a Stage 3 design that declares no standalone stage4/*.sql file."""
import time
import unittest

from gates.tests import test_hardened_harness as harness

MESSAGE = "Stage 3 design must declare a standalone stage4/*.sql file for Track A"


class Stage3DeclaresTrackASql(unittest.TestCase):
    def setUp(self):
        self.h = harness.Harness()
        self.addCleanup(self.h.doCleanups)
        self.h.setUp()

    def design_with(self, text):
        subjects = self.h.design()
        subjects[0] = self.h.put("stage3/stage3_design.md", text)
        time.sleep(.005)
        self.h.review(subjects)
        return subjects

    def test_design_without_stage4_sql_fails_gate_3(self):
        # Mirrors the Austin r1 design, which named only stage4/track_a_sql.py.
        self.design_with("Threshold stage4/track_a_sql.py stage4/track_b.R input/data.sqlite")
        self.assertIn(MESSAGE, str(self.h.gate(3, 1)))

    def test_design_naming_stage4_track_a_query_sql_passes_gate_3(self):
        self.design_with("Threshold stage4/track_a_query.sql stage4/track_a_sql.py stage4/track_b.R")
        self.h.gate(3)


if __name__ == "__main__":
    unittest.main()
