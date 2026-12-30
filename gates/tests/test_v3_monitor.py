"""Synthetic locked decisions, operational failures and independent deadlines."""
import ast
import fcntl
import io
import json
import os
import shutil
import sqlite3
import tempfile
import unittest
from contextlib import closing, redirect_stdout
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from gates import monitor, monitor_watchdog as watchdog, review_identity
from gates.common import sha256_file
from gates.harness import execution, isolation
from gates.harness.files import REPO, read, save
from gates.tests import monitor_demo
from gates.tests.test_v3_provenance import requires_sandbox


def evidence(root):
    return {p: (sha256_file(p), p.stat().st_mtime_ns) for base in (root, REPO / "requests")
            for p in base.rglob("*") if p.is_file()}


@requires_sandbox
class Monitor(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.out = Path(temp.name)
        cls.hold = monitor_demo.build(cls.out, simulation=False)
        cls.root = cls.out / "case"
        cls.original = evidence(cls.root)

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.mon = self.home / "mon"
        self.settings = self.home / "settings.json"
        self.stamp = watchdog.now().isoformat()
        self.configure()

    def tearDown(self):
        self.assertEqual(self.original, evidence(self.root))
        for folder in ("alerts", "runs", "watchdog", "resolutions"):
            for path in (self.mon / folder).glob("*.json"):
                if path.stem != "broken":
                    self.assertEqual(read(path)["decision_status"], "UNSIGNED")
                    self.assertEqual(path.stat().st_mode & 0o777, 0o444)

    def call(self, *args, code=0, module=monitor):
        with redirect_stdout(io.StringIO()) as output:
            actual = module.main(list(map(str, args)))
        self.assertEqual(actual, code, output.getvalue())
        return output.getvalue()

    def configure(self, root=None, **changes):
        settings = dict(read(self.out / "settings.json"), **changes)
        self.settings.write_text(json.dumps(settings))
        return json.loads(self.call("setup", root or self.root, "--hold", self.hold, "--settings", self.settings,
                                    "--dir", self.mon, *(["--new"] if self.mon.exists() else [])))

    def check(self, name, result, reason=None, stamp=None):
        code = 2 if result == "job_failed" else int(result not in ("normal", "trip_pending"))
        path = name if isinstance(name, Path) else self.out / (name + ".sqlite")
        row = json.loads(self.call("check", self.mon, "--snapshot", path, "--as-of", stamp or self.stamp, code=code))
        self.assertEqual(row["result"], result, row)
        if reason:
            self.assertEqual(row["reason"], reason, row)
        if result in watchdog.FAILURES:
            self.assertIsNone(row["observed_value"])
        return row

    def status(self):
        return json.loads(self.call("status", self.mon))

    def watch(self, code):
        return json.loads(self.call(self.mon, module=watchdog, code=code))

    def test_boundary_and_live_only(self):
        for name, value in (("normal", 94), ("boundary", 95), ("trip1", 96)):
            row = self.check(name, "trip_pending" if value > 95 else "normal")
            self.assertEqual(row["observed_value"], value)
            m = read(self.mon / row["manifest_ref"]["path"])
            self.assertEqual(list(m["invocations"]), ["live"])
            self.assertEqual(m["verdict"], "PASS")
            self.assertEqual(m["snapshot"]["opened_sha256"], row["snapshot_ref"]["sha256"])

    def test_decimal_direction(self):
        row = dict(operator=">", threshold=0.15, trip_condition="comparison_false")
        self.assertTrue(monitor.trips(row, Decimal("0.1500")))
        self.assertFalse(monitor.trips(row, Decimal("0.15000000000000001")))

    def test_distinct_and_interrupted(self):
        with patch.object(monitor, "execute", return_value=96):
            for _ in range(2):
                self.assertEqual(self.check("trip1", "trip_pending")["consecutive_trips"], 1)
            self.check("absent", "job_failed")
            self.assertEqual(self.check("trip2", "trip")["consecutive_trips"], 2)
            self.assertIn(["job_failed", "recovered"], self.status()["alerts"].values())

    def test_review_resolution(self):
        self.configure(consecutive_trips=1)
        with patch.object(monitor, "execute", side_effect=[96, 97, 94, 98, 96]):
            link = self.check("trip1", "trip")["alert_ref"]
            self.assertEqual(self.check("trip2", "trip")["alert_ref"], link)
            self.check("normal", "normal")
            self.assertEqual(self.check("trip3", "trip")["alert_ref"], link)
            alert = read(self.mon / link["path"])
            self.assertEqual(alert["review_request"]["quote"], monitor_demo.QUOTE)
            self.assertEqual(len(self.status()["alerts"]), 1)
            self.call("resolve", self.mon, alert["alert_id"], "--note", self.settings)
            self.assertNotEqual(self.check("trip1", "trip")["alert_ref"], link)

    def test_expiry_and_new_config(self):
        self.configure(expiry="2020-01-01")
        with patch.object(monitor, "execute", return_value=96):
            self.check("trip1", "trip_pending")
            self.configure(expiry="2020-01-01")
            self.check("trip2", "trip_pending")
            self.assertEqual(list(self.status()["alerts"].values()), [["review_due", "open"]])

    def test_relock_refreshes_open_notices(self):
        run = monitor_demo.Exercise()
        self.addCleanup(run.doCleanups)
        run.simulation = False
        run.setUp()
        run.root = shutil.copytree(self.root, self.home / "copy")
        self.configure(run.root, expiry="2020-01-01", consecutive_trips=1)
        with patch.object(monitor, "execute", return_value=96):
            first = self.check("trip1", "trip")
            run.put("stage5/stage5_conclusion_v2.md", monitor_demo.QUOTE + " Descriptive only.")
            run.review(review_identity.subjects(run.root, 5), n=2, stage=5)
            run.close(5)
            self.configure(run.root, expiry="2020-01-01", consecutive_trips=1)
            second = self.check("trip2", "trip")
            for key in ("alert_ref", "expiry_ref"):
                self.assertNotEqual(first[key], second[key])
            self.configure(run.root, expiry="2021-01-01", consecutive_trips=1)
            third = self.check("trip3", "trip")
            self.assertEqual(second["alert_ref"], third["alert_ref"])
            self.assertNotEqual(second["expiry_ref"], third["expiry_ref"])
            self.assertEqual(read(self.mon / third["expiry_ref"]["path"])["expiry"], "2021-01-01")

    def test_stale_future_and_older(self):
        with patch.object(monitor, "execute", return_value=95):
            self.check("normal", "normal")
        with patch.object(isolation, "canary") as canary:
            self.check("trip1", "job_failed", "as_of_invalid", "bad")
            self.check("trip1", "job_failed", "as_of_invalid", (watchdog.now()+timedelta(days=1)).isoformat())
            for hours in (24, 1):
                self.check("trip1", "stale", stamp=(watchdog.now()-timedelta(hours=hours)).isoformat())
            canary.assert_not_called()

    def edited(self, sql):
        path = self.home / "edited.sqlite"
        shutil.copyfile(self.out / "normal.sqlite", path)
        with closing(sqlite3.connect(path)) as db:
            db.executescript(sql)
        return path

    def test_schema_changes(self):
        with patch.object(isolation, "canary") as canary:
            for sql in ("DROP VIEW v; CREATE VIEW v AS SELECT 1", 'ALTER TABLE "a\'b" RENAME COLUMN secret TO s',
                        'DROP TABLE "a\'b"; CREATE TABLE "a\'b"(id TEXT PRIMARY KEY)',
                        'DROP TABLE "a\'b"; CREATE TABLE "a\'b"(id INTEGER PRIMARY KEY)'):
                self.check(self.edited(sql), "schema_change")
            canary.assert_not_called()

    def test_additions(self):
        path = self.edited('CREATE TABLE more(x); ALTER TABLE "a\'b" ADD COLUMN y; CREATE INDEX ix ON more(x)')
        self.assertGreaterEqual(len(self.check(path, "normal")["schema_note"]), 3)

    def test_unavailable_isolation(self):
        shim = self.home / "shim"
        shim.write_text('#!/bin/sh\nif [ "$1" = --version ]; then echo ok; exit; fi\n'
                        'while [ "$1" != -- ]; do shift || exit 1; done\nshift; exec "$@"')
        shim.chmod(0o755)
        actual = shutil.which
        for name in ("bwrap", "strace"):
            for value in (None, "/usr/bin/false", str(shim)):
                def lookup(tool, **kwargs):
                    return value if tool == name else actual(tool, **kwargs)
                with patch("shutil.which", lookup), patch.object(execution, "invoke") as invoke:
                    self.check("normal", "job_failed", "isolation_unavailable")
                    invoke.assert_not_called()
        self.assertEqual(len(self.status()["alerts"]), 1)

    def test_invalid_execution(self):
        invoke = execution.invoke
        for fault, reason in (("timeout", "timed_out"), ("nonzero", "execution_failed"),
                              ("blocked", "PROV_UNAUTHORIZED_READ"), ("trace", "PROV_TRACE_INCOMPLETE"),
                              ("error", "execution_failed")):
            def plant(*args):
                value, error = invoke(*args)
                inv = args[2]["invocations"]["live"]
                if fault == "timeout":
                    inv.update(timed_out=True, exit_code=None)
                elif fault == "nonzero":
                    inv["exit_code"] = 1
                elif fault == "blocked":
                    inv["blocked"].append({"class": "unauthorized", "path": "other"})
                elif fault == "trace":
                    inv["complete"] = False
                else:
                    error = "invalid"
                return value, error
            with patch.object(execution, "invoke", plant):
                self.check("normal", "job_failed", reason)

    def test_unusable_inputs(self):
        self.check("empty", "job_failed", "metric_unavailable")
        self.check(self.settings, "job_failed", "snapshot_invalid")
        path = self.edited("")
        for suffix in ("-wal", "-journal"):
            side = Path(str(path) + suffix)
            side.write_bytes(b"data")
            self.check(path, "job_failed", "snapshot_invalid")
            side.unlink()

    def test_hold_eligibility(self):
        row = watchdog.config(self.mon)["hold"]
        for key, value in (("status", "superseded"), ("metric", "unknown"), ("trip_condition", "manual"),
                           ("provenance_status", "unverified_v2")):
            self.assertIn(key, monitor.eligible(dict(row, **{key: value})))

    def test_invalid_setup(self):
        self.settings.write_text('{"unit":"proportion","metric_pointer":"/missing"}')
        for directory in (self.home / "bad", self.root / "gates/mon"):
            result = self.call("setup", self.root, "--hold", self.hold, "--settings", self.settings,
                               "--dir", directory, code=2)
            if directory.parent == self.home:
                for key in ("metric_pointer", "unit", "approval", "owner", "grace_hours"):
                    self.assertIn(key, result)
            else:
                self.assertFalse(directory.exists())

    def test_registration_and_mtimes(self):
        root = shutil.copytree(self.root, self.home / "copy", copy_function=shutil.copy)
        self.configure(root)
        path = root / "gates/holds/registered.json"
        shutil.copy(path, path.with_name("registered_v2.json"))
        self.check("normal", "job_failed", "config_outdated")
        self.configure(root)
        with patch.object(monitor, "execute", return_value=94):
            self.check("normal", "normal")
        path = root / "stage4/run_track_a.py"
        path.chmod(0o644)
        path.write_text("raise SystemExit")
        self.check("normal", "job_failed", "locked_evidence_changed")

    def test_watchdog_and_lock(self):
        fd = os.open(self.mon, os.O_DIRECTORY)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            self.call("check", self.mon, "--snapshot", "none", "--as-of", self.stamp, code=2)
            self.assertEqual(self.watch(1)["alert_ref"], self.watch(1)["alert_ref"])
        finally:
            os.close(fd)
        self.assertEqual(len(self.status()["alerts"]), 1)
        row = self.check("absent", "job_failed")
        self.assertEqual(self.watch(0)["last_result"], "job_failed")
        with patch.object(watchdog, "now", return_value=watchdog.now()+timedelta(hours=3)):
            self.assertEqual(self.watch(1)["result"], "missed_run")
        (self.mon / row["alert_ref"]["path"]).unlink()
        self.assertIn("runs/" + row["run_id"] + ".json", self.watch(1)["ignored"])

    def test_missed_run_with_reused_deadline(self):
        first = self.watch(1)
        old = Path(first["alert_ref"]["path"]).stem
        self.check("absent", "job_failed")
        self.assertEqual(self.status()["alerts"][old], ["missed_run", "recovered"])

        self.configure()
        second = self.watch(1)
        self.assertEqual(second["due"], first["due"])
        new = Path(second["alert_ref"]["path"]).stem
        self.assertNotEqual(new, old)
        self.assertEqual(self.watch(1)["alert_ref"], second["alert_ref"])
        alerts = self.status()["alerts"]
        self.assertEqual(alerts[old], ["missed_run", "recovered"])
        self.assertEqual(alerts[new], ["missed_run", "open"])

        # A later completion under another config cannot recover this miss.
        self.configure()
        self.check("absent", "job_failed")
        self.assertEqual(self.status()["alerts"][new], ["missed_run", "open"])

    def test_damaged_records(self):
        save(self.mon / "runs/broken.json", b"{")
        save(self.mon / "alerts/broken.json", b"{")
        row = self.check("absent", "job_failed")
        row.update(run_id="future", completed_at=(watchdog.now()+timedelta(days=2)).isoformat())
        save(self.mon / "runs/future.json", row)
        self.assertEqual(self.watch(0)["ignored"], ["alerts/broken.json", "runs/broken.json", "runs/future.json"])
        self.check("normal", "normal")
        self.assertEqual(self.status()["last_result"], "normal")

    def test_new_settings_preserve_recovery_and_review(self):
        self.check("absent", "job_failed")
        with patch.object(monitor, "execute", return_value=96):
            self.check("trip1", "trip_pending")
            link = self.check("trip2", "trip")["alert_ref"]
            self.configure()
            statuses = self.status()["alerts"].values()
            self.assertIn(["job_failed", "recovered"], statuses)
            self.assertIn(["trip", "open"], statuses)
            self.check("trip1", "trip_pending")
            self.assertEqual(self.check("trip2", "trip")["alert_ref"], link)

    def test_resolve_restarts_count(self):
        with patch.object(monitor, "execute", return_value=96):
            self.check("trip1", "trip_pending")
            link = self.check("trip2", "trip")["alert_ref"]
            self.call("resolve", self.mon, Path(link["path"]).stem, "--note", self.settings)
            self.assertEqual(self.check("trip3", "trip_pending")["consecutive_trips"], 1)

    def test_missing_run_and_unreadable_config(self):
        root = shutil.copytree(self.root, self.home / "moved")
        self.configure(root)
        root.rename(self.home / "elsewhere")
        self.check("trip1", "job_failed", "run_unavailable")
        self.assertEqual(self.watch(0)["last_result"], "job_failed")
        save(self.mon / "config_v3.json", b"{")
        self.call(self.mon, module=watchdog, code=2)

    def test_invalid_metric_types(self):
        for value in (None, True, "96", {}):
            self.settings.write_text(json.dumps({"answer": value}))
            with self.assertRaises(ValueError):
                monitor.metric(self.settings, "/answer")

    def test_unit_and_destination_conflicts(self):
        cfg = watchdog.config(self.mon)
        row = dict(cfg["hold"], owner="locked")
        options = dict(read(self.settings), notification_destination="external")
        rule = dict(rule=dict(inputs=dict(answer=dict(pointer="/answer", unit="proportion"))))
        output = self.root / "stage4/track_a_result.json"
        with self.assertRaisesRegex(ValueError, "notification_destination, owner, unit"):
            monitor.settings(options, row, output, rule)

    def test_import_boundaries(self):
        for module in (monitor, watchdog):
            tree = ast.parse(Path(module.__file__).read_text())
            names = {part for node in ast.walk(tree) if isinstance(node, (ast.ImportFrom, ast.Import))
                     for name in [getattr(node, "module", None) or "", *(n.name for n in node.names)]
                     for part in name.split(".")}
            self.assertFalse(names & {"requests", "http", "socket", "urllib", "smtplib", "sched", "subprocess"})
            if module == watchdog:
                self.assertFalse(names & {"monitor", "isolation", "execution", "tracks"})

    def test_simulated_exercise(self):
        self.out = self.home / "sim"
        self.hold = monitor_demo.build(self.out)
        self.mon = self.out / "mon"
        self.configure(self.out / "case", consecutive_trips=1)
        row = self.check("trip1", "trip")
        self.assertEqual(row["mode"], "SIMULATED")
        self.assertTrue(read(self.mon / row["alert_ref"]["path"])["message"].startswith("SIMULATION"))
