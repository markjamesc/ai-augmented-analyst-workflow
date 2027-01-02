"""Outside failures stay in the transcript. Only an independent complete response can pass."""
import json
import os
import shutil
import signal
import subprocess
import sys
import time
import unittest
from unittest.mock import patch

from gates import review_identity as identity
from gates.common import sha256_file
from gates.harness.files import read
from gates.tests import test_v312_rehearsal as rehearsal
from gates.tests.test_hardened_harness import SyntheticRun


class Responses:
    def invoke(self, stage, response, *, fallback=False, code=0, trace=False):
        tool = "codex" if stage == 4 else "claude"
        executable = self.home / tool
        args = (["tool-run", "--name", "track_b_codex"] if stage == 4 else
                ["review", "--stage", stage, "--tool", tool])
        if fallback:
            args.append("--fallback")
            executable = self.home / identity.ROLES[stage]
            shutil.copy(self.home / tool, executable)
        if trace:
            args.append("--strace")
        return self.cli(*args, "--prompt", self.note, "--model", "independent", "--effort", "high",
                        "--", executable, response, code=code)

    def check_identity(self, stage):
        return identity.build(self.root, stage, "builder", "author", "session", time.time_ns())


class Matrix(Responses, SyntheticRun, unittest.TestCase):
    fixture_version = None

    def test_failure_matrix(self):
        for name in ("stage5_conclusion.md", "stage5_submission.json", "fragility.json", "holds.json",
                     "fragility_track_a.json", "fragility_track_b.json", "fragility_track_a.sql", "fragility_track_b.R"):
            self.put("stage5/" + name, "{}")
        for stage in (3, 4, 5):
            good = self.packet_reply(stage, "VERDICT: PASS\nChecked independently.")
            for failure, body in (("timeout", good), ("limit", "Usage limit reached"), ("empty", ""),
                                  ("garbage", "???"), ("truncated", good[:-12]),
                                  ("wrong packet", good[:-64] + "0" * 64), ("blocked", "Rscript is not available here.")):
                with self.subTest(stage=stage, failure=failure), self.fork_run():
                    if failure == "timeout":
                        with patch("gates.harness.__main__.run_tool", side_effect=subprocess.TimeoutExpired("review", 1, output=good.encode())):
                            message = self.invoke(stage, body, code=124)
                    else:
                        message = self.invoke(stage, body, code=1)
                    self.assertIn(identity.ROLES[stage], message)
                    with self.assertRaises(ValueError):
                        self.check_identity(stage)
                    self.invoke(stage, good, fallback=True)
                    item = self.check_identity(stage)
                    self.assertEqual(item["verdict"], "PASS")
                    self.assertEqual(len(item["findings"]), 1)
                    fallback, = item["fallback_reviews"]
                    self.assertEqual(fallback["checks_run_alone"], identity.CHECKS[stage].split())
                    self.assertEqual(fallback["role"], identity.ROLES[stage])
                    self.assertNotEqual(fallback["failed_attempt"], fallback["capture"])
                    self.assertEqual(item["reviewer_tool"], fallback["role"])

    def test_changed_packet_or_incomplete_fallback(self):
        self.invoke(3, "usage limit", code=1)
        self.invoke(3, "VERDICT: PASS", fallback=True, code=1)
        with self.assertRaises(ValueError):
            self.check_identity(3)
        self.note.write_text("another packet")
        self.assertIn("packet changed", self.invoke(3, self.packet_reply(3, "VERDICT: PASS"), fallback=True, code=2))
        self.note.write_text("Require 95% in June 2026.")
        self.invoke(3, self.packet_reply(3, "VERDICT: PASS"), fallback=True)
        self.assertEqual(self.check_identity(3)["verdict"], "PASS")


