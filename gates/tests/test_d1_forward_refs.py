"""D1 ruling (2026-12-14, design owner): Stage 3 declared forward references.

The R design contract (dd7dc47) makes the locked design name Stage 4 files before they exist (validation_components:
R-A, R-B, harness, configuration, input; receipt_dependencies; replay_outputs). The Stage 3 reference lint accepts a
missing path only when it is one of those declared paths, records it as FORWARD <path>, and G4d FAILs while any declared
forward path is still missing. Every other missing path still FAILs at Stage 3. Synthetic projects only."""
from __future__ import annotations

import os
import shutil
import unittest

from gates import package as PKG
from gates import readiness as RD
from gates.run import run_gate
from gates.tests import fixture_project as F
from gates.tests.slim_bases import Copies, build_through_g4d, tmpdir

LINT = "Reference lint: no stale or dangling operative reference in the dependency closure"
G4D_FWD = "Declared forward references (D1) exist at Stage 4"
DESIGN = "artifacts/stage3_grok_design.json"


def _stage4_forward(r):
    """The declared forward paths a real run cannot have at Stage 3: builder scripts, harness, configuration and replay
    outputs (the input extract is kept when it predates Stage 4 in the synthetic project)."""
    m = F.rj(r, "artifacts/stage3_locked_design.json")["methodology"]
    vc = m["operational"]["validation_components"]
    paths = set()
    for k in ("R-A", "R-B", "harness", "configuration"):
        paths |= set(vc.get(k) or [])
    paths |= set(m.get("replay_outputs") or [])
    return sorted(p for p in paths if os.path.isfile(os.path.join(r, p)))


def _remove(r, paths):
    for p in paths:
        full = os.path.join(r, p)
        os.chmod(full, 0o644)
        os.remove(full)


@unittest.skipUnless(F.r_available(), "Rscript and the R repo (GATES_R_REPO) are needed to build an R-certified project")
class ForwardReferences(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tmpdir("d1fwd-")
        cls.c = Copies(build_through_g4d(cls.tmp))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def lint(self, r):
        hit = [c for c in RD.design_readiness_checks(r, "prelock")["checks"] if c["check"] == LINT]
        self.assertEqual(len(hit), 1)
        return hit[0]

    def test_declared_paths_come_from_the_methodology_fields_only(self):
        r = self.c.copy()
        fwd = PKG.declared_forward(r)
        m = F.rj(r, "artifacts/stage3_locked_design.json")["methodology"]
        want = set(m.get("replay_outputs") or [])
        for v in m["operational"]["validation_components"].values():
            want |= set(v)
        for v in m["receipt_dependencies"].values():
            want |= set(v)
        self.assertEqual(set(fwd), want)
        self.assertNotIn(DESIGN, fwd)

    def test_real_run_shaped_stage3_with_declared_forward_paths_passes(self):
        r = self.c.copy()
        gone = _stage4_forward(r)
        self.assertTrue(gone, "the synthetic locked design names Stage 4 files")
        _remove(r, gone)
        c = self.lint(r)
        self.assertEqual(c["result"], "PASS", c["detail"])
        fl, fw = PKG.lint_full(r)
        self.assertEqual(fl, [])
        for p in gone:
            self.assertIn(PKG.FORWARD_PREFIX + p, fw)
            self.assertIn(PKG.FORWARD_PREFIX + p, c["detail"])

    def test_undeclared_missing_path_still_fails_at_stage3(self):
        r = self.c.copy()
        _remove(r, _stage4_forward(r))
        d = F.rj(r, DESIGN)
        d["method_note"] = "see docs/notes/later_note.md"
        F.wj(r, DESIGN, d)
        c = self.lint(r)
        self.assertEqual(c["result"], "FAIL")
        self.assertIn("names docs/notes/later_note.md", c["detail"])
        fl, fw = PKG.lint_full(r)
        self.assertEqual([x["names"] for x in fl], ["docs/notes/later_note.md"])
        self.assertTrue(fw)

    def test_stage3_package_unchanged_when_forward_paths_appear(self):
        r = self.c.copy()
        gone = _stage4_forward(r)
        saved = {p: open(os.path.join(r, p), "rb").read() for p in gone}
        _remove(r, gone)
        before = PKG._comparable(PKG.build_manifest(r))
        for p, b in saved.items():
            with open(os.path.join(r, p), "wb") as fh:
                fh.write(b)
        after = PKG._comparable(PKG.build_manifest(r))
        self.assertEqual(before, after)
        self.assertFalse(set(PKG.declared_forward(r)) & {f["path"] for f in after["files"]})

    def test_g4d_passes_when_every_forward_path_exists(self):
        r = self.c.copy()
        rec = run_gate("G4d", r, record=False)
        hit = [x for x in rec["checks"] if x["check"] == G4D_FWD]
        self.assertEqual(len(hit), 1)
        self.assertEqual(hit[0]["result"], "PASS", hit[0]["detail"])

    def test_forward_path_still_missing_at_stage4_fails(self):
        r = self.c.copy()
        m = F.rj(r, "artifacts/stage3_locked_design.json")["methodology"]
        harness = m["operational"]["validation_components"]["harness"][0]
        _remove(r, [harness])
        rec = run_gate("G4d", r, record=False)
        hit = [x for x in rec["checks"] if x["check"] == G4D_FWD]
        self.assertEqual(hit[0]["result"], "FAIL")
        self.assertIn(PKG.FORWARD_PREFIX + harness, hit[0]["detail"])
        self.assertEqual(rec["result"], "FAIL")


if __name__ == "__main__":
    unittest.main()
