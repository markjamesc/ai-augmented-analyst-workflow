"""Synthetic run directories only. No case data or external services."""
import contextlib
import io
import json
import os
import shutil
import sqlite3
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from gates import sensitivity, fragility, lock_mode, review_identity
from gates.common import sha256_file
from gates.harness import catalog, evidence
from gates.harness.__main__ import main
from gates.harness.files import next_path, read

PYTHON = """
import json, os, sys
from pathlib import Path
assert not Path("stage3").exists()
assert not Path("stage4/track_a_result.json").exists()
if len(sys.argv) == 1:
    assert Path("input/data.sqlite").read_bytes().startswith(b"SQLite")
    assert "HARNESS_FIXTURES" not in os.environ
    Path(os.environ["HARNESS_LIVE_OUT"]).write_text('{"answer":1}')
    sys.exit()
assert json.load(open(os.environ["HARNESS_FIXTURES"])) == {"fixtures":[{"id":"edge","inputs":[1]}]}
assert sys.argv[1:] == ['--fixtures', os.environ['HARNESS_FIXTURES'],
                        '--fixture-out', os.environ['HARNESS_FIXTURE_OUT']]
assert Path(os.environ['HARNESS_FIXTURES']).is_absolute()
assert Path('stage4/track_a.sql').exists()
Path('scratch-marker').touch()
(Path(os.environ['HARNESS_FIXTURE_OUT'])/'a.json').write_text('{"edge":{"answer":1}}')
"""
R = """
args <- commandArgs(trailingOnly=TRUE)
if (!length(args)) {
    stopifnot(length(readBin("input/data.sqlite", "raw", n=1)) == 1)
    writeLines('{"answer":1}', Sys.getenv("HARNESS_LIVE_OUT"))
    quit()
}
stopifnot(identical(args, c("--fixtures", Sys.getenv("HARNESS_FIXTURES"),
                          "--fixture-out", Sys.getenv("HARNESS_FIXTURE_OUT"))))
stopifnot(!file.exists("scratch-marker"))
writeLines('[{"id":"edge","answer":1}]', file.path(args[4], "b.json"))
"""