class Answers(Responses, SyntheticRun, unittest.TestCase):
    """A finished review counts as it stands. Only an unfinished one opens the fallback."""
    fixture_version = None

    def test_no_fallback_outvotes_a_rejection(self):
        rejection = "VERDICT: FAIL\nBlocking defects\n- The rule is inverted."
        good = self.packet_reply(3, "VERDICT: PASS\nLooks fine.")
        for by_fallback in (False, True):
            with self.subTest(by_fallback=by_fallback), self.fork_run():
                if by_fallback:
                    self.invoke(3, "Usage limit reached", code=1)
                self.assertIn("found defects", self.invoke(3, rejection, fallback=by_fallback, code=1))
                if not by_fallback:
                    self.assertIn("rejected this packet", self.invoke(3, "Usage limit reached", code=2))
                    self.note.write_text("A different packet.")
                    self.invoke(3, "Usage limit reached", code=1)
                    self.note.write_text("Require 95% in June 2026.")
                self.assertIn("rejected this packet", self.invoke(3, good, fallback=True, code=2))
                original = self.note.read_text()
                try:
                    self.note.write_text("The repaired packet.")
                    self.invoke(3, "Usage limit reached", code=1)
                    self.invoke(3, self.packet_reply(3, "VERDICT: PASS\nRepaired."), fallback=True)
                finally:
                    self.note.write_text(original)
                item = self.check_identity(3)
                self.assertEqual(item["verdict"], "PASS")
                self.assertEqual(len(item["findings"]), 3)

    def test_identity_rejects_a_forged_fallback_order(self):
        self.invoke(3, "Usage limit reached", code=1)
        with patch.object(identity, "rejected", return_value=False):
            self.invoke(3, "VERDICT: FAIL\nInverted.", fallback=True, code=1)
            self.invoke(3, self.packet_reply(3, "VERDICT: PASS\nFine."), fallback=True)
        with self.assertRaisesRegex(ValueError, "rejected this packet"):
            self.check_identity(3)

    def test_erased_limit_notice_cannot_restore_pass(self):
        reply = f"VERDICT: PASS\nCHECKS design fixtures ranges\nEND_REVIEW {sha256_file(self.note)}"
        shim = self.home / "claude"
        shim.write_text('#!/bin/sh\ncat >/dev/null\necho "Usage limit reached" >&2\nprintf "%s\\n" "$1"\n')
        self.invoke(3, reply, code=1)
        notice = self.root / "logs/reviews/stage3_claude.stderr"
        notice.chmod(0o644)
        notice.write_bytes(b"")
        notice.chmod(0o444)
        with self.assertRaisesRegex(ValueError, "invalid capture"):
            self.check_identity(3)

    def test_packet_text_is_not_an_outage(self):
        """Codex copies the packet to stderr. Its data may speak of limits and timeouts."""
        self.note.write_text("Timed out requests count as missing.\nRate limit: 20 calls a minute.\n")
        good = self.packet_reply(4, "VERDICT: PASS\nRate limit rows match the locked rule.")
        shim = self.home / "codex"
        shim.write_text('#!/bin/sh\ncat >&2\nprintf "tokens used\\n41,395\\n" >&2\nprintf "%s\\n" "$1"\n')
        self.invoke(4, good)
        self.assertEqual(self.check_identity(4)["verdict"], "PASS")
        # The notice that the real CLI prints last. Nothing credits a reply that came with it.
        for notice in ("ERROR: You\u2019ve hit your usage limit. Try again later.", "Claude AI usage limit reached|1767225600"):
            shim.write_text(f'#!/bin/sh\ncat >&2\nprintf "%s\\n" "{notice}" >&2\nprintf "%s\\n" "$1"\n')
            self.assertIn("Review incomplete", self.invoke(4, good, code=1))
            with self.assertRaises(ValueError):
                self.check_identity(4)

    def test_outside_retry_must_address_a_rejected_packet(self):
        self.invoke(3, "VERDICT: FAIL\nWrong denominator.", code=1)
        self.invoke(3, self.packet_reply(3, "VERDICT: PASS"), code=2)
        with self.fork_run():
            with patch.object(identity, "rejected", return_value=False):
                self.invoke(3, self.packet_reply(3, "VERDICT: PASS"))
            with self.assertRaisesRegex(ValueError, "rejected this packet"):
                self.check_identity(3)
        self.note.write_text("Repaired denominator.")
        self.invoke(3, self.packet_reply(3, "VERDICT: PASS"))
        self.assertEqual(self.check_identity(3)["verdict"], "PASS")

    def test_trace_denial_uses_the_current_capture(self):
        denied = subprocess.CompletedProcess([], 1, b"", b"PTRACE_TRACEME: Operation not permitted")
        other = subprocess.CompletedProcess([], 1, b"", b"worker failed")
        with patch("gates.harness.__main__.run_tool", side_effect=[denied, other, denied]):
            with patch.dict(os.environ, GATES_REQUIRE_SANDBOX=""):
                with self.assertRaisesRegex(unittest.SkipTest, "kernel denied ptrace"):
                    self.invoke(4, "", trace=True)
                with self.assertRaisesRegex(AssertionError, "Review incomplete"):
                    self.invoke(4, "", trace=True)
            with patch.dict(os.environ, GATES_REQUIRE_SANDBOX="1"):
                with self.assertRaisesRegex(AssertionError, "Review incomplete"):
                    self.invoke(4, "", trace=True)

    def stop_during_capture(self, stop):
        """Stop a harness of its own process group while its tool is working. Return the file a survivor would write."""
        late = self.root / "stage4/track_b.R"
        ready = self.home / "ready"
        tool = self.home / "codex"
        tool.write_text(f'#!/bin/sh\ntouch "{ready}"\nsleep 2\necho late > "{late}"\n')
        with subprocess.Popen([sys.executable, "-B", "-m", "gates.harness", "tool-run", self.root,
                               "--name", "track_b_codex", "--prompt", self.note, "--model", "independent",
                               "--effort", "high", "--", tool], start_new_session=True) as harness:
            try:
                for _ in range(100):
                    if ready.exists():
                        break
                    time.sleep(.05)
                self.assertTrue(ready.exists())
            finally:
                stop(harness)
                harness.wait(timeout=5)
        return late

    def test_terminating_capture_stops_the_worker(self):
        late = self.stop_during_capture(subprocess.Popen.terminate)
        time.sleep(2.2)
        self.assertFalse(late.exists())

    def test_killing_the_harness_stops_the_worker(self):
        """An agent's shell may kill its whole process group at a timeout. The harness then cannot clean up itself."""
        for stop in (lambda harness: os.killpg(harness.pid, signal.SIGKILL), subprocess.Popen.kill):
            with self.subTest(stop=stop), self.fork_run():
                (self.home / "ready").unlink(missing_ok=True)
                late = self.stop_during_capture(stop)
                self.cli("resume")  # Recovery waits for the run lock until the worker is gone.
                self.assertEqual(read(self.root / "logs/track_b_codex.json")["exit_code"], 130)
                time.sleep(2.2)
                self.assertFalse(late.exists())

    def test_timeout_after_wrapper_exits(self):
        late = self.root / "stage4/track_b.R"
        (self.home / "codex").write_text(f'#!/bin/sh\ncat >/dev/null\n(sleep 2; echo late > "{late}") &\nexit 0\n')
        self.cli("tool-run", "--name", "track_b_codex", "--prompt", self.note, "--model", "independent", "--effort", "high",
                 "--timeout", 1, "--", self.home / "codex", code=124)
        time.sleep(2)
        self.assertFalse(late.exists())

    def test_timeout_stops_the_workers(self):
        """Codex runs its worker as a child. A survivor would write stage4 files beside the fallback."""
        late = self.root / "stage4/track_b.R"
        (self.home / "codex").write_text(f'#!/bin/sh\ncat > /dev/null\necho "partial work"\n(sleep 2; echo late > "{late}") &\nwait\n')
        self.cli("tool-run", "--name", "track_b_codex", "--prompt", self.note, "--model", "independent", "--effort", "high",
                 "--timeout", 1, "--", self.home / "codex", code=124)
        meta = self.root / "logs/track_b_codex.json"
        self.assertEqual(read(meta)["exit_code"], 124)
        self.assertEqual(meta.with_suffix(".stdout").read_text(), "partial work\n")
        time.sleep(2)
        self.assertFalse(late.exists())


