"""Small awkward inputs for the slim gates."""
import csv
import sqlite3
import subprocess
import unittest
from contextlib import closing
from datetime import date
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory

from gates import feasibility as f, lineage
from gates.harness import tracks


class Stress(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)

    def test_unicode_distinct_columns(self):
        self.db.executescript('CREATE TABLE t(État, état); INSERT INTO t VALUES(NULL, 1)')
        rows = f.assess(self.db, dict(tables=dict(t=["État", "état"])),
                        "Required fields: État, état", "", majority=True)
        self.assertEqual({r["term"]: r["feasible"] for r in rows}, {"État": "no", "état": "yes"})

    def test_coerced_lookup_duplicates(self):
        self.db.executescript("""CREATE TABLE lhs(k INTEGER); CREATE TABLE rhs(k TEXT);
            INSERT INTO lhs VALUES(1); INSERT INTO rhs VALUES('1'),('01');""")
        def check(card):
            return lineage._join(self.db, "lhs", "rhs", dict(join_keys=["k"], cardinality=card))
        self.assertIn("LINEAGE_CARDINALITY", check("n:1"))
        self.assertEqual(check("1:n"), [])
        self.db.execute("INSERT INTO lhs VALUES(1)")
        self.assertIn("LINEAGE_M2M_JOIN", check("1:1"))
        self.db.execute("INSERT INTO lhs VALUES(2)")
        self.assertIn("LINEAGE_COVERAGE", check("n:n"))

    def test_exact_mixed_numbers(self):
        tracks.compare(1, 1.0, {}, "count")
        with self.assertRaisesRegex(ValueError, "numeric mismatch"):
            tracks.compare(2**53 + 1, float(2**53), {}, "count")

    def test_csv_and_view(self):
        with TemporaryDirectory() as folder:
            raw, target = Path(folder)/"source.csv", Path(folder)/"view.db"
            raw.write_bytes('\ufeffid,測定\r\n001,"a,\n""b"""\r\n002,\r\n\r\n'.encode())
            lineage._import_csv(raw, target, "src")
            with closing(sqlite3.connect(target)) as db:
                db.execute("CREATE VIEW v AS SELECT id AS k, 測定 FROM src")
                self.assertEqual(db.execute("SELECT * FROM v").fetchall(), [('001', 'a,\n"b"'), ('002', '')])
                self.assertEqual(lineage._join(db, "v", "src", dict(join_keys={"k":"id"}, cardinality="1:1")), [])
            raw.write_text("id,x\n1,a\n\n2,b")
            with self.assertRaisesRegex(ValueError, "blank line"):
                lineage._import_csv(raw, target, "bad")

    def test_dates_periods_and_blanks(self):
        for stamp in ("2026-03-08T01:59:59-06:00", "2026-03-08T03:00:00-05:00",
                      "2026-11-01T01:30:00-05:00", "2026-11-01T01:30:00-06:00",
                      "2026-11-01T23:59:59-06:00", "2026-11-02T00:00:00-06:00"):
            self.assertEqual(lineage.calendar_days(stamp), (date.fromisoformat(stamp[:10]),)*2)
        self.assertEqual(f.judged([(1, 1), (2, 2), (300, 0)]), [(300, 0)])
        self.db.executescript("CREATE TABLE t(hour,sky,wind); INSERT INTO t VALUES(NULL,'',0),('',NULL,'1')")
        self.assertTrue(f.majority_missing(self.db, "t", "hour"))
        self.assertFalse(f.majority_missing(self.db, "t", "sky", reported_with="wind"))
        for value in ("01.00", 1.0, 1):
            self.assertTrue(f.selects(value, "==", Decimal(1)))
        for value in ("", None, "NaN"):
            self.assertFalse(f.selects(value, "!=", Decimal(1)))

    def test_large_fanout(self):
        self.db.executescript("""CREATE TABLE events(k);
            WITH RECURSIVE seq(i) AS (VALUES(1) UNION ALL SELECT i+1 FROM seq WHERE i<100000)
            INSERT INTO events SELECT i%10 FROM seq;""")
        self.db.set_progress_handler(lambda: 1, 10000000)
        self.assertEqual(lineage._join(self.db, "events", "events", dict(join_keys=["k"], cardinality="n:n")), [])

    def test_long_quoted_csv(self):
        with TemporaryDirectory() as folder:
            raw, target = Path(folder)/"notes.csv", Path(folder)/"notes.db"
            note = "measurement,\n" * 11000
            raw.write_text('id,note\n1,"' + note + '"\n')
            limit = csv.field_size_limit()
            lineage._import_csv(raw, target, "notes")
            self.assertEqual(csv.field_size_limit(), limit)
            with closing(sqlite3.connect(target)) as db:
                self.assertEqual(db.execute("SELECT note FROM notes").fetchone(), (note,))

    def test_rounding_at_ties(self):
        sql = self.db.execute("SELECT round(2.5)").fetchone()[0]
        r = float(subprocess.check_output(["Rscript", "--vanilla", "-e", "cat(round(2.5))"]))
        self.assertEqual((sql, r), (3, 2))
        with self.assertRaisesRegex(ValueError, "numeric mismatch"):
            tracks.compare(sql, r, {}, "decision")
        tracks.compare(0.1 + 0.2, 0.3, {"rate": 1e-12}, "result", "rate")
        with self.assertRaisesRegex(ValueError, "numeric mismatch"):
            tracks.compare(2**53 + 1, float(2**53), {"rate": 1e-12}, "result", "rate")

    def test_real_selector_does_not_round_integer_literal(self):
        self.assertFalse(f.selects(float(2**53), "==", Decimal(2**53 + 1)))
        self.assertTrue(f.selects(0.1, "==", Decimal("0.1")))

    def test_truncated_or_ambiguous_csv(self):
        from gates import check_contract, experiment, ml_branch
        from gates.common import Gate, ref_of
        with TemporaryDirectory() as folder:
            path = Path(folder) / "events.csv"
            for text in ('key,value\n1,"truncated', 'key,key\n1,2\n', 'key,value\n1,2,3\n'):
                path.write_text(text)
                with self.subTest(text=text, reader="model"):
                    self.assertIsNotNone(ml_branch.parse_csv(path.read_bytes())[2])
                with self.subTest(text=text, reader="experiment"), self.assertRaisesRegex(ValueError, "Malformed"):
                    experiment.read_rows(Gate("test", folder), ref_of(folder, path.name))
                with self.subTest(text=text, reader="producer"):
                    self.assertIsNone(check_contract._csv_text(text))
                    self.assertIsNone(check_contract._csv(folder, dict(path=path.name)))

    def test_zone_offsets_duplicates_and_thresholds(self):
        from gates import experiment, holds, monitor, sensitivity, tradeoffs
        first, second = [experiment.timestamp("2026-11-01T01:30:00" + zone) for zone in ("-05:00", "-06:00")]
        self.assertEqual((second - first).total_seconds(), 3600)
        self.assertFalse(sensitivity.ids(["mobile", "mobile"]))
        with self.assertRaisesRegex(ValueError, "exactly"):
            tradeoffs.verify({"a": {}, "b": {}}, [dict(option="a"), dict(option="a")])
        value, op, *_ = next(holds.comparisons("Pause if cost exceeds 1,000.25 USD."))
        trigger = dict(operator=op, threshold=Decimal(value), trip_condition="comparison_true")
        self.assertFalse(monitor.trips(trigger, Decimal("1000.25")))
        self.assertTrue(monitor.trips(trigger, Decimal("1000.26")))
