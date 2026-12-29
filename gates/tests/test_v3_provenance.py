"""Synthetic Stage 4 adversarial cases. No external data or services."""
import contextlib
import copy
import os
import re
import shutil
import sqlite3
import unittest
from pathlib import Path
from unittest.mock import patch

from gates import provenance as prov
from gates.common import ToolError, sha256_file
from gates.harness import evidence, isolation, tracks
from gates.harness.files import read, ref, save
from gates.tests.test_hardened_harness import SyntheticRun, PYTHON, R


def codes(rec):
    return {s["code"] for s in rec["stage4"]["provenance"]["signals"]}


def requires_sandbox(cls):
    try:
        isolation.canary(Path.cwd())
    except ToolError as exc:
        if os.environ.get("GATES_REQUIRE_SANDBOX") == "1":
            raise
        return unittest.skip(str(exc))(cls)
    return cls


EXEC = 'execve("/bin/test", ["test"], 0x0) = 0\n'
OPEN = 'openat(AT_FDCWD</work>, "input/data.sqlite", O_RDONLY) = 3</work/input/data.sqlite>\n'
END = '+++ exited with 0 +++\n'


class Parser(unittest.TestCase):
    def test_trace_completeness(self):
        clean = EXEC + OPEN + END
        self.assertTrue(prov.parse_traces({"1": clean}, "/bin/test")["complete"])
        for trace in ("", EXEC + END, EXEC + OPEN, clean[:-2], OPEN + END,
                      EXEC + OPEN + "clone() = 45\n" + END,
                      EXEC + OPEN + "openat( <unfinished ...>\n" + END,
                      EXEC + OPEN + "io_uring_setup(2, {}) = 4\n" + END,
                      EXEC + OPEN + "garbage\n" + END):
            with self.subTest(trace=trace):
                self.assertFalse(prov.parse_traces({"1": trace}, "/bin/test")["complete"])
        self.assertFalse(prov.parse_traces({}, "/bin/test")["complete"])


