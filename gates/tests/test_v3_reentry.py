"""Stage 2 SQL boundary, redacted re-entry and fixed V2 history."""
import contextlib
import io
import shutil
import sqlite3
import unittest
from pathlib import Path
from unittest.mock import patch

from gates import feasibility, legacy_holds
from gates.common import ToolError
from gates.harness.__main__ import main
from gates.harness.files import read
from gates.tests.test_hardened_harness import SyntheticRun


class Reentry(SyntheticRun, unittest.TestCase):
    def lock_two(self, skip=False):
        self.stakeholder(1)
        self.close(1)
        self.cli("catalog")
        self.put("stage2/stage2_question.md", "Consider waiting?")
        if skip:
            self.cli("stage2-skip", "--reason", "Matches")
            self.gate(2)
            self.cli("lock", 2, "--by", "parent")
        else:
            self.stakeholder(2)
            self.close(2)

    def test_prelock_sql_and_refusal(self):
        connect = sqlite3.connect
        calls = []
        def trace(*args, **kwargs):
            db = connect(*args, **kwargs)
            db.set_trace_callback(calls.append)
            return db
        with patch("sqlite3.connect", trace):
            self.cli("feasibility", code=2)
            self.assertFalse((self.root / "gates/feasibility").exists())
            for skip in (True, False):
                with self.fork_run():
                    self.lock_two(skip)
        self.assertTrue(calls)
        self.assertFalse([s for s in calls if not s.startswith("PRAGMA") and "sqlite_master" not in s])

    def test_missing_and_stale(self):
        subjects = self.design()
        self.review(subjects)
        with self.fork_run():
            (self.root / "gates/feasibility/stage2.json").unlink()
            self.assertIn("feasibility", str(self.gate(3, 1)))
        self.stakeholder(2)
        self.close(2)
        self.assertIn("stale", str(self.gate(3, 1)))
        self.assertEqual(self.cli("feasibility"), "[]\n")
        self.gate(3)

    def incomplete(self, gaps):
        db = self.home / f"db-{gaps}"
        shutil.copy(self.home / "db", db)
        with contextlib.closing(sqlite3.connect(db)) as conn:
            conn.executemany("""INSERT INTO "a'b"(secret) VALUES (?)""",
                             [(None,)] * gaps + [(f"distinctive{i}",) for i in range(99-gaps)])
            conn.commit()
        self.root = self.home / f"case-{gaps}"
        self.cli("init", "--brief", self.note, "--db", db, "--case-id", "test")
        self.put("stage1/stage1_decision.md", "Consider waiting. Required fields: id, secret")
        self.lock_two(True)
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            self.assertEqual(main(["feasibility", str(self.root)]), 1)
        self.assertEqual(err.getvalue(), "")
        self.assertEqual(out.getvalue(), '[{"term":"secret","failure_type":"field_incomplete"}]\n')

    def test_redaction_and_reentry(self):
        for gaps in (10, 50, 99):
            self.incomplete(gaps)
        self.cli("stage2-skip", "--reason", "Matches", code=2)
        for path in [self.root / "timings.log", *self.root.glob("gates/**/*.json")]:
            self.assertNotRegex(path.read_text(), "distinctive|HIDDEN|99%|0[.]99000")
        for action, args in [("status", []), ("exec-brief", ["--stage", "2"]), ("signoff-brief", [])]:
            out = io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
                main([action, str(self.root), *args])
            self.assertNotRegex(out.getvalue(), "distinctive|HIDDEN|99%|field_incomplete|partly")
        self.note.write_text("FEASIBILITY_ACCEPT secret field_incomplete")
        self.stakeholder(2)
        self.close(2)
        self.assertEqual(self.cli("feasibility"), "[]\n")
        for name in ("stage2/lock", "gates/feasibility/stage2"):
            for suffix in ("", "_v2"):
                self.assertTrue((self.root / (name + suffix + ".json")).exists())

    def test_absence_and_coverage(self):
        with contextlib.closing(sqlite3.connect(":memory:")) as db:
            db.executescript("CREATE TABLE empty(id); CREATE TABLE t(x); INSERT INTO t VALUES(NULL)")
            schema = {"tables": {"empty": ["id"], "t": ["x"]}}
            rows = feasibility.assess(db, schema, "Required tables: empty, gone\nRequired fields: x, absent", "")
            self.assertEqual({r["term"]: r["failure_type"] for r in rows}, dict(
                empty="table_unpopulated", gone="table_absent", x="field_unpopulated", absent="field_absent"))

    def test_declared_join(self):
        with contextlib.closing(sqlite3.connect(":memory:")) as db:
            db.executescript("CREATE TABLE p(id PRIMARY KEY); CREATE TABLE c(pid REFERENCES p(id));"
                             "INSERT INTO c VALUES(1)")
            rows = feasibility.assess(db, {"tables": {"c": ["pid"]}}, "Required field: c.pid", "")
            self.assertEqual(rows, [dict(term="c.pid", feasible="no", failure_type="join_integrity")])

    def test_parent_cannot_accept(self):
        self.incomplete(10)
        self.note.write_text("FEASIBILITY_ACCEPT secret field_incomplete")
        self.stakeholder(2)
        self.gate(2)
        self.cli("lock", 2, "--by", "parent", code=2)
        self.assertFalse((self.root / "stage2/lock_v2.json").exists())

    def test_no_cannot_be_accepted(self):
        self.put("stage1/stage1_decision.md", "Consider waiting. Required field: absent")
        self.lock_two()
        self.cli("feasibility", code=1)
        self.note.write_text("FEASIBILITY_ACCEPT absent field_absent")
        self.stakeholder(2)
        self.close(2)
        self.assertIn("field_absent", self.cli("feasibility", code=1))

    def test_refusals(self):
        with self.fork_run():
            self.put("stage1/stage1_decision.md", "Consider waiting.")
            self.lock_two()
            self.cli("feasibility", code=2)
        self.lock_two()
        start = (self.root / "run_start.json").read_bytes()
        self.cli("init", "--db", self.home / "db", "--case-id", "other", code=2)
        self.assertEqual(start, (self.root / "run_start.json").read_bytes())
        for exc in (ToolError("private"), sqlite3.DatabaseError("private")):
            with patch.object(feasibility, "assess", side_effect=exc):
                self.assertNotIn("private", self.cli("feasibility", code=2))
        db = self.root / "input/data.sqlite"
        db.chmod(0o644)
        db.write_bytes(b"corrupt")
        db.chmod(0o444)
        self.assertEqual(self.cli("feasibility", code=2), "feasibility unavailable\n")
        self.assertFalse((self.root / "gates/feasibility").exists())

    def test_legacy(self):
        d = Path(legacy_holds.__file__).parents[1] / "requests"
        for name in ("legacy_holds.json", "index.md"):
            shutil.copy(d / name, self.home)
        self.assertTrue(legacy_holds.validate(self.home))
        index = self.home / "index.md"
        index.write_text(index.read_text() + "| 2027-01-01 | new |\n")
        self.assertTrue(legacy_holds.validate(self.home))
        for change in ({"provenance_status": "verified"}, {"restriction": "lifted"}, None):
            data = read(d / "legacy_holds.json")
            if change:
                data[0].update(change)
            else:
                data.pop()
            self.put(self.home / "legacy_holds.json", data)
            with self.assertRaises(ValueError):
                legacy_holds.validate(self.home)
        shutil.copy(d / "legacy_holds.json", self.home)
        index.write_text(index.read_text().replace("Should NYC", "Should the NYC"))
        with self.assertRaises(ValueError):
            legacy_holds.validate(self.home)