class SyntheticRun:
    def workspace(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        reviewers = []
        for tool in ("claude", "codex"):
            reviewers.append(tool)
            shim = self.home / tool
            shim.write_text('#!/bin/sh\nif [ "$#" -eq 0 ]; then cat; else printf "%s\\n" "$1"; fi\n')
            shim.chmod(0o755)
        self.design_tool, self.track_tool = reviewers
        self.root = self.home / "case"
        self.note = self.home / "brief"

    def setUp(self):
        self.workspace()
        self.note.write_text("Require 95% in June 2026.")
        db = self.home / "db"
        with contextlib.closing(sqlite3.connect(db)) as c:
            c.executescript("""CREATE TABLE "a'b"(id INTEGER PRIMARY KEY, secret TEXT UNIQUE);
                             INSERT INTO "a'b" VALUES(1,'HIDDEN');
                             CREATE VIEW v AS SELECT * FROM "a'b";""")
        self.cli("init", "--brief", self.note, "--db", db, "--case-id", "c01")
        self.put("stage1/stage1_decision.md", "Consider waiting. Required field: id")

    # These fixtures describe the released 3.0 contracts, including optional ranges.
    fixture_version = "v3.0.0"

    def cli(self, action, *args, code=0):
        if action == "init" and self.fixture_version and not getattr(self, "_version_pinned", False):
            for module in ("harness.files", "provenance"):
                pin = patch("gates." + module + ".WORKFLOW_VERSION", self.fixture_version)
                pin.start()
                self.addCleanup(pin.stop)
            self._version_pinned = True
        # A failed review prints recovery instructions, so locate this attempt before it starts.
        trace_error = None
        if action == "tool-run" and "--strace" in args and "--name" in args:
            name = args[args.index("--name") + 1]
            trace_error = next_path(self.root / "logs" / (name + ".json")).with_suffix(".stderr")
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            result = main([action, str(self.root), *map(str, args)])
        if (trace_error and result != code and trace_error.is_file()
                and os.environ.get("GATES_REQUIRE_SANDBOX") != "1"
                and "PTRACE_TRACEME: Operation not permitted" in trace_error.read_text(errors="replace")):
            self.skipTest("Track capture unavailable: kernel denied ptrace")
        if (action == "gate" and args[0] == 4 and result == 2
                and "PTRACE_TRACEME: Operation not permitted" in out.getvalue()
                and os.environ.get("GATES_REQUIRE_SANDBOX") != "1"):
            self.skipTest("Stage 4 isolation unavailable: kernel denied ptrace")
        self.assertEqual(result, code, out.getvalue())
        return out.getvalue()

    def put(self, name, data):
        path = self.root / name
        path.write_text(data if isinstance(data, str) else json.dumps(data))
        return path

    def gate(self, stage, code=0, *args):
        try:
            review_identity.validate(self.root, stage, time.time_ns())
        except (ValueError, KeyError, OSError, TypeError):
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                main(["identity", str(self.root), "--stage", str(stage), "--builder-tool", "builder",
                      "--builder-model", "builder-model"])
        return json.loads(self.cli("gate", stage, *args, code=code))

    def close(self, stage):
        self.gate(stage)
        actor = lock_mode.SIM_LOCK if lock_mode.mode(self.root) == "SIMULATED" else "stakeholder"
        if stage == 5:
            self.assertIn("sign-off", self.cli("lock", 5, "--by", actor, "--approval", "Approved", code=2))
            self.cli("signoff", "--file", self.put(self.home / "reply", "signed off"))
        self.cli("lock", stage, "--by", actor if stage in (1, 2, 5) else "parent", "--approval", "Approved")

    def advisor(self, note):
        # A verbatim copy of the input is a brief citation, not an executive instruction.
        tag = "[BRIEF] " if note == (self.root / "input/brief.md").read_text() else "[STAKEHOLDER] "
        value = note.split()[1].rstrip(".") if note.startswith("Use ") else "None"
        return ("Frame A [BRIEF] Consider waiting.\nRecommend A\nChoice A: Consider waiting.\n"
                + "\n".join(line if line.startswith("PARAM ") else tag + line
                            for line in note.splitlines())
                + f"\nFrame: A — Consider waiting.\nNumbers: {value}\nExclusions: None\n"
                  "Confirm to lock: Does this match what you want to lock?")

    def stakeholder(self, stage):
        path = self.note
        if stage == 1:
            path = self.put(self.home / "round", self.advisor(self.note.read_text()))
        self.cli("stakeholder", stage, "--file", path)

    def framing(self):
        self.stakeholder(1)
        self.close(1)
        self.cli("catalog")
        self.put("stage2/stage2_question.md", "Use 95% in June 2026?")
        self.stakeholder(2)

    def design(self):
        self.framing()
        self.close(2)
        self.cli("feasibility")
        return self.design_files()

    def design_files(self):
        return [self.put("stage3/stage3_design.md", "Threshold stage4/track_a.sql stage4/run_track_a.py stage4/track_b.R"),
                self.put("stage3/fixtures.json", {"fixtures": [{"id": "edge", "inputs": [1], "expected": {"answer": 1}}]}),
                self.put("stage3/stage3_fixtures.py", "# synthetic"),
                self.put("stage3/adversarial.json", sensitivity.DEFAULT),
                self.put("stage3/plausible_ranges.json", fragility.DEFAULT)]

    def packet_reply(self, stage, body):
        if read(self.root / "run_start.json").get("review_protocol"):
            body += f"\nCHECKS {review_identity.CHECKS[stage]}\nEND_REVIEW {sha256_file(self.note)}"
        return body

    def review(self, subjects, n=1, verdict="PASS", stage=3, tool=None, capture=True, detail=""):
        tool = tool or self.design_tool
        label = "review" if stage == 3 else "critique"
        suffix = "" if n == 1 else f"_v{n}"
        body = f"VERDICT: {verdict}\n" + detail + "\n".join(map(sha256_file, subjects))
        body = self.packet_reply(stage, body)
        time.sleep(.005)
        if capture:
            self.cli("review", "--stage", stage, "--tool", tool, "--prompt", self.note,
                     "--model", "fake", "--effort", "high", "--", self.home / tool, body)
        return self.put(f"stage{stage}/stage{stage}_{tool}_{label}{suffix}.md", body)

    def tracks(self, python=PYTHON, r=R, manifest=True, tolerance=False):
        subjects = self.design()
        if tolerance:
            subjects[0].write_text(subjects[0].read_text() + "\nTOLERANCE answer 0.01 rounding")
        self.review(subjects)
        self.close(3)
        self.put("stage4/track_a.sql", "SELECT 1")
        self.put("stage4/run_track_a.py", python)
        self.put("stage4/track_b.R", r)
        for t in "ab":
            self.put(f"stage4/track_{t}_result.json", {"answer": 1})
        self.capture_track_review("VERDICT: PASS\nsynthetic review")
        if manifest:
            self.put("stage4/runners.json", {
                "track_a": {"cmd": ["python3", "stage4/run_track_a.py"], "results": "a.json"},
                "track_b": {"cmd": ["Rscript", "stage4/track_b.R"], "results": "b.json"}})

    def capture_track_review(self, body):
        # Some test containers deny ptrace. Exercise the same argv and real CLI
        # shim there, substituting only the tracer in this temporary test PATH.
        probe = subprocess.run(["strace", "true"], capture_output=True)
        if probe.returncode and b"Operation not permitted" in probe.stderr:
            tracer = self.home / "strace"
            tracer.write_text('#!/bin/sh\necho "synthetic trace" > "$6"\nshift 6\nexec "$@"\n')
            tracer.chmod(0o755)
        with patch.dict(os.environ, PATH=str(self.home) + os.pathsep + os.environ["PATH"]):
            self.cli("tool-run", "--name", "track_b_codex", "--prompt", self.note, "--model", "fake",
                     "--effort", "high", "--strace", "--", self.home / self.track_tool, self.packet_reply(4, body))

    @contextlib.contextmanager
    def fork_run(self):
        original = self.root
        with tempfile.TemporaryDirectory(dir=self.home) as tmp:
            self.root = shutil.copytree(original, Path(tmp) / "branch")
            try:
                yield
            finally:
                self.root = original


class Harness(SyntheticRun, unittest.TestCase):
    def test_missing_mode_is_real_and_truthy_strings_are_invalid(self):
        self.assertEqual(lock_mode.mode(self.home), "REAL")
        self.put(self.home / "run_start.json", {})
        self.assertEqual(lock_mode.mode(self.home), "REAL")
        self.put(self.home / "run_start.json", {"simulation_mode": "true"})
        with self.assertRaisesRegex(ValueError, "boolean"):
            lock_mode.mode(self.home)

    def test_stage_two_rehearsal_cannot_lock_real_run(self):
        for stage, kind in (("1", "live"), ("2", "rehearsal")):
            (self.home / f"artifacts/stage{stage}").mkdir(parents=True)
            self.put(self.home / f"artifacts/stage{stage}/conversation.json", {"mode": "REAL", "run_kind": kind})
        with self.assertRaisesRegex(ValueError, "rehearsal"):
            lock_mode.check(self.home, "2", "stakeholder", "REAL", "Locked")

    def test_stakeholder_go_ahead_lock_passes_advisor(self):
        self.stakeholder(1)
        self.gate(1)
        self.cli("lock", 1, "--by", "stakeholder", "--approval", "Go ahead, locked.")

    def test_simulation_is_fixed_at_init(self):
        token = "SIMULATED_STAKEHOLDER_LOCK"
        self.assertIs(read(self.root / "run_start.json")["simulation_mode"], False)
        self.stakeholder(1)
        self.gate(1)
        self.assertIn("forbidden", self.cli("lock", 1, "--by", token, "--approval", "Approved", code=2))
        self.root = self.home / "test-run"
        self.cli("init", "--simulation", "--brief", self.note, "--db", self.home / "db", "--case-id", "sim")
        self.put("stage1/stage1_decision.md", "Consider waiting. Required field: id")
        self.stakeholder(1)
        self.assertEqual(self.gate(1)["mode"], "SIMULATED")
        self.cli("lock", 1, "--by", "stakeholder", "--approval", "Approved", code=2)
        self.cli("lock", 1, "--by", token, "--approval", "Approved")
        self.assertEqual(read(self.root / "stage1/lock.json")["mode"], "SIMULATED")
        start = self.root / "run_start.json"
        start.chmod(0o644)
        self.put(start, dict(read(start), simulation_mode=False)).chmod(0o444)
        self.cli("verify", 1, code=2)

    def test_optional_brief(self):
        for expected in (self.note.read_bytes(), b""):
            if not expected:
                self.root = self.home / "without_brief"
                self.cli("init", "--db", self.home / "db", "--case-id", "c02")
            brief = self.root / "input/brief.md"
            self.assertEqual(brief.read_bytes(), expected)
            self.assertEqual(brief.stat().st_mode & 0o777, 0o444)
            self.assertEqual(read(self.root / "run_start.json")["inputs"]["brief.md"], sha256_file(brief))

    def test_bytecode_ignored(self):
        self.stakeholder(1)
        before = self.gate(1)["inputs"]
        directory = self.root / "stage1"
        (directory / "__pycache__").mkdir()
        for name in ("__pycache__/notes.md", "module.pyc", "module.pyo"):
            self.put(f"stage1/{name}", "54.3%")
        self.assertEqual(list(evidence.files(directory)), [directory / "stage1_decision.md"])
        self.assertEqual(self.gate(1)["inputs"], before)
        (directory / "link").symlink_to(self.note)
        with self.assertRaisesRegex(ValueError, "symlink"):
            list(evidence.files(directory))

    def test_simulation_end_to_end(self):
        self.root = self.home / "simulation"
        self.cli("init", "--simulation", "--brief", self.note, "--db", self.home / "db", "--case-id", "sim")
        self.put("stage1/stage1_decision.md", "Consider waiting. Required field: id")
        self.test_end_to_end()
        self.assertEqual(read(self.root / "stage5/lock.json")["mode"], "SIMULATED")
        self.assertEqual(read(self.root / "gates/holds/registered.json")["mode"], "SIMULATED")

    def test_declared_tolerance(self):
        self.tracks(r=R.replace('answer":1', 'answer":1.005'), tolerance=True)
        self.put("stage4/track_b_result.json", {"answer": 1.005})
        self.close(4)

    def test_symlinked_gate_directories(self):
        for name in ("provenance", "reviews", "feasibility"):
            path = self.root / "gates" / name
            path.symlink_to(self.home)
            self.assertIn("symlink", self.cli("status", code=2))
            path.unlink()

    def test_end_to_end(self):
        self.tracks()
        self.close(4)
        stage4 = read(self.root / "gates/stage4_gate.json")["stage4"]
        for key in ("parity", "provenance"):
            self.assertEqual(stage4[key]["verdict"], "PASS")
        self.assertFalse((self.root / "scratch-marker").exists())
        self.cli("fragility")
        self.cli("holds")
        subjects = [self.root / "stage5/fragility.json", self.root / "stage5/holds.json",
                    self.put("stage5/stage5_conclusion.md", "Wait."),
                    self.put("stage5/stage5_submission.json", {"decision": "wait"})]
        self.gate(5, 1)
        self.review(subjects, stage=5)
        self.close(5)
        before = {p: (sha256_file(p), p.stat().st_mtime_ns) for p in evidence.files(self.root)}
        self.cli("verify", 5)
        self.cli("status")
        self.assertEqual(before, {p: (sha256_file(p), p.stat().st_mtime_ns) for p in evidence.files(self.root)})
        self.assertEqual(read(self.root / "stage4/lock.json")["lock_kind"], "parent")
        (self.root / "logs/reviews/stage5_claude.stdout").unlink()
        self.assertIn("stage5_*.stdout", self.cli("status", code=1))

    def test_attempt_and_lock(self):
        self.cli("lock", 1, "--by", "stakeholder", "--approval", "Approved", code=2)
        self.gate(1, 1)
        self.stakeholder(1)
        self.gate(1, 0, "--attempt", "abc")
        path = self.root / "gates/stage1_gate_v2.json"
        self.assertEqual(path.stat().st_mode & 0o777, 0o444)
        self.assertEqual(read(path)["supersedes"]["sha256"], sha256_file(self.root / "gates/stage1_gate.json"))
        self.assertEqual(read(self.root / "gates/attempts/abc.json")["receipt_sha256"], sha256_file(path))
        self.cli("verify", 1, "--attempt", "abc")
        self.cli("gate", 1, "--attempt", "abc", code=2)
        self.cli("lock", 1, "--by", "stakeholder", "--approval", "Approved")
        self.cli("lock", 1, "--by", "stakeholder", "--approval", "Approved", code=2)
        lock = read(self.root / "stage1/lock.json")
        self.assertEqual(lock["artifacts"], read(path)["inputs"])
        self.assertEqual(lock["receipt"]["sha256"], sha256_file(path))
        self.put("stage1/stage1_decision_v2.md", "Repair. Consider waiting.")
        self.close(1)
        self.assertTrue((self.root / "stage1/lock_v2.json").exists())
        self.assertIn("lock_1 ", (self.root / "timings.log").read_text())

    def test_forgery(self):
        self.put("gates/stage1_gate.json", {"checked_by": "Gate Runner", "verdict": "PASS"}).chmod(0o444)
        self.cli("verify", 1, code=2)
        self.gate(2, 1)

    def test_receipt_hash(self):
        self.framing()
        p = self.root / "gates/stage1_gate.json"
        p.chmod(0o644)
        p.write_text(p.read_text()+" ")
        p.chmod(0o444)
        self.cli("verify", 1, code=2)
        self.gate(2, 1)

    def test_catalog(self):
        queries = []
        connect = sqlite3.connect

        def traced(*args, **kwargs):
            self.assertTrue(args[0].endswith("?mode=ro&immutable=1"))
            conn = connect(*args, **kwargs)
            conn.set_trace_callback(queries.append)
            return conn

        with patch("gates.harness.catalog.sqlite3.connect", traced):
            self.framing()
        self.assertEqual(queries[0], "PRAGMA query_only=ON")
        self.assertEqual({q for q in queries if not q.startswith("PRAGMA")},
                         {"SELECT type, name, tbl_name, sql FROM sqlite_master ORDER BY type, name"})
        text = (self.root / "stage2/stage2_catalog.json").read_text()
        self.assertIn("secret", text)
        for value in ("row_count", "HIDDEN", "distribution"):
            self.assertNotIn(value, text)
        self.gate(2)
        check = subprocess.run(["python3", "-m", "gates.harness", "verify", self.root, "2"],
                               capture_output=True, text=True)
        self.assertEqual(check.returncode, 0, check.stderr)
        self.assertIn("PASS", check.stdout)

    def test_bad_profile(self):
        self.framing()
        for key in ("row_count", "date_window_counts", "distribution"):
            with self.subTest(key=key), self.fork_run():
                data = read(self.root / "stage2/stage2_catalog.json")
                data["objects"][0][key] = 10
                self.put("stage2/stage2_profile.json", data)
                self.assertIn("differs from schema", str(self.gate(2, 1)))

    def test_disclosure(self):
        self.framing()
        for body in ("0 June picks", "customers n = 120", "32 rows", "|value|count|", "out of 300"):
            with self.subTest(body=body), self.fork_run():
                self.put("stage2/extra.txt", body)
                self.assertIn("possible live statistic", str(self.gate(2, 1)))

    def test_overwrite(self):
        self.stakeholder(1)
        self.gate(1)
        self.put("stage1/stage1_decision.md", "replacement")
        self.cli("lock", 1, "--by", "stakeholder", "--approval", "Approved", code=2)
        self.assertIn("in-place", str(self.gate(1, 1)))

    def test_review_repair(self):
        subjects = self.design()
        self.gate(3, 1)
        self.review(subjects, verdict="FAIL")
        self.gate(3, 1)
        self.review(subjects, 2, "PASS\nParent ruling: re-review waived")
        self.gate(3, 1)
        self.review(subjects, 3)
        time.sleep(.005)
        new = self.put("stage3/stage3_design_v2.md", "new stage4/track_a.sql")
        self.assertIn("must follow", str(self.gate(3, 1)))
        self.review(subjects, 4)
        self.assertIn("missing hash", str(self.gate(3, 1)))
        self.review([new, *subjects[1:]], 5)
        self.gate(3)

    def test_live_guard(self):
        self.tracks(r='stop("requires live input")')
        self.assertIn("track_b exited", str(self.gate(4, 1)))

    def test_no_mode(self):
        self.tracks(python="print('live only')")
        self.assertIn("did not write", str(self.gate(4, 1)))

    def test_no_manifest(self):
        self.tracks(manifest=False)
        self.gate(4, 1)

    def test_fixture_mismatch(self):
        self.tracks(r=R.replace("answer\":1", "answer\":2"))
        self.assertIn("numeric mismatch", str(self.gate(4, 1)))

    def test_live_mismatch(self):
        self.tracks()
        self.put("stage4/track_b_result.json", {"answer": 2})
        self.assertIn("live parity", str(self.gate(4, 1)))

    def test_transcripts(self):
        for i in ("", "_v2"):
            self.cli("review", "--stage", 3, "--tool", "codex", "--prompt", self.note, "--", self.home / "codex")
            p = self.root / f"logs/reviews/stage3_codex{i}.json"
            self.assertEqual(read(p)["prompt_sha256"], sha256_file(self.note))
            self.assertEqual(p.with_suffix(".stdout").read_bytes(), self.note.read_bytes())

    def test_version_refusal(self):
        self.root = self.home / "other"
        with patch("gates.harness.__main__.workflow", return_value=dict(version_check="FAIL", version_output="A")):
            self.cli("init", "--brief", self.note, "--db", self.home/"db", "--case-id", "bad", code=2)
        self.assertFalse(self.root.exists())

    def test_stage_one_order(self):
        self.stakeholder(1)
        os.utime(self.root / "stage1/stage1_decision.md", (1, 1))
        self.assertIn("predates", str(self.gate(1, 1)))

    def test_lock_order(self):
        self.framing()
        os.utime(self.root / "stage1/lock.json", (1, 1))
        self.gate(2, 1)

    def test_stage_two_needs_round_and_catalog(self):
        self.stakeholder(1)
        self.close(1)
        self.put("stage2/stage2_question.md", "Threshold 95%?")
        self.assertIn("stakeholder", str(self.gate(2, 1)))
        self.stakeholder(2)
        self.assertIn("missing catalog", str(self.gate(2, 1)))
        self.cli("catalog")
        self.gate(2)

    def test_date_rule(self):
        subjects = self.design()
        self.review(subjects)
        self.put("stage3/q.sql", "SELECT strftime('%Y', d)")
        self.assertIn("CAST", str(self.gate(3, 1)))
        sql = self.put("stage3/q_v2.sql", "SELECT CAST(strftime('%Y', date(d)) AS INTEGER)")
        self.gate(3, 1)
        self.review([*subjects, sql], 2)
        self.gate(3)

    def test_provenance(self):
        self.tracks()
        with self.fork_run():
            (self.root / "logs/track_b_codex.stdout").unlink()
            self.assertIn("Codex transcript", str(self.gate(4, 1)))
        (self.root / "logs/track_b_codex.strace").unlink()
        self.assertIn("Track B strace", str(self.gate(4, 1)))

    def test_changed_snapshot(self):
        self.stakeholder(1)
        path = self.root / "input/data.sqlite"
        path.chmod(0o644)
        path.write_bytes(b"changed")
        path.chmod(0o444)
        self.assertIn("changed input", str(self.gate(1, 1)))

    def test_tool_error_supersedes(self):
        self.stakeholder(1)
        self.gate(1)
        with patch("gates.harness.evidence.stage_checks", side_effect=RuntimeError("tool broke")):
            self.gate(1, 2)
        self.cli("lock", 1, "--by", "stakeholder", "--approval", "Approved", code=2)

    def test_structurally_valid_forgery(self):
        rec = self.gate(1, 1)
        self.assertIn("stakeholder", str(rec))
        first = self.root / "gates/stage1_gate.json"
        rec.update(receipt_version=2, attempt_id="forged-1", verdict="PASS",
                   supersedes=evidence.ref(self.root, first), inputs=evidence.inputs(self.root, 1),
                   checks=[], checked_at_epoch_ns=time.time_ns())
        path = self.put("gates/stage1_gate_v2.json", rec)
        path.chmod(0o444)
        self.put("gates/attempts/forged-1.json", evidence.outcome(self.root, path, rec)).chmod(0o444)
        evidence.history(self.root)
        self.assertIn("stakeholder", self.cli("verify", 1, "--attempt", "forged-1", code=2))
        self.assertIn("stakeholder", self.cli("lock", 1, "--by", "stakeholder", "--approval", "yes", code=2))
        self.assertIn("replay failed", self.cli("status", code=1))
        self.assertIn("replay failed", str(self.gate(2, 1)))

    def test_replay_crash(self):
        self.stakeholder(1)
        self.gate(1)
        with patch("gates.harness.evidence.stage_checks", side_effect=RuntimeError("tool broke")):
            self.assertIn("tool broke", self.cli("verify", 1, code=2))
            self.cli("lock", 1, "--by", "stakeholder", "--approval", "yes", code=2)

    def test_locker_roles(self):
        self.stakeholder(1)
        self.gate(1)
        for args in (("--by", "agent-bot"), ("--by", "bot", "--approval", "yes"),
                     ("--by", "stakeholder"), ("--by", "stakeholder", "--approval", " ")):
            self.cli("lock", 1, *args, code=2)
        self.cli("lock", 1, "--by", "STAKEHOLDER", "--approval", "Approved")
        self.assertIn("requires --by parent", self.cli("lock", 3, "--by", "stakeholder", code=2))

    def test_parent_lock_alias(self):
        self.stakeholder(1)
        self.gate(1)
        self.assertIn("requires --by stakeholder", self.cli("lock", 1, "--by", "parent", "--approval", "yes", code=2))
        self.review(self.design())
        self.gate(3)
        self.cli("lock", 3, "--by", " Parent ")
        self.assertEqual(read(self.root / "stage3/lock.json")["by"], "parent")
        self.cli("verify", 3)

    def test_parent_lock_track_parity(self):
        self.tracks()
        self.gate(4)
        self.cli("lock", 4, "--by", "parent")
        self.assertEqual(read(self.root / "stage4/lock.json")["by"], "parent")
        self.cli("verify", 4)

    def test_identifiers_and_counts(self):
        self.stakeholder(1)
        self.put("stage1/notes.md", "Check stage1_round, and record sample_case_01 in stage2_question_v2.md.")
        self.gate(1)
        for body in ("32 rows", ", 5 records", "5, records", "1,234 records", "54.3%", "About 12k rows"):
            with self.subTest(body=body), self.fork_run():
                self.put("stage1/other.md", body)
                self.assertIn("possible live statistic", str(self.gate(1, 1)))

    def test_all_disclosures(self):
        self.framing()
        self.put("stage2/parameters.txt", "PARAM threshold 88%")
        self.gate(2)
        for body in ("Win rate is 54.3% overall.", "Picks span 2019-01-03 to 2023-12-29.",
                     "About 12k rows", "twelve thousand rows", '{"wins": 5432}',
                     "roughly 60% are home teams", "mean margin 3.2 points", "793 scored visits",
                     "720 jobs", "750 in-window deals", "January denominator is 1,204 invoices",
                     "1/2/2021", "2018–2023", "July 2026", "hundred", "million",
                     "PARAM threshold 88% and 300 jobs"):
            with self.subTest(body=body), self.fork_run():
                self.put("stage2/notes.txt", body)
                self.put("stage2/notes_v2.txt", "Clean")
                self.assertIn("possible live statistic", str(self.gate(2, 1)))
        for stage in (1, 2):
            with self.subTest(stage=stage), self.fork_run():
                self.put(f"logs/stakeholder/stage{stage}_v2.md", "32 rows and 54% wins")
                self.assertIn("possible live statistic", str(self.gate(stage, 1)))

    def test_owner_correction(self):
        self.note.write_text("Owner correction: use 90% instead of 95%, window June 2026.")
        self.stakeholder(1)
        failure = str(self.gate(1, 1))
        self.assertIn("90%", failure)
        self.assertIn("whole PARAM", failure)
        self.cli("lock", 1, "--by", "stakeholder", "--approval", "ok", code=2)
        self.cli("catalog")
        self.put("stage2/stage2_question.md", "Question?")
        self.note.write_text("Require 95% in June 2026.")
        self.stakeholder(2)
        self.gate(2, 1)
        self.put("stage1/stage1_decision_v2.md", "Consider waiting. Use 90%.\nPARAM threshold 90%")
        self.note.write_text("Use 90%.\nPARAM threshold 90%\n")
        self.stakeholder(1)
        self.close(1)
        self.close(2)

    def test_owner_parameter_versions(self):
        self.framing()
        self.put("stage2/stage2_question_v2.md", "Use 90%?")
        for family in ("logs/stakeholder/stage1", "stage1/stage1_decision", "stage1/stage1_framing"):
            with self.subTest(family=family), self.fork_run():
                self.put("logs/stakeholder/stage1_v2.md", self.advisor("Use 90%." + ("\nPARAM threshold 90%" if family.startswith("logs") else "")))
                if family.startswith("stage1"):
                    self.put(f"{family}_v2.md", "Consider waiting.\nPARAM threshold 90%")
                else:
                    self.put("stage1/stage1_decision_v2.md", "Consider waiting. Use 90%.")
                self.close(1)
                self.assertTrue((self.root / "stage1/lock_v2.json").exists())
                self.gate(2)
                self.put("logs/stakeholder/stage1_v3.md", self.advisor("Use 88%." + ("\nPARAM threshold 88%" if family.startswith("logs") else "")))
                if family.startswith("stage1"):
                    self.put(f"{family}_v3.md", "Consider waiting.\nPARAM threshold 88%")
                else:
                    self.put("stage1/stage1_decision_v3.md", "Consider waiting. Use 88%.")
                self.close(1)
                self.assertIn("90%", str(self.gate(2, 1)))

    def test_earlier_stage_one_prose(self):
        self.stakeholder(1)
        for family in ("stage1_decision", "stage1_framing"):
            with self.subTest(family=family), self.fork_run():
                self.put(f"stage1/{family}_v2.md", "Consider waiting. Use 90%.")
                self.put(f"stage1/{family}_v3.md", "Correction recorded. Consider waiting.")
                self.gate(1)
                self.put(f"stage1/{family}_v4.md", "Consider waiting. Use 90%.")
                self.assertIn("90%", str(self.gate(1, 1)))
                self.put("logs/stakeholder/stage1_v2.md", self.advisor("Use 90%.\nPARAM threshold 90%"))
                self.close(1)

    def test_stage_two_parameter_cannot_authorize_prose(self):
        self.framing()
        for path in ("stage2/notes.txt", "logs/stakeholder/stage2_v2.md"):
            with self.subTest(path=path), self.fork_run():
                self.put(path, "PARAM observed_win_rate 54.3%")
                self.put("stage2/extra.md", "Win rate is 54.3%.")
                self.assertIn("54.3%", str(self.gate(2, 1)))

    def test_track_timeout(self):
        self.tracks(python="import os, time\nassert 'HARNESS_TRACK_TIMEOUT' not in os.environ\ntime.sleep(0.2)\n" + PYTHON)
        with patch.dict(os.environ, HARNESS_TRACK_TIMEOUT="0.05"):
            self.assertIn("track_a timed out after 0.05 seconds", str(self.gate(4, 1)))
        with patch.dict(os.environ, HARNESS_TRACK_TIMEOUT="10"):
            self.gate(4)
        with patch.dict(os.environ), patch("subprocess.run", wraps=subprocess.run) as run:
            os.environ.pop("HARNESS_TRACK_TIMEOUT", None)
            self.gate(4)
            runners = [c.kwargs for c in run.call_args_list
                       if {"HARNESS_FIXTURES", "HARNESS_LIVE_OUT"}.intersection(c.kwargs.get("env", {}))]
            self.assertEqual([kwargs["timeout"] for kwargs in runners], [120] * 4)

    def test_invalid_track_timeout(self):
        self.tracks()
        for value in ("", "oops", "0", "-1", "nan", "inf", "-inf", "1e308", "86401"):
            with self.subTest(value=value), patch.dict(os.environ, HARNESS_TRACK_TIMEOUT=value):
                self.assertIn("HARNESS_TRACK_TIMEOUT must be a positive finite number",
                              str(self.gate(4, 1)))

    def test_review_capture(self):
        subjects = self.design()
        with self.fork_run():
            self.review(subjects, capture=False)
            self.assertIn("missing reviews", str(self.gate(3, 1)))
        path = self.review(subjects)
        with self.fork_run():
            self.put("stage3/" + path.name, path.read_text() + "\nagent edit")
            self.assertIn("differs from captured", str(self.gate(3, 1)))
        for field in ("model", "effort", "prompt_sha256", "exit_code", "start_epoch_ns"):
            with self.subTest(field=field), self.fork_run():
                meta = self.root / "logs/reviews/stage3_claude.json"
                data = read(meta)
                data[field] = 1 if field in ("exit_code", "start_epoch_ns") else ""
                meta.chmod(0o644)
                self.put(meta, data).chmod(0o444)
                self.gate(3, 1)
        for suffix in ("json", "stdout", "stderr", "prompt"):
            with self.subTest(suffix=suffix), self.fork_run():
                (self.root / f"logs/reviews/stage3_claude.{suffix}").chmod(0o644)
                self.gate(3, 1)

    def test_two_reviewers(self):
        subjects = self.design()
        subjects.append(self.put("stage3/preview.md", "Additional design notes"))
        self.review(subjects, verdict="PASS\nNo waivers applied")
        self.review(subjects, verdict="FAIL", tool="codex")
        self.gate(3, 1)
        self.review(subjects, 2, "PASS\nWithout waiver", tool="codex")
        self.gate(3)

    def test_copy_expected(self):
        self.tracks(python="""
import json, os
from pathlib import Path
data = json.load(open(os.environ['HARNESS_FIXTURES']))
res = {f['id']: f['expected'] for f in data['fixtures']}
(Path(os.environ['HARNESS_FIXTURE_OUT'])/'a.json').write_text(json.dumps(res))
""")
        self.assertIn("KeyError", str(self.gate(4, 1)))

    def test_runner_command(self):
        self.tracks()
        specs = read(self.root / "stage4/runners.json")
        for prefix in (["python3", "-c", "print('shim')"], ["python3", "-m", "shim"],
                       ["sh", "-c", "true"], ["env", "python3"], ["python", "python3"]):
            with self.subTest(prefix=prefix), self.fork_run():
                specs["track_a"]["cmd"] = prefix + ["stage4/run_track_a.py"]
                self.put("stage4/runners_v2.json", specs)
                self.assertIn("invalid track_a command", str(self.gate(4, 1)))
        with self.fork_run():
            specs["track_a"]["cmd"] = ["python3", "stage4/run_track_a.py", "--fixtures=answers"]
            self.put("stage4/runners_v2.json", specs)
            self.assertIn("reserved fixture argument", str(self.gate(4, 1)))
        self.put("stage4/run_track_a_v2.py", PYTHON)
        self.assertIn("stale", str(self.gate(4, 1)))
        specs["track_a"]["cmd"] = ["python3", "stage4/run_track_a_v2.py"]
        self.put("stage4/runners_v2.json", specs)
        self.assertIn("absent from reviewed design", str(self.gate(4, 1)))

    def test_live_execution(self):
        self.tracks(python=PYTHON.replace("sys.exit()", "sys.exit(17)"))
        self.assertIn("track_a exited 17", str(self.gate(4, 1)))

    def test_live_replay_mismatch(self):
        self.tracks()
        for track in "ab":
            self.put(f"stage4/track_{track}_result.json", {"answer": 2})
        self.assertIn("live replay", str(self.gate(4, 1)))

    def test_track_b_capture_integrity(self):
        self.tracks()
        for field in ("model", "effort", "prompt_sha256", "exit_code", "strace"):
            with self.subTest(field=field), self.fork_run():
                path = self.root / "logs/track_b_codex.json"
                data = read(path)
                data[field] = 1 if field == "exit_code" else ""
                path.chmod(0o644)
                self.put(path, data).chmod(0o444)
                self.gate(4, 1)
        path = self.root / "logs/track_b_codex.stdout"
        path.chmod(0o644)
        self.put(path, "substitute").chmod(0o444)
        self.gate(4, 1)

    def test_handwritten_track_b(self):
        self.tracks()
        for path in (self.root / "logs").glob("track_b_codex.*"):
            path.unlink()
        self.put("stage4/track_b_codex.md", "x")
        self.put("stage4/track_b_strace.txt", "x")
        self.assertIn("track_b_codex.json", str(self.gate(4, 1)))

    def test_command_binding(self):
        for tool in ("claude", "codex"):
            for exe in ("printf", "echo", "bash", "sh", "python3", "codex" if tool == "claude" else "claude"):
                with self.subTest(tool=tool, exe=exe):
                    error = self.cli("review", "--stage", 3, "--tool", tool, "--prompt", self.note,
                                     "--", exe, "PASS", code=2)
                    self.assertIn(f"expected {tool} executable", error)
        self.cli("tool-run", "--name", "track_b_codex", "--tool", "codex", "--", "echo", "PASS", code=2)
        self.tracks()
        captures = json.loads(self.cli("status", code=1))["captures"]
        self.assertEqual({c["tool"]: c["cmd"][0] for c in captures},
                         {tool: str(self.home / tool) for tool in ("claude", "codex")})
        for path, stage in (("logs/reviews/stage3_claude.json", 3), ("logs/track_b_codex.json", 4)):
            with self.fork_run():
                meta = self.root / path
                data = read(meta)
                data["cmd"][0] = "printf"
                meta.chmod(0o644)
                self.put(meta, data).chmod(0o444)
                self.assertIn("executable", str(self.gate(stage, 1)))

    def test_lock_schema_and_side_notes(self):
        self.framing()
        for name in ("lock.json", "lock_v2.json"):
            with self.fork_run():
                self.put("stage2/" + name, {"observed": "54.3%"}).chmod(0o444)
                self.assertIn("unregistered lock", str(self.gate(2, 1)))
        for path in ("logs/stage2_notes.md", "logs/reviews/aside.json", "logs/stakeholder/extra.txt"):
            with self.fork_run():
                self.put(path, {"wins": "54.3%"})
                self.assertIn("54.3%", str(self.gate(2, 1)))
        self.gate(2)
        self.assertIn("54.3%", self.cli("lock", 2, "--by", "stakeholder", "--approval", "Win rate 54.3%", code=2))
        self.cli("lock", 2, "--by", "stakeholder", "--approval", "Approved")
        with self.fork_run():
            (self.root / "gates/stage2_lock.json").unlink()
            self.assertIn("unregistered lock", str(self.gate(2, 1)))
        for field in ("extra", "approval"):
            with self.fork_run():
                lock = self.root / "stage2/lock.json"
                data = read(lock)
                data[field] = "54.3%"
                lock.chmod(0o644)
                self.put(lock, data).chmod(0o444)
                self.gate(2, 1)

    def test_fractional_and_ordinal_disclosures(self):
        self.stakeholder(1)
        self.put("stage1/notes.md", "First stage, stage one, second designer, third-party, Stage 1 and Stage 2.")
        self.gate(1)
        for body in ("about a third", "two thirds", "a quarter", "three quarters", "half of",
                     "one half", "the fifth", "fifth column", "the fifth column", "54.3%"):
            with self.subTest(body=body), self.fork_run():
                self.put("stage1/other.md", body)
                self.assertIn("possible live statistic", str(self.gate(1, 1)))
        for word in ("observed", "actual", "live", "measured", "result", "computed", "calculated"):
            with self.subTest(word=word), self.fork_run():
                self.put("logs/stakeholder/stage1_v2.md", f"PARAM {word}_win_rate 54.3%")
                self.assertIn("result PARAM", str(self.gate(1, 1)))

    def test_superseded_markdown(self):
        subjects = self.design()
        self.put("stage3/stage3_claude_review.md", "Use 90%.")
        self.review(subjects, n=2)
        self.gate(3)
        self.put("stage3/notes_v9.MD", "Use 90%.")
        empty = self.put("stage3/notes_v10.md", "")
        bodies = dict(catalog.prose(self.root, 3, json.dumps(catalog.catalog(self.root), sort_keys=True)))
        self.assertEqual(bodies[empty], "")
        self.assertNotIn(self.root / "stage3/notes_v9.MD", bodies)

    def test_stage_three_disclosures(self):
        subjects = self.design()
        for prose in ("PARAM limit 54.3%\nWins 54.3%", "PARAM observed_win_rate 54.3%", "about a third"):
            with self.fork_run():
                notes = self.put("stage3/extra.md", prose)
                self.review([self.root / "stage3" / p.name for p in subjects] + [notes])
                self.assertIn("extra.md", str(self.gate(3, 1)))

    def test_scratch_allowlist(self):
        self.tracks()
        for name in ("answers.json", "cached_live.json", "lookup.csv", "undeclared.py"):
            with self.subTest(name=name), self.fork_run():
                self.put("stage4/" + name, {"answer": 1})
                with patch("gates.harness.tracks.invoke") as invoke:
                    self.assertIn("undeclared Stage 4 file", str(self.gate(4, 1)))
                    invoke.assert_not_called()
        with self.fork_run():
            self.put("logs/stage2_notes.md", "Observed 54.3%")
            with patch("gates.harness.tracks.invoke") as invoke:
                self.assertIn("54.3%", str(self.gate(4, 1)))
                invoke.assert_not_called()
        copied = []
        copy = shutil.copy2

        def record(src, dest):
            copied.append(Path(src).name)
            return copy(src, dest)

        with patch("gates.harness.tracks.shutil.copy2", record):
            self.gate(4)
        self.assertCountEqual(copied, ["track_a.sql", "run_track_a.py", "track_b.R"] * 4)

    def test_complexity_modes(self):
        self.assertEqual(read(self.root / "run_start.json")["complexity_mode"], "standard")
        self.root = self.home / "large"
        self.cli("init", "--brief", self.note, "--db", self.home / "db", "--case-id", "large",
                 "--complexity-mode", "complex")
        self.assertEqual(read(self.root / "run_start.json")["complexity_mode"], "complex")
        self.put("stage1/stage1_decision.md", "Consider waiting. Required field: id")
        self.tracks()
        self.assertEqual(json.loads(self.cli("status", code=1))["complexity_mode"], "complex")
        for overrides, mode, seconds in (({}, "complex", 300), ({"HARNESS_COMPLEXITY_MODE": "standard"},
                                         "standard", 120), ({"HARNESS_TRACK_TIMEOUT": "86400"}, "complex", 86400)):
            with patch.dict(os.environ, overrides), patch("subprocess.run", wraps=subprocess.run) as run:
                self.assertEqual(self.gate(4)["complexity_mode"], mode)
                calls = [c.kwargs for c in run.call_args_list if c.kwargs.get("timeout") is not None]
                self.assertEqual([c["timeout"] for c in calls], [seconds] * 4)
                for call in calls:
                    self.assertNotIn("HARNESS_COMPLEXITY_MODE", call["env"])
                    self.assertNotIn("HARNESS_TRACK_TIMEOUT", call["env"])
        for invalid in ("", "Complex", "other"):
            with patch.dict(os.environ, HARNESS_COMPLEXITY_MODE=invalid):
                self.assertIn("standard or complex", str(self.gate(4, 1)))

    def test_workflow_guidance(self):
        docs = Path(__file__).resolve().parents[2] / "docs"
        for name in ("roles/stakeholder", "roles/lead-designer", "roles/parent", "stages"):
            body = (docs / (name + ".md")).read_text().lower()
            for phrase in ("stakeholder", "stage 1", "decision"):
                self.assertIn(phrase, body)
        self.assertIn("PARAM <name> <value>", (docs / "hardened_harness.md").read_text())
        for name in ("hardened_harness", "stages", "roles/lead-designer", "roles/parent",
                     "roles/analyst-r-b", "roles/sql-analyst"):
            body = (docs / (name + ".md")).read_text()
            for phrase in ("Config -> Load -> Derive -> Group", "standard", "complex", "multi-module"):
                self.assertIn(phrase, body)
        body = (docs / "roles/analyst-r-b.md").read_text()
        for phrase in ("CONFIG", "tidyverse", "janitor::clean_names()", "col_types", "pivot_longer()",
                       "pivot_wider()", "purrr", "group_by()", "summarize()", "base R", "blindness"):
            self.assertIn(phrase, body)
