"""Independent worked examples, reproducible suites and the isolated batch path."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from collections import Counter
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from gates import adversarial as adv, adversarial_oracle as oracle, sensitivity as sens
from gates import check_contract, design_inputs, lockprecheck
from gates.common import Gate
from gates.harness.files import ref
from gates.harness import tracks
from gates.tests.test_hardened_harness import SyntheticRun
from gates.tests.test_v3_planted_defects import DATA, FIELDS, anchors, assess, minimize, rate_subject


def generated(seed):
    batch = adv.generate(seed)
    classes = {name: dict(fixtures=[k for k, c in batch["classes"].items() if c == name]) for name in adv.INVARIANTS}
    declaration = dict(schema_version=1, status="declared", classes=classes,
                       generated=dict(seed=seed, generator_version=1, case_ids=list(batch["classes"])))
    return declaration, batch["cases"]


class Examples(unittest.TestCase):
    def test_numeric_parity(self):
        expected = {"eligible": 5, "groups": [{"rate": [1, 5], "reversal": False}]}
        observed = {"eligible": 5.0, "groups": [{"rate": [1.0, 5.0], "reversal": False}]}
        self.assertIsNone(adv.difference(expected, observed))
        for value in (True, 1.01, "1"):
            observed["groups"][0]["rate"][0] = value
            self.assertEqual(adv.difference(expected, observed), "groups[0].rate[0]")
        self.assertEqual(adv.difference([False], [0.0]), "[0]")
        self.assertEqual(adv.difference([5], [5, 0]), "$")

    def test_anchors(self):
        self.assertEqual(len(list(anchors())), 26)
        for row, case in anchors():
            got = oracle.evaluate(case["inputs"])
            self.assertEqual([got[k] for k in FIELDS], row["want"])
            self.assertEqual(got["action"], "expand" if row["want"][-1] == "threshold_met" else "hold")
            self.assertEqual(got["rate"], [got["qualifying"], got["known"]] if got["known"] else None)
            self.assertEqual(got["limits"], row.get("limits", []))
            self.assertEqual(got["pooled_direction"], row.get("pooled_direction", "undefined"))
            self.assertEqual(got["reversal"], row.get("reversal", False))
            groups = row.get("want_groups", {"g1": row["want"][:3]})
            self.assertEqual(got["groups"].keys(), groups.keys())
            self.assertEqual(got["group_directions"], row.get("group_directions", dict.fromkeys(groups, "undefined")))
            for g, (e, n, q) in groups.items():
                self.assertEqual(got["groups"][g], dict(eligible=e, known=n, qualifying=q, rate=[q, n] if n else None))
            self.assertEqual(got, rate_subject.solve(case["inputs"]))

    def test_process_seeds(self):
        cmd = "import json; from gates.adversarial import generate; print(json.dumps(generate(-7)))"
        a, b = [subprocess.check_output([sys.executable, "-B", "-c", cmd], env=dict(os.environ, PYTHONHASHSEED=s))
                for s in ("1", "93")]
        self.assertEqual(a, b)
        self.assertNotEqual(json.loads(a)["cases"], adv.generate(7)["cases"])
        self.assertNotIn("adversarial_oracle", Path(adv.__file__).read_text())

    def test_twenty_seeds(self):
        for seed in range(1, 21):
            batch = adv.generate(seed)
            self.assertEqual(Counter(batch["classes"].values()), dict.fromkeys(adv.INVARIANTS, 5))
            misses = {(r["class"], defect) for r, _ in anchors() for defect in r["catches"]}
            for c in batch["cases"]:
                self.assertEqual(set(c), {"id", "inputs"})
                self.assertNotRegex(json.dumps(c), '"(expected|branch|action|class)"')
                data = c["inputs"]
                want = oracle.evaluate(data)
                self.assertEqual(rate_subject.solve(data), want)
                for k in ("records", "sites", "groups"):
                    data[k].reverse()
                self.assertEqual(oracle.evaluate(data), want)
                self.assertEqual(rate_subject.solve(data), want)
                for cls, defect in list(misses):
                    if cls == batch["classes"][c["id"]] and assess(c, cls, defect)[0]["verdict"] == "FAIL":
                        misses.remove((cls, defect))
            self.assertFalse(misses)

    def test_shrink(self):
        r, case = next(anchors())
        small = minimize(case, r["class"], "J1")
        self.assertLessEqual(len(small["inputs"]["records"]), 5)
        self.assertEqual(len(small["inputs"]["sites"]), 3)
        def changed(batch):
            return [dict(assess(c, r["class"], "J1")[0], first_difference="eligible" if c == case else "other")
                    for c in batch]
        self.assertEqual(adv.shrink(case, changed), case)

    def test_project_coverage(self):
        d, cases = generated(7)
        del d["generated"]
        project = dict(adversarial_coverage=d, fixtures=cases)
        self.assertIsNone(design_inputs.coverage_problem({}))
        self.assertIsNone(design_inputs.coverage_problem(project))
        cases.pop()
        self.assertIn("ADV_UNKNOWN_FIXTURE", design_inputs.coverage_problem(project))

    def test_project_precheck(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/"artifacts").mkdir()
            (root/"artifacts/workflow_pin.json").write_text('{"workflow_version":"v3.0"}')
            (root/lockprecheck.LOCKED_DESIGN).write_text('{"version":1}')
            csv = root/"example.csv"
            csv.write_text("key,value\nx,1\n")
            example = ref(root, csv)
            design = dict(fixtures=[dict(id="x", input=example, worked_answer=example, keys=["key"])],
                          reconciliation=dict(outputs=[dict(name="example", keys=["key"])]))
            for fid, verdict in (("x", "PASS"), ("unknown", "FAIL")):
                design["adversarial_coverage"] = dict(schema_version=1, status="declared",
                                                      classes={k: dict(fixtures=[fid]) for k in adv.INVARIANTS})
                gate = Gate("G3", tmp)
                check_contract.adversarial_checks(gate, design)
                self.assertEqual(gate.checks[-1]["result"], verdict)
                (root/lockprecheck.GROK_DESIGN).write_text(json.dumps(design))
                result = lockprecheck.fixture_exercise(tmp)
                self.assertEqual(result["result"], verdict, result["failing"])
                if verdict == "FAIL":
                    self.assertIn("ADV_UNKNOWN_FIXTURE", str(result["problems"]))

    def test_invalid(self):
        d, cases = generated(7)
        truth = {c["id"]: oracle.evaluate(c["inputs"]) for c in cases}
        sens.validate(d, truth, cases)
        for row, error in (({"fixtures": ["no"]}, "ADV_UNKNOWN_FIXTURE"), ({"not_applicable": " "}, "ADV_INVALID"),
                           ({"fixtures": ["case_001"], "extra": 1}, "ADV_INVALID"), (None, "ADV_INVALID")):
            bad = deepcopy(d)
            if row:
                bad["classes"]["boundary_flip"] = row
            else:
                del bad["classes"]["boundary_flip"]
            with self.assertRaisesRegex(ValueError, error):
                sens.validate(bad, truth, cases)
        with self.assertRaisesRegex(ValueError, "ADV_SEED_MISMATCH"):
            sens.validate(d, truth, cases[1:])
        truth["case_001"]["known"] += 1
        with self.assertRaisesRegex(ValueError, "ADV_ORACLE_MISMATCH"):
            sens.validate(d, truth, cases)


class Batch(SyntheticRun, unittest.TestCase):
    def test_isolated_batch(self):
        original = self.design
        def design():
            subjects = original()
            d, cases = generated(47)
            cases = [dict(c, id=f"item_{i}") for i, (_, c) in enumerate(anchors())] + cases
            subjects[0].write_text(subjects[0].read_text() + " stage4/track_b.py")
            subjects[1].write_text(json.dumps([dict(c, expected=oracle.evaluate(c["inputs"])) for c in cases]))
            subjects[-2].write_text(json.dumps(d))
            return subjects
        script = Path(rate_subject.__file__).read_text()
        with patch.object(self, "design", design):
            self.tracks(script)
        self.put("stage4/track_b.py", script)
        self.put("stage4/runners.json", {f"track_{k}": dict(cmd=["python3", "stage4/"+p], results="batch.json")
                                        for k, p in (("a", "run_track_a.py"), ("b", "track_b.py"))})
        with self.fork_run(), patch.object(tracks, "invoke", wraps=tracks.invoke) as calls:
            result = self.gate(4)["stage4"]
            self.assertEqual(len(result["adversarial"]["track_a"]), 30)
            self.assertEqual(calls.call_count, 4)
            self.assertEqual(len(calls.call_args.args[5]["fixtures"]), 56)
            self.cli("lock", 4, "--by", "parent")
        with self.fork_run():
            for name in ("run_track_a", "track_b"):
                self.put("stage4/"+name+".py", script.replace("DEFECT = None", "DEFECT = 'J1'"))
            result = self.gate(4, 1)["stage4"]
            self.assertEqual(result["provenance"]["verdict"], "PASS")
            for track in ("track_a", "track_b"):
                self.assertIn(track+".item_0.eligible", result["parity"]["detail"])
            self.assertNotIn("fresh fixture parity", result["parity"]["detail"])
        with self.fork_run():
            target = str(DATA/"adversarial/oracle.json")
            self.put("stage4/run_track_a.py", f"try: open({target!r})\nexcept OSError: pass\n" + script)
            signals = self.gate(4, 1)["stage4"]["provenance"]["signals"]
            self.assertIn("PROV_UNAUTHORIZED_READ", {s["code"] for s in signals})

    def test_recovery(self):
        subjects = self.design()
        for bad, error in (("{", "ADV_INVALID"), ('{"schema_version":1,"schema_version":1}', "ADV_INVALID"),
                           (dict(sens.DEFAULT, reason="Observed 54.3%"), "possible live statistic")):
            with self.fork_run():
                self.put("stage3/adversarial.json", bad)
                self.assertIn(error, str(self.gate(3, 1)))
                self.put("stage3/adversarial_v2.json", sens.DEFAULT)
                self.review([self.root/"stage3"/p.name for p in subjects if p != subjects[-2]]
                            + [self.root/"stage3/adversarial_v2.json"])
                self.close(3)
        (self.root/"stage3/adversarial.json").unlink()
        self.assertIn("ADV_MISSING", str(self.gate(3, 1)))