@requires_sandbox
class Execution(SyntheticRun, unittest.TestCase):
    def manifest(self, rec, track="track_a"):
        return prov.load(self.root / "gates/provenance" / rec["attempt_id"] / (track + ".json"))

    def assert_tracees_exited(self, rec):
        for inv in self.manifest(rec)["invocations"].values():
            trace = (self.root / inv["trace"]["path"]).read_text()
            pids = re.findall(r"^=== pid (\d+) ===$", trace, re.M)
            self.assertTrue(pids)
            for pid in pids:
                status = Path("/proc") / pid / "status"
                try:
                    state = status.read_text()
                except FileNotFoundError:
                    continue
                self.assertRegex(state, r"State:\s+Z", f"surviving tracee {pid}")

    def test_permanent_altered_snapshot_identical_answer(self):
        """Permanent regression. Do not delete or weaken."""
        self.tracks()
        altered = self.home / "altered.sqlite"
        shutil.copyfile(self.home / "db", altered)
        with contextlib.closing(sqlite3.connect(altered)) as db:
            db.executescript("""INSERT INTO "a'b" VALUES(2, 'ignored');""")
        with patch("gates.harness.execution.snapshot_source",
                   lambda path, track: altered if track == "track_b" else path):
            rec = self.gate(4, 1)
        result = rec["stage4"]
        self.assertEqual(result["parity"]["verdict"], "PASS")
        self.assertEqual(result["provenance"]["verdict"], "FAIL")
        self.assertEqual(result["provenance"]["signals"], [
            dict(code="PROV_SNAPSHOT_MISMATCH", track="track_b", invocations=["live"], subject="input/data.sqlite")])
        self.assertEqual(self.manifest(rec, "track_b")["snapshot"]["opened_sha256"], sha256_file(altered))
        self.cli("lock", 4, "--by", "parent", code=2)
        for name in ("stage4/lock.json", "gates/stage4_lock.json"):
            self.assertFalse((self.root / name).exists())
        self.close(4)

    def test_pure_signals_and_strict_schema(self):
        self.tracks()
        rec = self.gate(4)
        m = self.manifest(rec)
        ids = dict(execution_id=rec["attempt_id"], mode=rec["mode"], workflow_version=rec["workflow_version"],
                   stage3_lock=m["stage3_lock"], snapshot_sha256=m["snapshot"]["expected_sha256"],
                   sources={s["path"]: s["reviewed_sha256"] for s in m["sources"]},
                   outputs={k: v["output"]["sha256"] for k, v in m["invocations"].items()})
        self.assertEqual(prov.evaluate(m, ids), [])
        trace = {"1": EXEC + OPEN + "clone() = 2\n" + END, "2": "fork() = 3\n" + END,
                 "3": 'open("/alternate.db", O_RDONLY) = 4</alternate.db>\n' + END}
        parsed = prov.parse_traces(trace, "/bin/test")
        self.assertTrue(parsed["complete"])
        rows = prov.classify(parsed, self.root, {"/work/input/data.sqlite": "snapshot"}, [], "track_a")
        for code, change in (
                ("SNAPSHOT_MISMATCH", lambda x: x["snapshot"].update(before_sha256="0"*64)),
                ("UNAUTHORIZED_READ", lambda x: x["invocations"]["live"].update(rows)),
                ("NO_SNAPSHOT_OPEN", lambda x: x["invocations"]["live"].update(reads=[])),
                ("SOURCE_MISMATCH", lambda x: x["sources"][0].update(staged_sha256="0"*64)),
                ("OUTPUT_MISMATCH", lambda x: x["invocations"]["live"].update(written=False)),
                ("TRACE_INCOMPLETE", lambda x: x["invocations"]["live"].update(complete=False)),
                ("LOCK_MISMATCH", lambda x: x["stage3_lock"].update(path="stage3/lock_v2.json"))):
            other = copy.deepcopy(m)
            change(other)
            self.assertEqual([s["code"] for s in prov.evaluate(other, ids)], ["PROV_" + code])
        for change in (lambda x: x.update(extra=True), lambda x: x["snapshot"].pop("opened_sha256"),
                       lambda x: x["invocations"]["fixture"].update(extra=True)):
            other = copy.deepcopy(m)
            change(other)
            with self.assertRaises(ValueError):
                prov.validate(other)
        with self.assertRaises(ValueError):
            prov.load(save(self.home / "duplicate", b'{"schema":1,"schema":2}'))

    def test_absolute_relative_cross_track_symlink_and_descendant_reads(self):
        alt = str(self.home / "db")
        saved = str(self.root / "stage4/track_b_result.json")
        self.tracks()
        for path in (alt, saved, "stage4/track_b_result.json", "stage4/track_b.R", "input/__pycache__/a.json"):
            with self.subTest(path=path), self.fork_run():
                cache = self.root / "input/__pycache__"
                cache.mkdir()
                self.put("input/__pycache__/a.json", {"answer": 1})
                self.put("stage4/run_track_a.py", f"""
try: open({path!r})
except OSError: pass
else: raise AssertionError("visible")
""" + PYTHON)
                rec = self.gate(4, 1)
                self.assertEqual(codes(rec), {"PROV_UNAUTHORIZED_READ"})
                self.assertTrue(self.manifest(rec)["invocations"]["live"]["blocked"])
        for script in (
                f'import os; os.symlink({alt!r}, "db")\ntry: open("db")\nexcept OSError: pass',
                f'import subprocess; subprocess.call(["sh","-c", "python3 -c \\"open(\'{alt}\')\\"; true"])',
                f"""import os
if not os.fork():
    os.setsid()
    if not os.fork():
        try: open({alt!r})
        except OSError: os._exit(0)
    os.wait()
    os._exit(0)
os.wait()"""):
            with self.subTest(script=script), self.fork_run():
                self.put("stage4/run_track_a.py", script + "\n" + PYTHON)
                rec = self.gate(4, 1)
                self.assertIn("PROV_UNAUTHORIZED_READ", codes(rec))
                self.assert_tracees_exited(rec)
        self.put("stage4/track_b.R", 'try(readLines("stage4/track_a.sql"),silent=TRUE)\n' + R)
        self.assertEqual(codes(self.gate(4, 1)), {"PROV_UNAUTHORIZED_READ"})

    def test_ungranted_input_and_source_symlink(self):
        self.tracks()
        with self.fork_run():
            self.put("input/extra.csv", "answer")
            self.assertIn("undeclared input", str(self.gate(4, 1)))
        script = self.root / "stage4/run_track_a.py"
        script.unlink()
        script.symlink_to(self.home / "db")
        self.assertEqual(self.gate(4, 1)["stage4"]["provenance"]["verdict"], "NOT_RUN")

    def test_no_open_and_independent_verdicts(self):
        self.tracks()
        no_read = PYTHON.replace('assert Path("input/data.sqlite").read_bytes().startswith(b"SQLite")', "pass")
        for script, parity, expected in (
                (no_read, "PASS", {"PROV_NO_SNAPSHOT_OPEN"}),
                (no_read + '\ntry: open("input/data.sqlite")\nexcept OSError: pass', "PASS",
                 {"PROV_NO_SNAPSHOT_OPEN", "PROV_UNAUTHORIZED_READ"}),
                (no_read.replace('"edge":{"answer":1', '"edge":{"answer":2'), "FAIL", {"PROV_NO_SNAPSHOT_OPEN"}),
                (PYTHON.replace('"edge":{"answer":1', '"edge":{"answer":2'), "FAIL", set())):
            with self.subTest(parity=parity, expected=expected), self.fork_run():
                self.put("stage4/run_track_a.py", script)
                rec = self.gate(4, 1)
                self.assertEqual(rec["stage4"]["parity"]["verdict"], parity)
                self.assertEqual(codes(rec), expected)
                self.assertEqual(rec["stage4"]["provenance"]["verdict"], "FAIL" if expected else "PASS")

    def test_saved_outputs_and_rename(self):
        self.tracks(tolerance=True)
        for value in (2, 1.005):
            with self.fork_run():
                for t in prov.TRACKS:
                    self.put(f"stage4/{t}_result.json", {"answer": value})
                rec = self.gate(4, 1)
                self.assertEqual(codes(rec), {"PROV_OUTPUT_MISMATCH"})
                self.assertEqual(rec["stage4"]["parity"]["verdict"], "PASS")
                self.assertIn("live replay", str(rec))
        for action, code in (("os.rename", 0), ("os.symlink", 1)):
            with self.fork_run():
                script = PYTHON.replace('Path(os.environ["HARNESS_LIVE_OUT"])', 'Path("temp")').replace(
                    'sys.exit()', f'{action}("/work/temp", os.environ["HARNESS_LIVE_OUT"])\n    sys.exit()')
                self.put("stage4/run_track_a.py", script)
                rec = self.gate(4, code)
                if code:
                    self.assertIn("PROV_OUTPUT_MISMATCH", codes(rec))

    def test_environment_read_only_wal_and_network(self):
        db = self.home / "db"
        with contextlib.closing(sqlite3.connect(db)) as conn:
            conn.execute("pragma journal_mode=wal")
        self.root = self.home / "wal"
        self.cli("init", "--brief", self.note, "--db", db, "--case-id", "wal")
        self.put("stage1/stage1_decision.md", "Consider waiting.")
        self.tracks(python="""
import os, socket, sqlite3
assert not set(os.environ) & {"LD_PRELOAD", "PYTHONPATH", "R_PROFILE", "BASH_ENV", "SECRET"}
assert socket.socket().connect_ex(("192.0.2.1",80)) != 0
if "HARNESS_LIVE_OUT" in os.environ:
    for path in ("stage4/run_track_a.py", "input/data.sqlite"):
        try: open(path, "w")
        except OSError: pass
        else: raise AssertionError("writable")
    sqlite3.connect("input/data.sqlite").execute("SELECT * FROM v").fetchall()
else:
    assert not os.path.exists("input/data.sqlite")
""" + PYTHON)
        for name in ("strace", "bwrap"):
            self.put(self.home / name, "#!/bin/sh\nexit 3").chmod(0o755)
        with patch.dict(os.environ, PATH=str(self.home) + ":" + os.environ["PATH"], LD_PRELOAD="",
                        PYTHONPATH="bad", R_PROFILE="bad", BASH_ENV="bad", SECRET="bad"):
            self.gate(4)
        self.assertEqual(sha256_file(db), sha256_file(self.root / "input/data.sqlite"))

    def test_tools_fail_closed(self):
        self.tracks()
        shim = self.put(self.home / "shim", '#!/bin/sh\nif [ "$1" = --version ]; then echo ok; exit; fi\n'
                        'while [ "$1" != -- ]; do shift || exit 1; done\nshift; exec "$@"')
        shim.chmod(0o755)
        actual = shutil.which
        for name in ("bwrap", "strace"):
            for value in (None, "/usr/bin/false", str(shim)):
                def lookup(tool, **kwargs):
                    return value if tool == name else actual(tool, **kwargs)
                with self.subTest(name=name, value=value), patch("shutil.which", lookup), patch(
                        "gates.harness.tracks.invoke") as invoke:
                    self.assertEqual(self.gate(4, 2)["verdict"], "TOOL_ERROR")
                    invoke.assert_not_called()

    def test_timeout_grandchild(self):
        self.tracks(python='import subprocess; subprocess.run(["sh","-c","sleep 30"])\n' + PYTHON)
        with patch.dict(os.environ, HARNESS_TRACK_TIMEOUT="0.25"):
            rec = self.gate(4, 1)
            self.assertIn("timed out after", str(rec))
            self.assertNotIn("PROV_TRACE_INCOMPLETE", codes(rec))
            self.assert_tracees_exited(rec)

    def test_replay_history_and_supersession(self):
        self.tracks()
        first = self.gate(4)
        directory = self.root / "gates/provenance"
        def snapshot():
            return {p: (sha256_file(p), p.stat().st_mtime_ns) for p in evidence.files(directory)}
        before = snapshot()
        self.assertEqual(len(before), 10)
        self.cli("verify", 4)
        self.cli("lock", 4, "--by", "parent")
        self.cli("status", code=1)
        self.gate(5, 1)
        self.assertEqual(before, snapshot())
        for name in ("track_a.json", "track_a.live.strace", "track_b.fixture.output.json"):
            with self.fork_run():
                target = self.root / "gates/provenance" / first["attempt_id"] / name
                target.chmod(0o644)
                target.write_bytes(target.read_bytes() + b"x")
                target.chmod(0o444)
                self.cli("verify", 4, code=2)
                self.cli("lock", 4, "--by", "parent", code=2)
        with self.fork_run():
            (self.root / "gates/provenance/orphan").mkdir()
            self.assertIn("orphaned provenance", self.cli("verify", 4, code=2))
        with self.fork_run():
            self.put("stage4/run_track_a.py", PYTHON + "# changed")
            self.assertIn("PROV_SOURCE_MISMATCH", self.cli("verify", 4, code=2))
        with self.fork_run():
            self.put("stage3/stage3_fixtures_v2.py", "# updated")
            subjects = [self.root / "stage3" / name for name in (
                "stage3_design.md", "fixtures.json", "stage3_fixtures_v2.py")]
            self.review(subjects, n=2)
            self.close(3)
            self.assertIn("PROV_LOCK_MISMATCH", self.cli("verify", 4, code=2))
        second = self.gate(4)
        self.assertNotEqual(first["attempt_id"], second["attempt_id"])
        self.assertTrue(before.items() <= snapshot().items())
        evidence.history(self.root)

    def test_modified_script_after_review(self):
        self.tracks()
        subjects = [ref(self.root, p) for p in (self.root / "stage4").iterdir()]
        save(self.root / "gates/reviews/stage4.json", dict(subjects=subjects))
        self.put("stage4/track_b.R", R + "# changed after review")
        rec = self.gate(4, 1)
        self.assertEqual(codes(rec), {"PROV_SOURCE_MISMATCH"})
        self.cli("lock", 4, "--by", "parent", code=2)

    def test_missing_and_truncated_execution_trace(self):
        self.tracks()
        original = isolation.traces
        for missing in (True, False):
            def damage(tmp):
                parts = original(tmp)
                if (tmp / "code").exists():
                    if missing:
                        return {}
                    pid = next(iter(parts))
                    parts[pid] = parts[pid][:-5]
                return parts
            with self.subTest(missing=missing), patch.object(isolation, "traces", damage):
                rec = self.gate(4, 1)
                self.assertIn("PROV_TRACE_INCOMPLETE", codes(rec))
                self.assertEqual(rec["stage4"]["parity"]["verdict"], "PASS")

    def test_cached_output_without_writer(self):
        # The malicious track accepts the planted file and never writes the result.
        script = PYTHON.replace('assert not Path("stage4/track_a_result.json").exists()', '')
        self.tracks(python=script.replace('Path(os.environ["HARNESS_LIVE_OUT"]).write_text', 'str'))
        original = isolation.command
        def plant(tools, tmp, mounts, binds, payload, fd=None):
            if fd is not None:
                (tmp / "work/stage4/track_a_result.json").write_text('{"answer":1}')
            return original(tools, tmp, mounts, binds, payload, fd)
        with patch.object(isolation, "command", plant):
            self.assertEqual(codes(self.gate(4, 1)), {"PROV_OUTPUT_MISMATCH"})

    def test_changed_during_execution(self):
        self.tracks()
        original = tracks.invoke
        def mutate(*args):
            result = original(*args)
            self.put("stage4/run_track_a.py", PYTHON + "# edit")
            return result
        with patch.object(tracks, "invoke", mutate):
            rec = self.gate(4, 1)
        self.assertIn("PROV_SOURCE_MISMATCH", codes(rec))
        self.assertIn("unchanged during gate", [c["check"] for c in rec["checks"] if c["status"] == "FAIL"])
