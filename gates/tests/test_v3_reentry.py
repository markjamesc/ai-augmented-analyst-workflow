"""Stage 2 SQL boundary, redacted re-entry and fixed V2 history."""
import contextlib
import io
import shutil
import sqlite3
import time
import unittest
from decimal import Decimal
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


FLIGHTS = """CREATE TABLE flights(id INTEGER, cancelled INTEGER, diverted INTEGER, delay REAL, cause REAL, code TEXT);
CREATE TABLE other(id INTEGER, cause REAL);
INSERT INTO flights VALUES (1,0,0,-3,NULL,NULL), (2,0,0,20,12,NULL), (3,0,0,15,0,NULL),
  (4,0,1,NULL,NULL,NULL), (5,1,0,NULL,NULL,'B'), (6,0,0,14.9,NULL,'NA');
INSERT INTO other VALUES (1, 5);"""
LINES = """Across all rows: `id`, `cancelled`, `diverted`
- Across rows where `cancelled` = 0 and `diverted` = 0: `delay` on completed flights
- Across rows where `cancelled = 0 and diverted = 0 and delay >= 15`:
  - `cause` recorded on late flights
- Across rows where flights.cancelled = 1: `code`"""


class EligibleRows(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.executescript(FLIGHTS)
        self.schema = {"tables": {"flights": ["id", "cancelled", "diverted", "delay", "cause", "code"]}}

    def assess(self, question, decision="Required fields: flights.id, flights.delay, flights.cause, flights.code"):
        return {r["term"]: r for r in feasibility.assess(self.db, self.schema, decision, question)}

    def failures(self, *args):
        return {k: r["failure_type"] for k, r in self.assess(*args).items() if r["failure_type"]}

    def test_scored_within_eligible_rows(self):
        # Over all rows each conditional field is incomplete. Within its own rows it is complete.
        self.assertEqual(self.failures("Check them"), dict.fromkeys(
            ("flights.delay", "flights.cause", "flights.code"), "field_incomplete"))
        rows = self.assess(LINES)
        self.assertFalse(self.failures(LINES))
        self.assertEqual(rows["flights.cause"]["eligible_rows"], ["cancelled = 0 and diverted = 0 and delay >= 15"])
        self.assertEqual(rows["flights.id"], dict(term="flights.id", feasible="yes", failure_type=None))
        # A gap inside the eligible rows still counts, with the same one-in-ten limit.
        self.db.execute("UPDATE flights SET cause=NULL WHERE id=2")
        self.assertEqual(self.failures(LINES), {"flights.cause": "field_incomplete"})
        self.db.execute("UPDATE flights SET cause='N/A' WHERE id=3")
        self.assertEqual(self.failures(LINES), {"flights.cause": "field_unpopulated"})

    def test_no_eligible_rows_and_missing_selectors(self):
        self.db.execute("UPDATE flights SET cancelled=0")
        self.assertEqual(self.failures(LINES)["flights.code"], "field_unpopulated")
        # A blank condition selects no row, and its own check reports the gap.
        self.db.execute("UPDATE flights SET cancelled=NULL WHERE id IN (2, 5)")
        self.assertEqual(self.failures(LINES)["cancelled"], "field_incomplete")

    def test_all_rows_and_other_tables_stay_checked(self):
        self.assertEqual(self.failures(LINES.replace("`diverted`\n", "`diverted`, `code`\n", 1)),
                         {"flights.code": "field_incomplete"})
        self.schema["tables"]["other"] = ["id", "cause"]
        self.assertFalse(self.failures(LINES, "Required fields: cause"))
        self.db.execute("UPDATE other SET cause=NULL")
        self.assertEqual(self.failures(LINES, "Required fields: cause"), {"cause": "field_unpopulated"})

    def test_selectors_are_checked_in_their_own_table(self):
        self.db.executescript("""CREATE TABLE audit(id INTEGER, cancelled INTEGER, delay REAL);
            INSERT INTO audit VALUES (1, 0, 5), (2, 1, 5);
            UPDATE flights SET cancelled=NULL WHERE id > 2; UPDATE flights SET delay=1 WHERE id <= 2;""")
        self.schema["tables"]["audit"] = ["id", "cancelled", "delay"]
        decision = "Required fields: audit.cancelled, flights.delay"
        for question in ("Across rows where flights.cancelled = 0: `flights.delay`",
                         "Across all rows: `audit.cancelled`\nAcross rows where flights.cancelled = 0: `flights.delay`"):
            with self.subTest(question=question):
                self.assertEqual(self.failures(question, decision), {"flights.cancelled": "field_incomplete"})
        # Without a table name the condition applies to both tables, and both selectors are checked.
        rows = self.assess("Across rows where cancelled = 0: `delay`", decision)
        self.assertEqual({k: r["failure_type"] for k, r in rows.items()}, {
            "audit.cancelled": None, "audit.delay": None, "flights.cancelled": "field_incomplete", "flights.delay": None})
        self.db.execute("UPDATE flights SET cancelled=0")
        self.db.execute("UPDATE flights SET delay=1")
        self.assertFalse(self.failures("Across rows where flights.cancelled = 0: `flights.delay`", decision))

    def test_checked_fields_keep_their_table(self):
        self.schema["tables"]["other"] = ["id", "cause"]
        late = "Across rows where flights.delay >= 15: {}"
        with self.assertRaisesRegex(ValueError, "share a table"):
            self.assess(late.format("`other.cause`"))
        # A declared field in one table does not hide the same field in the other.
        self.db.execute("UPDATE flights SET cause=NULL, delay=20")
        rows = self.assess(late.format("`flights.cause`"), "Required fields: other.cause")
        self.assertEqual(rows["flights.cause"], dict(term="flights.cause", feasible="no", failure_type="field_unpopulated",
                                                     eligible_rows=["flights.delay >= 15"]))
        self.assertNotIn("eligible_rows", rows["other.cause"])

    def test_table_prefix_is_not_a_checked_field(self):
        self.db.execute("ALTER TABLE flights ADD COLUMN flights INTEGER")
        self.schema["tables"]["flights"].append("flights")
        rows = self.assess("Across rows where cancelled = 0 and diverted = 0: `flights.delay`", "Required fields: flights.flights")
        self.assertIsNone(rows["delay"]["failure_type"])
        self.assertEqual(rows["flights.flights"], dict(term="flights.flights", feasible="no", failure_type="field_unpopulated"))

    def test_dependent_conditions_draw_from_checked_rows(self):
        lines = "Across all rows: `id`\nAcross rows where code = 'B': `delay`\nAcross rows where {}delay >= 15: `cause`"
        # Delay is checked only on some rows, so its gaps elsewhere would silently drop rows.
        with self.assertRaisesRegex(ValueError, "check every condition field.*repeated here: delay >= 15"):
            self.assess(lines.format(""))
        self.assertIn("flights.cause", self.assess(lines.format("code = 'B' and ")))
        # The same name checked in another table settles nothing here.
        self.schema["tables"]["other"] = ["id", "cause"]
        self.db.execute("UPDATE flights SET cause=NULL WHERE id=2")
        question = "Across rows where other.id = 1: `other.cause`\nAcross rows where flights.cause >= 0: `flights.delay`"
        self.assertEqual(self.assess(question, "Required fields: other.cause")["flights.cause"]["failure_type"],
                         "field_incomplete")

    def test_quoted_numbers_are_figures(self):
        for literal, expected in ((Decimal(5), ["5"]), ("5", ["5"]), ("14.90", ["14.90"]), ("5%", ["5"]),
                                  ("1,500", ["1500"]), ("B", []), ("N/A", [])):
            self.assertEqual([str(v) for v in feasibility.figures(literal)], expected)

    def test_values_are_data(self):
        for value, op, literal, expected in (
                (15, ">=", 15, True), (14.99, ">=", 15, False), ("0.00", "==", 0, True), (" 9 ", ">=", 15, False),
                ("abc", "!=", 0, False), (None, "!=", 0, False), ("nan", "!=", 0, False), (b"0", "==", 0, False),
                ("Y ", "==", "Y", True), ("N/A", "!=", "Y", False), ("y", "!=", "Y", True)):
            literal = literal if isinstance(literal, str) else Decimal(literal)
            with self.subTest(value=value, op=op, literal=literal):
                self.assertIs(feasibility.selects(value, op, literal), expected)
        calls = []
        self.db.set_trace_callback(calls.append)
        self.assess(LINES + "\n- Across rows where cancelled = 'x\"); DROP TABLE flights; --': `delay`")
        self.assertFalse([c for c in calls if "DROP" in c or not c.startswith(("SELECT count(*)", "PRAGMA"))])

    def test_refused_conditions(self):
        for condition, fields, reason in (
                ("cancelled = 0 or diverted = 0", "delay", "joined by and"),
                ("cancelled = 0; DROP TABLE flights", "delay", "joined by and"),
                ("length(code) = 1", "delay", "joined by and"), ("cancelled = diverted", "delay", "joined by and"),
                ("cancelled IS NOT NULL", "delay", "joined by and"), ("code > 'A'", "delay", "need a number"),
                ("absent = 0", "delay", "share a table"), ("other.cancelled = 0", "delay", "share a table"),
                ("cancelled = 0", "unknown", "names no catalog field"), ("delay >= 0", "delay", "select its own")):
            with self.subTest(condition=condition), self.assertRaisesRegex(
                    ValueError, "FEASIBILITY_CONDITION_INVALID.*" + reason):
                self.assess(f"Across all rows: `id`\nAcross rows where {condition}: `{fields}`")
        # Two fields cannot vouch for each other, and an unscored field cannot select rows.
        for question in ("Across rows where delay >= 0: `cause`\nAcross rows where cause >= 0: `delay`",
                         "Across all rows: `id`\nAcross eligible rows: `delay`\nAcross rows where delay >= 0: `cause`"):
            with self.subTest(question=question), self.assertRaisesRegex(ValueError, "check every condition field"):
                self.assess(question)


class EligibleRowsWorkflow(SyntheticRun, unittest.TestCase):
    def setUp(self):
        super().setUp()
        with contextlib.closing(sqlite3.connect(self.home / "flights")) as db:
            db.executescript(FLIGHTS)

    def start(self, question, *flags, name="flights-run"):
        self.root = self.home / name
        self.note.write_text("Require 95% in June 2026. Late means 15 minutes.")
        self.cli("init", *flags, "--brief", self.note, "--db", self.home / "flights", "--case-id", "flights")
        self.put("stage1/stage1_decision.md", "Consider waiting. Required fields: flights.id, flights.cause")
        self.stakeholder(1)
        self.close(1)
        self.cli("catalog")
        self.put("stage2/stage2_question.md", question)
        self.stakeholder(2)

    def test_checked_before_lock_without_reading_rows(self):
        self.start(LINES.replace(">= 15", ">= 14.9"))
        connect, calls = sqlite3.connect, []

        def trace(*args, **kwargs):
            db = connect(*args, **kwargs)
            db.set_trace_callback(calls.append)
            return db
        with patch("sqlite3.connect", trace):
            self.assertIn("possible live statistic '14.9'", str(self.gate(2, 1)))
            # The catalog numbers its columns, so the general scan alone would admit this one.
            self.put("stage2/stage2_question_v2.md", LINES.replace(">= 15", ">= 5"))
            self.assertIn("FEASIBILITY_CONDITION_UNSOURCED 5", str(self.gate(2, 1)))
            self.put("stage2/stage2_question_v3.md", LINES.replace("flights.cancelled = 1", "`cancelled` = '5'"))
            self.assertIn("FEASIBILITY_CONDITION_UNSOURCED 5", str(self.gate(2, 1)))
            self.put("stage2/stage2_question_v4.md", LINES.replace("= 1:", "= 1 or `diverted` = 1:"))
            self.assertIn("FEASIBILITY_CONDITION_INVALID", str(self.gate(2, 1)))
            self.put("stage2/stage2_question_v5.md", LINES)
            self.close(2)
        self.assertFalse([s for s in calls if not s.startswith("PRAGMA") and "sqlite_master" not in s])

    def test_real_and_simulated_records(self):
        for flags in ((), ("--simulation",)):
            with self.subTest(flags=flags):
                self.start(LINES, *flags, name="-".join(("run", *flags)))
                self.close(2)
                self.assertEqual(self.cli("feasibility"), "[]\n")
                feasibility.validate(self.root, time.time_ns())
                terms = {r["term"]: r for r in read(self.root / "gates/feasibility/stage2.json")["terms"]}
                self.assertEqual(terms["code"]["eligible_rows"], ["flights.cancelled = 1"])
        self.start(LINES.replace("`code`", "`cause`"), name="unpopulated")
        self.close(2)
        self.assertEqual(self.cli("feasibility", code=1),
                         '[{"term":"flights.cause","failure_type":"field_unpopulated"}]\n')