class FallbackRun(Responses, rehearsal.Ordinary):
    def review(self, subjects, stage=3):
        self.invoke(stage, "Usage limit reached", code=1)
        body = self.packet_reply(stage, "VERDICT: PASS\n" + "\n".join(map(sha256_file, subjects)))
        time.sleep(.01)
        self.invoke(stage, body, fallback=True)
        label = "review" if stage == 3 else "critique"
        self.put(f"stage{stage}/stage{stage}_claude_{label}.md", body)

    def capture_track_review(self, body):
        self.invoke(4, "VERDICT: PASS", code=1)
        probe = subprocess.run(["strace", "true"], capture_output=True)
        if probe.returncode and b"Operation not permitted" in probe.stderr:
            tracer = self.home / "strace"
            tracer.write_text('#!/bin/sh\necho "synthetic trace" > "$6"\nshift 6\nexec "$@"\n')
            tracer.chmod(0o755)
        with patch.dict(os.environ, PATH=str(self.home) + os.pathsep + os.environ["PATH"]):
            self.invoke(4, self.packet_reply(4, body), fallback=True, trace=True)

    def test_ordinary_decision(self):
        super().test_ordinary_decision()
        brief = self.cli("signoff-brief")
        for stage, role in identity.ROLES.items():
            record = read(self.root / f"gates/reviews/stage{stage}.json")
            self.assertEqual(record["reviewer_tool"], role)
            self.assertIn(role, brief)
            self.assertIn(identity.CHECKS[stage], brief)
