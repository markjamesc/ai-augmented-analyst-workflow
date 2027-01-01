"""Declared populations and same-record edges in post-lock lineage, and replay of a run past Stage 4."""
import json
import shutil
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from gates import feasibility, lineage
from gates.common import sha256_file
from gates.harness import catalog, evidence
from gates.tests.test_hardened_harness import SyntheticRun
from gates.tests.test_v3_provenance import requires_sandbox
from gates.version import WORKFLOW_VERSION

QUESTION = """Which trips run late?
- Across all rows: `cancelled`, `note`
- Across rows where `cancelled` = 1: `code`
- Across rows where `cancelled` = 0: `late`
- Across rows where `cancelled` = 0 and `late` = 1: `delay`
"""
MISSING = {"LINEAGE_MISSINGNESS", "field_majority_missing"}


class Assessed(unittest.TestCase):
    """Score a graph on synthetic trips and weather without walking the stages."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.count = 0

    def run_root(self, trips=None, question=QUESTION, decision="Required field: note", version="v3.1.1"):
        self.count += 1
        root = self.home / f"run{self.count}"
        for name in ("input", "stage1", "stage2"):
            (root / name).mkdir(parents=True)
        specs = []
        for name, script, rows in (
                ("trips", "CREATE TABLE trips(id, day, cancelled, code, late, delay, note);"
                          "CREATE TABLE legs(id, day, miles)", self.trips() if trips is None else trips),
                ("weather", "CREATE TABLE hourly(id, day, wind)", [(i, day, 5) for i, day, *_ in self.trips()])):
            path = self.home / f"{name}{self.count}.sqlite"
            with closing(sqlite3.connect(path)) as db, db:
                db.executescript(script)
                table = "trips" if name == "trips" else "hourly"
                db.executemany(f"INSERT INTO {table} VALUES ({','.join('?' * len(rows[0]))})", rows)
                if name == "trips":
                    db.execute("INSERT INTO legs SELECT id, day, 7 FROM trips")
            specs.append(f"{name}={path}")
        snapshots = lineage.freeze_sources(root, specs)
        shutil.copyfile(root / "input/sources/trips.sqlite", root / "input/data.sqlite")
        (root / "run_start.json").write_text(json.dumps(dict(
            workflow_version=version, snapshots=snapshots, inputs={"data.sqlite": sha256_file(root / "input/data.sqlite")})))
        (root / "input/brief.md").write_text("Consider waiting.")
        (root / "stage1/stage1_decision.md").write_text(decision)
        if question is not None:
            (root / "stage2/stage2_question.md").write_text(question)
        return root

    @staticmethod
    def trips(**changes):
        """Ten trips a day for four days. Three are cancelled and two of the others are late."""
        rows = []
        for day in range(1, 5):
            for seq in range(10):
                cancelled = int(seq < 3)
                late = None if cancelled else int(seq < 5)
                row = dict(id=f"{day}-{seq}", day=f"2026-06-0{day}", cancelled=cancelled, code="A" if cancelled else None,
                           late=late, delay=20 if late else None, note="ok")
                for key, value in changes.items():
                    row[key] = value(day, seq, row)
                rows.append(tuple(row.values()))
        return rows

    def assess(self, root, nodes, edges=(), keys=("id",)):
        """Nodes are (name, source, table, field, unit) and edges (from, to, keys, cardinality, transformation)."""
        data = dict(
            sources=[dict(source_id=name, declared_keys=list(keys), time_basis="day") for name in ("trips", "weather")],
            nodes=[dict(zip(("node_id", "source_id", "table", "field", "unit"), node)) for node in nodes],
            edges=[{"from": a, "to": b, "join_keys": join, "cardinality": card, "transformation": text,
                    "effective_time": {}} for a, b, join, card, text in edges],
            terms=[dict(term_id=node[0], node_refs=[node[0]]) for node in nodes])
        return lineage._assess(root, data, lineage.approved_snapshots(root), catalog.catalog(root))

    def fields(self, root, *names):
        report = self.assess(root, [(name, "trips", "trips", name, "unit") for name in names])
        return {row["term_id"]: set(row["defects"]) for row in report["terms"]}


class DeclaredPopulations(Assessed):
    def test_blank_outside_the_population_is_not_missing(self):
        for version in ("v3.0.0", "v3.1.0", "v3.1.1"):
            with self.subTest(version):
                found = self.fields(self.run_root(version=version), "code", "late", "delay", "note")
                self.assertEqual(found, dict(code=set(), late=set(), delay=set(), note=set()))

    def test_without_a_declared_population_all_rows_count(self):
        # A missing question, and one whose denominator names no condition, change nothing.
        for question in (None, "Check code and delay", "- Across eligible rows: `code`, `delay`"):
            with self.subTest(question):
                self.assertEqual(self.fields(self.run_root(question=question), "code", "delay", "note"),
                                 dict(code=MISSING, delay=MISSING, note=set()))
        root = self.run_root(question=None)  # The other name for the question, and its latest version.
        (root / "stage2/stage2_framing.md").write_text(QUESTION)
        self.assertEqual(self.fields(root, "code"), dict(code=set()))
        (root / "stage2/stage2_framing_v2.md").write_text("Check code")
        self.assertEqual(self.fields(root, "code"), dict(code=MISSING))

    def test_truly_missing_fields_are_still_flagged(self):
        unscoped = self.trips(note=lambda day, seq, row: "ok" if seq < 4 else None)
        self.assertEqual(self.fields(self.run_root(unscoped), "note", "code"), dict(note=MISSING, code=set()))
        # The same test applies inside a population, and an empty population holds no evidence.
        inside = self.trips(code=lambda day, seq, row: "A" if seq == 0 else None)
        self.assertEqual(self.fields(self.run_root(inside), "code", "delay"), dict(code=MISSING, delay=set()))
        nobody = self.trips(cancelled=lambda *_: 0, late=lambda *_: 0)
        self.assertEqual(self.fields(self.run_root(nobody), "code"),
                         dict(code={"LINEAGE_MISSINGNESS", "LINEAGE_UNPOPULATED"}))
        # One blank day is a majority within that period only.
        one_day = self.trips(code=lambda day, seq, row: row["code"] if day < 4 else None)
        self.assertLessEqual(MISSING, self.fields(self.run_root(one_day), "code")["code"])

    def test_drift_compares_eligible_rows(self):
        # Every trip is cancelled on the last two days, so the code looks new only over all rows.
        rows = self.trips(cancelled=lambda day, seq, row: int(day > 2 or seq < 3),
                          code=lambda day, seq, row: "A" if row["cancelled"] else None)
        self.assertEqual(self.fields(self.run_root(rows), "code"), dict(code=set()))
        self.assertIn("LINEAGE_DRIFT", self.fields(self.run_root(rows, "Check code"), "code")["code"])
        fading = self.trips(code=lambda day, seq, row: "A" if row["cancelled"] and (day < 3 or seq == 0) else None)
        self.assertIn("LINEAGE_DRIFT", self.fields(self.run_root(fading), "code")["code"])

    def test_same_rows_as_feasibility(self):
        """Each population is checked, and a field also named over all rows keeps that check."""
        both = QUESTION.replace("`note`", "`note`, `code`")
        two = QUESTION + "- Across rows where `cancelled` = 0: `delay`\n"
        elsewhere = QUESTION.replace("`code`", "`trips.code`")
        for question, flagged in ((QUESTION, set()), (both, {"code"}), (two, {"delay"}), (elsewhere, set())):
            with self.subTest(question):
                root = self.run_root(question=question)
                (root / "stage2/stage2_catalog.json").write_text(json.dumps(catalog.catalog(root)))
                rows, _ = feasibility.assess_snapshot(root)
                names = ("code", "late", "delay", "note")
                # A term may carry its table, as in trips.code.
                verdicts = {row["term"].split(".")[-1]: row["failure_type"] for row in rows}
                found = self.fields(root, *names)
                self.assertEqual({n for n in names if "field_majority_missing" in found[n]}, flagged)
                self.assertEqual({n for n in names if verdicts[n] == "field_majority_missing"}, flagged)


class SameRecordEdges(Assessed):
    nodes = [("late", "trips", "trips", "late", "indicator"), ("delay", "trips", "trips", "delay", "minutes"),
             ("miles", "trips", "legs", "miles", "miles"), ("wind", "weather", "hourly", "wind", "knots")]

    def mismatch(self, a, b, join, text="Read both fields from the same record", keys=("id",), card="1:1"):
        report = self.assess(self.run_root(), self.nodes, [(a, b, join, card, text)], keys)
        return "LINEAGE_UNIT_MISMATCH" in report["edges"][0]["defects"]

    def test_repeated_joins_scan_once_per_assessment(self):
        edges = [("delay", "late", ["id"], "1:1", "Read both"),
                 ("late", "delay", {"id": "id"}, "1:1", "Read both"),
                 ("late", "delay", ["day"], "1:1", "Same day"),
                 ("late", "delay", ["day"], "n:n", "Same day")]
        with patch.object(lineage, "_join", wraps=lineage._join) as scan:
            for run in (1, 2):
                report = self.assess(self.run_root(), self.nodes, edges)
                defects = [e["defects"] for e in report["edges"]]
                self.assertEqual(defects[:2], [[], []])
                self.assertIn("LINEAGE_M2M_JOIN", defects[2])
                self.assertNotIn("LINEAGE_M2M_JOIN", defects[3])
                self.assertEqual(scan.call_count, 3 * run)

    def test_same_record_needs_no_conversion(self):
        for join in (["id"], {"id": "id"}, [["id", "id"]], [{"from": "id", "to": "id"}]):
            self.assertFalse(self.mismatch("delay", "late", join), join)
        self.assertFalse(self.mismatch("delay", "late", ["day", "id"], keys=("id", "day")))

    def test_other_edges_still_need_a_conversion(self):
        for a, b, join, keys in (
                ("delay", "wind", ["id"], ("id",)),            # another source
                ("delay", "miles", ["id"], ("id",)),           # another table
                ("delay", "late", ["day"], ("id",)),           # not the record key
                ("delay", "late", ["id"], ("id", "day")),      # part of the key
                ("delay", "late", ["id", "day"], ("id",)),     # more than the key
                ("delay", "late", ["id"], ()),                 # no declared key
                ("delay", "late", {"id": "day", "day": "id"}, ("id", "day"))):  # crossed columns
            with self.subTest(b=b, join=join, keys=keys):
                self.assertTrue(self.mismatch(a, b, join, keys=keys))
        self.assertFalse(self.mismatch("delay", "wind", ["id"], "Convert minutes to knots"))

    def test_node_units_are_still_checked(self):
        root = self.run_root()
        data = dict(sources=[dict(source_id="trips", declared_keys=["id"], time_basis="day", units={"delay": "hours"})],
                    nodes=[dict(node_id=n, source_id="trips", table="trips", field=n, unit=u)
                           for n, u in (("late", "indicator"), ("delay", "minutes"))],
                    edges=[{"from": "delay", "to": "late", "join_keys": ["id"], "cardinality": "1:1",
                            "transformation": "Same record", "effective_time": {}}],
                    terms=[dict(term_id="delay", node_refs=["late", "delay"], unit="hours")])
        report = lineage._assess(root, data, lineage.approved_snapshots(root), catalog.catalog(root))
        self.assertIn("LINEAGE_UNIT_MISMATCH", report["edges"][0]["defects"])
        data["sources"][0]["units"] = {}
        report = lineage._assess(root, data, lineage.approved_snapshots(root), catalog.catalog(root))
        self.assertEqual(report["edges"][0]["defects"], [])
        self.assertEqual(report["terms"][0]["defects"], ["LINEAGE_UNIT_MISMATCH"])


@requires_sandbox
@unittest.skipUnless(shutil.which("Rscript"), "needs Rscript")
class ReplayPastStageFour(SyntheticRun, unittest.TestCase):
    def test_execution_records_of_an_earlier_version(self):
        """The history includes Stage 4 manifests, which carry the version and runner files of their run."""
        self.tracks()
        self.close(4)
        self.assertNotEqual(self.fixture_version, WORKFLOW_VERSION)
        with patch("gates.provenance.WORKFLOW_VERSION", WORKFLOW_VERSION), \
                patch.object(evidence, "runner_files", side_effect=AssertionError):
            self.assertRegex(self.cli("replay"), r"(?m)^2 +recorded lock +PASS")
            with self.assertRaisesRegex(ValueError, "invalid execution provenance"):
                evidence.history(self.root, dict(json.loads((self.root / "run_start.json").read_text()),
                                                 workflow_version=WORKFLOW_VERSION))
            self.put("stage4/track_a_result.json", dict(answer=2))
            self.assertIn("in-place overwrite: stage4/track_a_result.json", self.cli("replay", code=1))


if __name__ == "__main__":
    unittest.main()
