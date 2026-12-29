"""In-process mutation audit with exact per-subject signals."""
import json
import tempfile
import time
import unittest
from pathlib import Path

from gates import adversarial as adv, adversarial_oracle as oracle
from gates.tests import rate_subject, reviewer_audit

DATA = Path(__file__).parent / "data/v3"
LIBRARY = DATA / "regressions"
SPEC = json.loads((DATA / "adversarial/oracle.json").read_text())
FIELDS = ("eligible", "known", "qualifying", "missing", "branch")


def anchors():
    for row in SPEC["cases"]:
        yield row, dict(id=row["id"], inputs=oracle.expand(row, SPEC["defaults"]))


def assess(case, cls, defect):
    batch = dict(cases=[case], seed=None, classes={case["id"]: cls})
    want = oracle.evaluate(case["inputs"])
    got = rate_subject.solve(case["inputs"], defect)
    record = next(adv.judge(batch, {case["id"]: got}, {case["id"]: want}))
    return record, got


def audit():
    for row, case in anchors():
        for defect, signal in row["catches"].items():
            start = time.perf_counter()
            clean, _ = assess(case, row["class"], None)
            bad, got = assess(case, row["class"], defect)
            actual = [got[k] for k in FIELDS] if isinstance(signal, list) else bad["first_difference"]
            yield dict(defect_id=defect, **{"class": row["class"]}, subject=row["id"],
                       expected_detector=adv.INVARIANTS[row["class"]], expected_signal=signal,
                       actual_signal=actual, detected=actual == signal and bad["verdict"] == "FAIL"
                       and bad["case_id"] == row["id"] and bad["invariant_id"] == adv.INVARIANTS[row["class"]],
                       false_positive=clean["verdict"] != "PASS", elapsed_seconds=time.perf_counter()-start,
                       repair_ref=None)


def signal(record):
    return {k: record[k] for k in ("first_difference", "expected_branch", "observed_branch")}


def minimize(case, cls, defect):
    return adv.shrink(case, lambda batch: [assess(c, cls, defect)[0] for c in batch])


def preserve(row, case, defect):
    """Append a new reproducer without replacing any prior fixture."""
    path = LIBRARY / "index.json"
    index = json.loads(path.read_text()) if path.exists() else []
    cls = row["class"]
    small = minimize(case, cls, defect)
    name = case["id"] + "-" + defect + ".json"
    with (LIBRARY / name).open("x") as stream:
        json.dump(small, stream, indent=2)
        stream.write("\n")
    index.append(dict(case_id=case["id"], mechanism=cls, invariant_id=adv.INVARIANTS[cls],
                      discovery_source="Independent rate_rule/1 mutation audit", input_ref=name,
                      expected_failure_signal=signal(assess(small, cls, defect)[0]),
                      defect_id=defect, introduced_version="v3.0.0-dev", retired=None))
    path.write_text(json.dumps(index, indent=2) + "\n")


class Audit(unittest.TestCase):
    def test_catches(self):
        rows = list(audit())
        self.assertEqual(len({r["defect_id"] for r in rows}), 20)
        for r in rows:
            self.assertTrue(r["detected"] and not r["false_positive"], r)

    def test_library(self):
        index = json.loads((LIBRARY / "index.json").read_text())
        active = set()
        for row in index:
            case = json.loads((LIBRARY / row["input_ref"]).read_text())
            cls = row["mechanism"]
            self.assertEqual(row["invariant_id"], adv.INVARIANTS[cls])
            self.assertEqual(case["id"], row["case_id"])
            if row["retired"] is not None:
                self.assertTrue(all(row["retired"][k].strip() for k in ("version", "reason", "reviewer", "replaced_by")))
                continue
            active.add(cls)
            self.assertEqual(assess(case, cls, None)[0]["verdict"], "PASS")
            bad = assess(case, cls, row["defect_id"])[0]
            self.assertEqual(bad["verdict"], "FAIL")
            self.assertEqual(signal(bad), row["expected_failure_signal"])
            self.assertEqual(minimize(case, cls, row["defect_id"]), case)
        self.assertEqual(active, adv.INVARIANTS.keys())

    def test_blind_capture(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            packet, key, first = root/"public/packet.md", root/"key.json", root/"first.json"
            reviewer_audit.build(packet, key, 17)
            answers = json.loads(key.read_text())
            verdicts = {k: None if v else "error" for k, v in answers.items()}
            report = reviewer_audit.score(json.dumps(verdicts).encode(), first, key)
            self.assertEqual([len(report[k]) for k in ("misses", "false_positives")], [3, 3])
            self.assertEqual(first.with_suffix(".sha256").read_text().strip(), report["sha256"])
            with self.assertRaises(FileExistsError):
                reviewer_audit.score(b"{}", first, key)


if __name__ == "__main__":
    print(json.dumps(list(audit()), indent=2))
