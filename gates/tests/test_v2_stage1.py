"""V2 lock policy, replay, and Stage 1 advisor checks in both layouts."""
import contextlib
import io
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from gates import approval, lock_mode, stage1_advisor, stage_gates, stakeholder as SH
from gates.common import Gate, ref_of, sha256_file
from gates.harness import evidence
from gates.harness.files import read, ref, save
from gates.tests import fixture_project as F, test_hardened_harness

SIM = lock_mode.SIM_LOCK
QUOTE = "Go ahead, locked."
BRIEF = "inputs/public/brief.md"


class ProjectLocks(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.start = self.root / "run_start.json"
        F.wt(self.root, BRIEF, F.BRIEF)
        F.wt(self.root, "persona.md", F.PERSONA)

    def test_missing_start_missing_flag_and_false_are_real(self):
        self.assertEqual(lock_mode.mode(self.root), "REAL")
        for data in ({}, {"simulation_mode": False}):
            F.wj(self.root, self.start, data)
            self.assertEqual(lock_mode.mode(self.root), "REAL")

    def test_non_boolean_flags(self):
        for value in ("false", "False", "true", 0, 1, None, [], {}):
            with self.subTest(value=value):
                F.wj(self.root, self.start, {"simulation_mode": value})
                with self.assertRaisesRegex(ValueError, "JSON boolean"):
                    lock_mode.check(self.root, 1, "stakeholder", "REAL")

    def test_wrong_case_key_stays_real(self):
        F.wj(self.root, self.start, {"Simulation_Mode": True})
        self.assertEqual(lock_mode.mode(self.root), "REAL")
        with self.assertRaisesRegex(ValueError, "forbidden"):
            lock_mode.check(self.root, 1, SIM, "REAL")

    def test_invalid_lock_labels_and_missing_actor(self):
        for by, mode in (("stakeholder", None), ("stakeholder", "real"), (None, "REAL")):
            with self.subTest(by=by, mode=mode), self.assertRaisesRegex(ValueError, "lock mode|requires --by"):
                lock_mode.check(self.root, 1, by, mode)

    def test_only_parent_locks_technical_stages(self):
        for stage in (3, 4):
            with self.subTest(stage=stage):
                with self.assertRaisesRegex(ValueError, "requires --by parent"):
                    lock_mode.check(self.root, stage, "stakeholder", "REAL")
                self.assertEqual(lock_mode.check(self.root, stage, "parent", "REAL"), "parent")

    def test_gate_runner_cannot_lock(self):
        for stage in range(1, 6):
            with self.subTest(stage=stage), self.assertRaisesRegex(ValueError, "requires --by"):
                lock_mode.check(self.root, stage, "gate_runner", "REAL", signoff=True)

    def test_stage_five_requires_analyst_signoff_in_both_modes(self):
        for flag, actor, mode in ((False, "stakeholder", "REAL"), (True, SIM, "SIMULATED")):
            with self.subTest(mode=mode):
                F.wj(self.root, self.start, {"simulation_mode": flag})
                with self.assertRaisesRegex(ValueError, "Analyst sign-off"):
                    lock_mode.check(self.root, 5, actor, mode)
                self.assertEqual(lock_mode.check(self.root, 5, actor, mode, signoff=True), actor)

    def test_real_stage_five_refuses_mock_capture(self):
        with self.assertRaisesRegex(SH.Refused, "mock capture"):
            approval.capture(self.root, "5", "A5", F.CHAT1[-1][2], b"signed off", SH.MOCK_LABEL, "analyst")

    def chat(self, stage="1", kind="live", words=QUOTE):
        SH.init(self.root, stage, BRIEF, "persona.md", kind)
        SH.capture(self.root, stage, "reply", "stakeholder", F.CHAT1[-1][2], words.encode(),
                   SH.MOCK_LABEL if kind == "rehearsal" else None)

    def test_start_added_after_chat(self):
        self.chat()
        F.wj(self.root, self.start, {"simulation_mode": True})
        with self.assertRaisesRegex(SH.Refused, "run mode changed since Stage 1"):
            SH.lock(self.root, "1", "reply", QUOTE)

    def test_start_removed_after_chat(self):
        F.wj(self.root, self.start, {"simulation_mode": True})
        with self.assertRaisesRegex(SH.Refused, "persona"):
            SH.init(self.root, "1", BRIEF)
        self.chat(words=SIM)
        self.start.unlink()
        with self.assertRaisesRegex(SH.Refused, "run mode changed since Stage 1"):
            SH.lock(self.root, "1", "reply", SIM)

    def test_stage_two_rehearsal_after_live_stage_one(self):
        self.chat()
        self.chat("2", "rehearsal")
        with self.assertRaisesRegex(SH.Refused, "rehearsal captures"):
            SH.lock(self.root, "2", "reply", QUOTE)


    def test_lock_sentence(self):
        for words in ("Lock it, no changes.", "Confirm Stage 1 as written, lock it.", QUOTE):
            for boundary in (".", "!", "?", "\n"):
                self.assertTrue(SH.captured_lock(words, f"Wait if needed{boundary} {words}"))
        for body in ("I do not approve.", "I won’t approve.", "I approve if corrected.", "I disapprove.",
                     "I do not want 8.5%, approve."):
            self.assertFalse(SH.captured_lock("approve", body))
        self.assertTrue(SH.captured_lock("approve", "Not 9.5. I approve the 8.5 cap."))

    def test_confirming_phrases_in_lock_sentence(self):
        for quote, body in (("approve", "No problem, I approve."),
                            ("approve", "No problems, I approve."),
                            ("lock it", "Looks good, no issues, lock it."),
                            ("lock it", "Not a problem at all, lock it."),
                            ("approve", "Not a problem, approve."),
                            ("approve", "No objections, approve.")):
            with self.subTest(body=body):
                self.assertTrue(SH.captured_lock(quote, body))
                self.assertTrue(SH.captured_lock(body, body))

    def test_casual_lock_words(self):
        for words in ("No problem I approve", "no problem, I approve", "no issues lock it",
                      "No objections approve", "not a problem at all lock it",
                      "I can't see any problems, approve", "I don't see any issues approve",
                      "nothing wrong here, lock it", "looks good lock it", "Lock it, no changes",
                      "Confirm Stage 1 as written, lock it", "Go ahead, locked",
                      "I cannot see any issue I agree", "I do not see any problem sign off",
                      "I don’t see any issues — approved", "No problems okay lock it",
                      "No problems here approve", "no issue there, lock it", "no objection lock it",
                      "no problems at all, approve", "yes, lock it"):
            for base in (words, words.lower()):
                for body in (base, base + "."):
                    with self.subTest(body=body):
                        self.assertTrue(SH.captured_lock(body, body))
                        self.assertTrue(SH.captured_lock(SH.LOCK_RE.search(body)[0], body))

    def test_casual_lock_refusals(self):
        for body in ("I do not approve.", "I don't approve", "don't lock it", "not yet",
                     "I can't approve this", "no problem if you change it, approve",
                     "I can't see any problems but don't approve yet", "nothing wrong? no, don't lock it",
                     "I can't see any problems, but I won't approve", "I can’t approve this",
                     "I don't see any issues approved by legal yet", "no issues approved",
                     "No objections accepted, lock it", "no issue resolved, approve", "yes"):
            with self.subTest(body=body):
                self.assertFalse(SH.captured_lock(body, body))
                word = SH.LOCK_RE.search(body)
                if word:
                    self.assertFalse(SH.captured_lock(word[0], body))
        self.assertFalse(SH.captured_lock("approve", "I do not approve"))

    def test_confirming_phrases_do_not_hide_negation(self):
        for body in ("No, problem is unresolved, approve.",
                     "No problem, I do not approve.", "No objections, I do not want 8.5%, approve.",
                     "This is not a problem I can approve.", "No issues resolved, approve."):
            with self.subTest(body=body):
                self.assertFalse(SH.captured_lock("approve", body))
                self.assertFalse(SH.captured_lock(body, body))

    def test_negative_lock_write_and_replay(self):
        for stage, quote, body in (("1", "approve", "I do not approve."),
                                   ("2", SIM, f"Do not use {SIM}.")):
            with self.subTest(stage=stage):
                # Each run starts in its own mode.
                self.root = self.start.parent / stage
                F.wt(self.root, BRIEF, F.BRIEF)
                F.wt(self.root, "persona.md", F.PERSONA)
                F.wj(self.root, "run_start.json", {"simulation_mode": quote == SIM})
                self.chat(stage, words=body)
                with self.assertRaisesRegex(SH.Refused, "plain lock"):
                    SH.lock(self.root, stage, "reply", quote)
                F.wj(self.root, SH.lock_rel(stage), dict(stage=stage, capture="reply", quote=quote,
                     by=lock_mode.captured_by(quote), mode=lock_mode.mode(self.root)))
                g = Gate("test", self.root)
                SH.lock_checks(g, stage, SH.conversation_checks(g, stage), [])
                self.assertTrue(any(c["check"].endswith("plain lock words") and c["result"] == "FAIL"
                                    for c in g.checks))

    def approval_record(self, stage, quote, body):
        claims = F.wj(self.root, approval.CLAIMS, {"deliverables": []})
        speaker = "stakeholder" if stage == "5" else "owner"
        cap = approval.capture(self.root, stage, "reply", F.CHAT1[-1][2], body.encode(), speaker=speaker)
        ap = dict(approval_text=quote, approval_timestamp=F.CHAT1[-1][2], capture=cap,
                  by="stakeholder", mode="REAL", claims_sha256=claims["sha256"])
        if stage == "5":
            ap["signoff"] = approval.capture(self.root, stage, "signed", F.CHAT1[0][2],
                                              b"signed off", speaker="analyst")
        return ap

    def replay_approval(self, stage, ap):
        g = Gate("test", self.root)
        with patch.object(approval.RC, "recorded_precheck_ok", return_value=(True, "")), \
                patch.object(approval, "previous_stage_time", return_value=(SH.parse_ts(F.CHAT1[0][2]), "test")):
            approval.owner_approval_checks(g, self.root, ap, stage, "test")
        return [c for c in g.checks if c["result"] == "FAIL"]

    def test_negative_approval_write_and_replay(self):
        for stage in ("3", "5"):
            with self.subTest(stage=stage):
                ap = self.approval_record(stage, "approve", "I do not approve.")
                with self.assertRaisesRegex(SH.Refused, "plain approval"):
                    approval.approve(self.root, stage, "reply", "approve", [], "signed")
                self.assertIn("test: plain approval words", [c["check"] for c in self.replay_approval(stage, ap)])

    def test_bare_yes_does_not_approve_owner_or_finish(self):
        for stage in ("3", "5"):
            with self.subTest(stage=stage):
                ap = self.approval_record(stage, "yes", "yes")
                with self.assertRaisesRegex(SH.Refused, "plain approval"):
                    approval.approve(self.root, stage, "reply", "yes", [], "signed")
                self.assertIn("test: plain approval words", [c["check"] for c in self.replay_approval(stage, ap)])

    def test_mock_headers_on_finish_replay(self):
        ap = self.approval_record("5", QUOTE, QUOTE)
        self.assertEqual(self.replay_approval("5", ap), [])
        for key, speaker, label in (("signoff", "Analyst", "mock"), ("capture", "Stakeholder", "Rehearsal")):
            with self.subTest(speaker=speaker):
                rel = ap[key]["path"]
                path = self.root / rel
                original = path.read_text()
                path.chmod(0o644)
                path.write_text(f"LABEL: {label}\n" + original)
                failures = self.replay_approval("5", {**ap, key: ref_of(self.root, rel)})
                self.assertEqual(len(failures), 1, failures)
                self.assertIn(f"mock {speaker}", failures[0]["detail"])
                path.write_text(original)


ANSWERS = ("yes", " Yep! ", "YEAH", "ok.", "“Okay”", "SuRe…", "(Y)")
QUESTION = "Lock Stage 1 as written? yes/no"


class ConfirmationPairs(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.base = Path(tmp.name) / "base"
        F.build_r_project(str(cls.base), last=2)
        F.add_stage2(str(cls.base), str(cls.base.parent / "pin"))
        for stage in SH.STAGES:
            (cls.base / SH.lock_rel(stage)).unlink()

    def project(self, question=QUESTION, answer="yes", who="lead", stage="1", times=("11:00", "11:02")):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = shutil.copytree(self.base, Path(tmp.name) / "case")
        for cid, speaker, words, time in (("ask", who, question, times[0]), ("answer", "stakeholder", answer, times[1])):
            SH.capture(root, stage, cid, speaker, f"2026-11-09T{time}:00-06:00", words.encode())
        return root

    def test_write_and_replay(self):
        for stage in SH.STAGES:
            for answer in ANSWERS:
                with self.subTest(stage=stage, answer=answer):
                    root = self.project(QUESTION.replace("1", stage), answer, stage=stage)
                    digest = sha256_file(root / SH.SUBJECT[stage])
                    lk = SH.lock(root, stage, "answer", answer, digest, question_capture="ask")
                    self.assertEqual(lk["lock_question"]["id"], "ask")
                    gate = stage_gates.g1 if stage == "1" else stage_gates.g2
                    self.assertEqual(gate(root)["result"], "PASS")

    def test_plain_question_without_stage(self):
        for question in ("Lock it? yes/no", "Lock it?", "Approve it? Yes/No"):
            with self.subTest(question=question):
                root = self.project(question)
                SH.lock(root, "1", "answer", "yes", question_capture="ask")
                self.assertEqual(stage_gates.g1(root)["result"], "PASS")

    def test_record_speaker_must_match_question_header(self):
        root = self.project(who="owner")
        rec = F.rj(root, SH.record_rel("1"))
        rec["captures"][-2]["speaker"] = "lead"
        SH.write_sums(root, "1", rec)
        F.wj(root, SH.record_rel("1"), rec)
        with self.assertRaisesRegex(SH.Refused, "bare Stakeholder"):
            SH.lock(root, "1", "answer", "yes", question_capture="ask")

    def test_simulated_marker_keeps_the_plain_lock_path(self):
        root = self.project(answer=SIM)
        F.wj(root, "run_start.json", {"simulation_mode": True})
        for stage in SH.STAGES:
            rec = F.rj(root, SH.record_rel(stage))
            F.wj(root, SH.record_rel(stage), {**rec, "mode": "SIMULATED"})
        lk = SH.lock(root, "1", "answer", SIM)
        self.assertNotIn("lock_question", lk)
        self.assertEqual(lk["by"], SIM)
        self.assertEqual(stage_gates.g1(root)["result"], "PASS")

    def test_cli_requires_hash(self):
        root = self.project()
        args = ["lock", str(root), "--stage", "1", "--capture", "answer", "--quote", "yes",
                "--question-capture", "ask"]
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(SH.main(args), 1)
            self.assertEqual(SH.main(args + ["--expect-sha256", sha256_file(root / SH.SUBJECT["1"])]), 0)
        self.assertEqual(stage_gates.g1(root)["result"], "PASS")

    def test_refuse_invalid_pairs(self):
        for opts in ([dict(answer=a) for a in ("no", "nope", "not yet", "wait", "yes but wait", "not yes")]
                     + [dict(question=q) for q in ("Stage 1 ready?", "Lock Stage 2?", "Lock Stage 1.",
                                                   "Don’t lock Stage 1?", "Do not approve Stage 1? yes/no")]
                     + [dict(who="owner"), dict(who="stakeholder"), dict(times=("11:02", "11:02")),
                        dict(times=("11:03", "11:02"))]):
            with self.subTest(opts=opts), self.assertRaisesRegex(SH.Refused, "bare Stakeholder"):
                answer = opts.get("answer", "yes")
                SH.lock(self.project(**opts), "1", "answer", "yes" if "yes" in answer else answer, question_capture="ask")

    def test_missing_evidence_and_binding(self):
        root = self.project()

        with self.assertRaisesRegex(SH.Refused, "Stakeholder capture"):
            SH.lock(root, "1", "ask", "Lock Stage 1")
        with self.assertRaisesRegex(SH.Refused, "expected sha256"):
            SH.lock(root, "1", "answer", "yes", "0" * 64, "ask")
        with self.assertRaisesRegex(SH.Refused, "strictly later"):
            SH.lock(self.project(times=("08:58", "08:59")), "1", "answer", "yes", question_capture="ask")
        SH.lock(root, "1", "answer", "yes", question_capture="ask")
        with (root / SH.SUBJECT["1"]).open("a") as f:
            f.write(" ")
        self.assertEqual(stage_gates.g1(root)["result"], "FAIL")

    def test_intervening_message_at_write_and_replay(self):
        root = self.project()
        SH.lock(root, "1", "answer", "yes", question_capture="ask")
        SH.capture(root, "1", "middle", "owner", "2026-11-09T11:01:00-06:00", b"Another point.")
        self.assert_pair_fails(root)
        (root / SH.lock_rel("1")).unlink()
        with self.assertRaisesRegex(SH.Refused, "immediately"):
            SH.lock(root, "1", "answer", "yes", question_capture="ask")

    def assert_pair_fails(self, root):
        g = Gate("test", root)
        SH.lock_checks(g, "1", SH.conversation_checks(g, "1"), [])
        self.assertIn("Stage 1 Stakeholder lock: confirmation pair",
                      [c["check"] for c in g.checks if c["result"] == "FAIL"])

    def test_replay_binds_question_even_after_conversation_rehashed(self):
        root = self.project()
        lk = SH.lock(root, "1", "answer", "yes", question_capture="ask")
        path = root / lk["lock_question"]["path"]
        path.chmod(0o644)
        path.write_text(path.read_text().replace("as written", "now"))
        path.chmod(0o444)
        self.assert_pair_fails(root)
        rec = F.rj(root, SH.record_rel("1"))
        rec["captures"][-2]["sha256"] = sha256_file(path)
        SH.write_sums(root, "1", rec)
        F.wj(root, SH.record_rel("1"), rec)
        self.assert_pair_fails(root)


class HarnessLocks(unittest.TestCase):
    def setUp(self):
        # Reuse the synthetic CLI run without inheriting the harness test methods.
        self.h = test_hardened_harness.Harness()
        self.addCleanup(self.h.doCleanups)
        self.h.setUp()

    def lock(self, actor, words=QUOTE, code=0):
        return self.h.cli("lock", 1, "--by", actor, "--approval", words, code=code)

    def test_pair_write_and_verify(self):
        h = self.h
        for i, answer in enumerate(ANSWERS):
            with self.subTest(answer=answer):
                h.root = h.home / f"pair{i}"
                h.cli("init", "--brief", h.note, "--db", h.home / "db", "--case-id", "pair")
                h.put("stage1/stage1_decision.md", "Consider waiting.")
                h.stakeholder(1)
                h.gate(1)
                self.lock("stakeholder", f"Parent: {QUESTION}\nStakeholder: {answer}")
                self.assertIn("PASS", h.cli("verify", 1))

    def test_plain_pair_and_earlier_approvals_still_lock(self):
        h = self.h
        for i, words in enumerate(("Parent: Lock it? yes/no\nStakeholder: yes", "Approved? Yes, I approve.",
                                   "Lock it? I approve", "Do you agree? I confirm.",
                                   "Parent: Lock Stage 1?\nStakeholder: Yes, I approve.")):
            with self.subTest(words=words):
                h.root = h.home / f"plain{i}"
                h.cli("init", "--brief", h.note, "--db", h.home / "db", "--case-id", "plain")
                h.put("stage1/stage1_decision.md", "Consider waiting.")
                h.stakeholder(1)
                h.gate(1)
                self.lock("stakeholder", words)
                self.assertIn("PASS", h.cli("verify", 1))

    def test_pair_stage_two_and_invalid_replay(self):
        h = self.h
        h.framing()
        h.gate(2)
        pair = "Parent: Approve Stage 2?\nStakeholder: yes"
        h.cli("lock", 2, "--by", "stakeholder", "--approval", pair)
        self.assertIn("PASS", h.cli("verify", 2))
        path = h.root / "stage2/lock.json"
        self.rewrite(path, {**read(path), "approval": pair.replace("yes", "wait")})
        self.rewrite(h.root / "gates/stage2_lock.json", dict(mode="REAL", **ref(h.root, path)))
        self.assertIn("confirmation pair", h.cli("verify", 2, code=2))

    def test_pair_refusals(self):
        self.h.stakeholder(1)
        self.h.gate(1)
        for words in (["Lock Stage 1?", "Parent: Lock Stage 1?", "Parent: Lock Stage 1\nStakeholder: yes",
                       "Owner: Lock Stage 1?\nStakeholder: yes", "Parent: Ready Stage 1?\nStakeholder: yes",
                       "Parent: Lock Stage 2?\nStakeholder: yes", "Parent: Don't lock Stage 1?\nStakeholder: yes",
                       "Parent: Lock Stage 1?\nOwner: wait\nStakeholder: yes", "Lock it?", "Lock Stage 1?\nyes",
                       "Approve? yes", "Parent: Lock it?", "Parent: Lock Stage 1?\nStakeholder: Approve?",
                       "Parent: Should we wait?\nStakeholder: I approve."]
                      + [f"Parent: Lock Stage 1?\nStakeholder: {a}" for a in ("no", "nope", "not yet", "wait", "yes but wait")]):
            with self.subTest(words=words):
                self.lock("stakeholder", words, code=2)

    def test_pair_keeps_advisor_and_number_checks(self):
        h = self.h
        h.stakeholder(1)
        h.gate(1)
        for detail in ("[PROPOSED]", "8432"):
            words = f"Parent: Lock Stage 1 with {detail}? yes/no\nStakeholder: yes"
            self.assertIn("updated 4-line recap", self.lock("stakeholder", words, code=2))
        self.lock("stakeholder", "Stakeholder: Approved. Any questions?")
        self.assertIn("PASS", h.cli("verify", 1))

    def test_finish_pair_requires_signoff(self):
        root = self.h.root
        gate = dict(attempt_id="finish")
        item = dict(receipt=gate, by="stakeholder", lock_kind="stakeholder", mode="REAL",
                    locked_at_epoch_ns=3, approval="Parent: Lock Stage 5? yes/no\nStakeholder: ok")
        rec = dict(checked_at_epoch_ns=1)
        with self.assertRaisesRegex(ValueError, "sign-off"):
            evidence.locker(root, 5, item, rec)
        path = evidence.signoff_path(root, gate)
        save(path, dict(by="analyst", mode="REAL", receipt=gate, reply="signed off", signed_at_epoch_ns=2))
        item["signoff"] = ref(root, path)
        evidence.locker(root, 5, item, rec)
        with self.assertRaisesRegex(ValueError, "confirmation pair"):
            evidence.locker(root, 5, {**item, "approval": item["approval"].replace("ok", "no")}, rec)

    def test_real_refuses_simulated_actor(self):
        self.h.stakeholder(1)
        self.h.gate(1)
        for actor in (SIM, SIM.lower(), " Simulated_Stakeholder_Lock "):
            with self.subTest(actor=actor):
                self.assertIn("forbidden", self.lock(actor, code=2))

    def test_real_refuses_simulated_approval_words(self):
        self.h.stakeholder(1)
        self.h.gate(1)
        for token in (SIM, SIM.lower()):
            with self.subTest(token=token):
                self.assertIn("forbidden", self.lock("stakeholder", f"Approved {token}", code=2))

    def test_simulation_requires_simulated_actor_and_labels_evidence(self):
        h = self.h
        h.root = h.home / "simulation"
        h.cli("init", "--simulation", "--brief", h.note, "--db", h.home / "db", "--case-id", "sim")
        h.put("stage1/stage1_decision.md", "Consider waiting.")
        h.stakeholder(1)
        self.assertEqual(h.gate(1)["mode"], "SIMULATED")
        self.assertIn(SIM, self.lock("stakeholder", code=2))
        self.lock(SIM)
        for path in ("stage1/lock.json", "gates/stage1_lock.json"):
            self.assertEqual(read(h.root / path)["mode"], "SIMULATED")
        self.assertIn("PASS", h.cli("verify", 1))

    def rewrite(self, path, data):
        path.chmod(0o644)
        self.h.put(path, data).chmod(0o444)

    def test_verify_rechecks_directly_rewritten_lock_and_registry(self):
        h = self.h
        h.stakeholder(1)
        h.close(1)
        path = h.root / "stage1/lock.json"
        original = read(path)
        for edits, reason in ((dict(by=SIM, lock_kind=SIM, mode="SIMULATED"), "lock mode"),
                              (dict(approval=f"Approved {SIM}"), "forbidden")):
            with self.subTest(edits=edits):
                lock = {**original, **edits}
                self.rewrite(path, lock)
                self.rewrite(h.root / "gates/stage1_lock.json", dict(mode=lock["mode"], **ref(h.root, path)))
                self.assertIn(reason, h.cli("verify", 1, code=2))

    def test_flip_with_updated_timing_hash_invalidates_receipt_and_next_gate(self):
        h = self.h
        h.framing()
        start = h.root / "run_start.json"
        old_hash, stat = sha256_file(start), start.stat()
        self.rewrite(start, dict(read(start), simulation_mode=True))
        os.utime(start, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        log = h.root / "timings.log"
        self.assertIn(old_hash, log.read_text())
        log.write_text(log.read_text().replace(old_hash, sha256_file(start)))
        self.assertIn("unverified runner or path", h.cli("verify", 1, code=2))
        rec = h.gate(2, code=1)
        self.assertEqual(rec["verdict"], "FAIL")
        self.assertTrue(any("unverified runner or path" in c["detail"] for c in rec["checks"]))


OFFER = ("Frame A [PROPOSED from BRIEF] Review expansion at 9%.\n"
         "Frame B [OWNER] Review staffing levels.\nRecommend A\n")
REPLY = "[STAKEHOLDER] That one. Let's use 8% instead of 9%.\n"
BLOCK = ("Frame: A — Review expansion.\nNumbers: 8%, not 9%\nExclusions: exclude Canada\n"
         "Confirm to lock: Does this match what you want to lock?")
LOG = OFFER + REPLY + BLOCK
DECISION = "Review expansion at 8%. Exclude Canada."
SOURCE = "Consider expansion at 9%."
DEFERRED = ("I will approve tomorrow", "I approve pending legal review", "I approve. Actually, scratch that.",
            "I approve Stage 2", "I disagree with the lock", "Nope, lock it later", "I approve after legal signs off.")
STILL_LOCKS = ("No problem I approve", "Lock it, no changes.", "Go ahead, locked", "Confirm Stage 1 as written, lock it")
REASSURED = ("I have no concerns, lock it", "Approved, no need to wait", "No worries, I approve", "Approved, no notes.",
             "Lock it, no worries.", "I approve, no concerns.", "Lock it, no further comments.")
SIM_VARIANTS = ("SIMULATED-STAKEHOLDER-LOCK", "Simulated stakeholder lock", "simulated_stakeholder lock, approved")


R8_REFUSED = (
    "Approve it when legal is done.", "Finance approved the budget. I'll get back to you.",
    "I need to check with legal before I approve.", "Agreed on the frame; the numbers need work.",
    "Approved. Ask me again Monday though.", "I would have approved it last week.",
    "Approved by the board? Then lock it.", "I agree with A but want to revisit the cap.",
    "Confirm the cap with finance, then lock it.")
R8_RELATED = (
    # another approver
    "Finance approved the budget.", "The board approved.", "Sam approved the numbers.", "Approved by legal.",
    "Legal's approved it.", "Finance: approved.", "Let legal approve it.", "Ask finance to confirm it.",
    "Someone needs to approve this.",
    # hypothetical, conditional or a second step
    "I'd have approved it.", "I would’ve signed off on this.", "I was about to approve.",
    "Lock it when finance confirms.", "When legal is done, approve it.", "Check the cap with finance. Then lock it.",
    "Fix the cap, then lock it.", "Confirm the cap with finance and lock it.", "Legal signed off? Lock it.",
    # partial, or something kept open
    "Partially approved.", "Lock it apart from the cap.", "Agreed on the frame, but the cap is too high.",
    "Approved, cap TBD.", "Approved, but leave the rate open.", "I agree with A. I want to revisit the cap.",
    "Approved. The numbers need work.", "Approved. I'll get back to you on the cap.",
    "Approved. Let me run it by legal first.", "Approved, but legal still needs to sign off.",
    "Approved. Give me a day.")
R8_LOCKS = (
    "Approved.", "Lock it.", "No rush, approved.", "Approved, don't forget to notify Sam.", "Yes, lock it.",
    "I've approved it.", "We all agreed on this, lock it.", "Everything's approved.", "Frame A approved.",
    "Agreed on the frame and the numbers.", "I agree with A.", "Confirm Stage 1 with no changes.",
    "Finance approved the budget. Lock it.", "Legal has signed off, so go ahead.", "The board and I approve.",
    "I checked with legal and I approve.", "Approved. Legal approved it too.",
    "I would have approved it last week. Lock it.", "Great, then lock it.", "Looks good. Then lock it.",
    "No changes, then lock it.", "Lock it, then start the analysis.", "Lock it whenever you're ready.",
    "Ready when you are, lock it.",
    "Approved. Let me know when it's ready.", "Approved. I'll get back to you on the deck.",
    "Approved. Ask Sam for the data.", "Approved. We can revisit after the pilot.",
    "Approved, nothing needs to change.", "Nice work, approved.", "nice work approved", "I need you to lock it.")


class RecapTests(unittest.TestCase):
    def check(self, log=LOG, decision=DECISION, quote="Approved.", mode="REAL"):
        return stage1_advisor.check(log, SOURCE, decision, quote=quote, mode=mode)

    def test_clean_lock_and_revision(self):
        expected = ({"8.0"}, {"8.0", "9.0"})
        for log in (LOG, LOG + "\n[STAKEHOLDER] Yes", LOG.replace("[STAKEHOLDER]", "Choice A:")):
            self.assertEqual(self.check(log), expected)
        first = OFFER + "Choice A: Fine.\n" + BLOCK.replace("8%, not 9%\nExclusions: exclude Canada", "9%\nExclusions: None")
        revised = first + "\n" + REPLY + BLOCK
        self.assertEqual(self.check(revised), expected)
        with self.assertRaises(ValueError):
            self.check(revised, "Review expansion at 9%.")
        for label in ("Custom", "Owner-corrected", "A:", "A -", "A (chosen)", ""):
            self.check(LOG.replace("A —", label))

    def test_sources(self):
        for tag in ("BRIEF", "PROPOSED from BRIEF", "PROPOSED from SOURCE: policy", "SOURCE: policy"):
            self.check(LOG.replace("PROPOSED from BRIEF", tag))
        for tag in ("INDEX: NYC DOB", "PROPOSED from INDEX: NYC DOB"):
            self.check(LOG.replace("PROPOSED from BRIEF", tag).replace("at 9%", "at 500 complaints"))
        for tag in ("PROPOSED", "OWNER", "PROPOSED from INDEX: missing", "PROPOSED from INDEX: NYC DOB",
                    "PROPOSED from SOURCE: ", "PROPOSED from INDEX: ", "UNKNOWN"):
            with self.subTest(tag=tag), self.assertRaises(ValueError):
                self.check(LOG.replace("PROPOSED from BRIEF", tag))
        with self.assertRaisesRegex(ValueError, "not found"):
            self.check(LOG.replace("at 9%", "at 42%"))

    def test_offer_and_structure(self):
        for bad in (OFFER + REPLY, OFFER + BLOCK, BLOCK + OFFER + REPLY, LOG[:-1], LOG.replace("Frame: A", "Frame: C"),
                    LOG.replace("Review expansion at", "We should expand at"), LOG.replace("A —", "A — I recommend"),
                    LOG.replace("Recommend A", "Recommend B\nRecommend A"), LOG.replace("Recommend A", "Recommend C"),
                    LOG.replace("Recommend A", "Frame C [OWNER] Quality.\nRecommend A"),
                    LOG.replace("Recommend A", ""), LOG.replace("Frame: A — Review expansion.", "Frame: "),
                    LOG.replace("8%, not 9%\nExclusions: exclude Canada", ""), LOG.replace("Numbers:", "\nNumbers:"),
                    LOG.replace("Numbers:", "Numbers and"), LOG + "\nFrame: A — Review expansion."):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.check(bad)
        for reply in ("Choice B: Actually staffing.", "[STAKEHOLDER] If legal agrees.", "[STAKEHOLDER] Use 7%."):
            with self.assertRaisesRegex(ValueError, "stale"):
                self.check(LOG + "\n" + reply)
        with self.assertRaisesRegex(ValueError, "introduces untraced number"):
            self.check(LOG.replace("8%, not", "4%, not"), DECISION.replace("8%", "4%"))

    def test_record_parity(self):
        for decision in ("Expansion. Exclude Canada.", DECISION + " And 9%.", DECISION + " Cap 12%.",
                         "Frame B: " + DECISION, "Staffing levels 8%, exclude Canada.", "Expansion at 8%.",
                         "Expansion at 8%. Include Canada.", DECISION + "\nPARAM cap 9%"):
            with self.subTest(decision=decision), self.assertRaises(ValueError):
                self.check(decision=decision)
        self.check(decision=DECISION + " Not 9%.")
        for clause in ("excluding pilot accounts", "no enterprise tier", "exclude Canada"):
            log = LOG.replace("exclude Canada", clause)
            self.check(log, "Expansion 8%. " + clause)
            with self.assertRaises(ValueError):
                self.check(log, "Expansion 8%.")
        none = LOG.replace("8%, not 9%\nExclusions: exclude Canada", "None\nExclusions: None")
        self.check(none, "Expansion")
        for n in ("9%", "8%", "7%"):
            with self.assertRaises(ValueError):
                self.check(none, "Expansion " + n)

    def test_leave_out_after_subject_requires_confirmed_exclusion(self):
        decision = "Expansion at 8%. We will leave contract work out."
        with self.assertRaisesRegex(ValueError, "decision scope exclusions differ"):
            self.check(LOG.replace("exclude Canada", "none"), decision)
        self.check(LOG.replace("exclude Canada", "contract work"), decision)

    def test_exclusion_phrases(self):
        for phrase in ("exclude", "excluding", "not", "no", "without", "drop", "instead of", "replacing", "except", "don’t use"):
            with self.subTest(phrase=phrase):
                self.check(LOG.replace("not 9%", phrase + " 9%"), DECISION + " " + phrase + " 9%.")

    def test_whole_message_lock(self):
        for words in STILL_LOCKS + REASSURED + R8_LOCKS + (
                "Yes", "Good to lock.", "Lock it. We can't keep waiting on this.",
                "Lock it. I'll review the deck tomorrow.", "Looks right, lock it.", "Yes, matches what I want to lock.",
                "I'm signing off on Stage 1.", "I'm signing off.", "You've got my approval for Stage 1.",
                "Consider this my approval.", "Lock it. No more waiting.", "Approved. On to Stage 2!"):
            with self.subTest(words=words):
                self.assertTrue(SH.captured_lock(words, words, "1", LOG))
                self.check(quote=words)
        self.check(quote=SIM, mode="SIMULATED")
        for words in DEFERRED + R8_REFUSED + R8_RELATED + (
                "Lock it at 7%.", "Approved, use 7%.", "Approved. 9% seems high.", "Approved if legal agrees.",
                "Lock it once finance signs off.", "Lock it upon approval.", "I approve. Need signoff from legal.",
                "Approved. Cap to be confirmed.", "Approved, but the numbers are off.", "Approved pending review.",
                "Approved subject to review.", "Approved. Check with finance.", "Approved for now.", "Tentatively approved.",
                "Approved. Hold.", "Lock it in an hour.", "Lock it first thing Monday.", "Lock it EOD.", "Lock it tomorrow.",
                "I approve the budget.", "I approve the numbers.", "I approve most of it.", "Dana should approve it.",
                "Let Dana lock it.", "Ask Sam to approve.", "I thought this was approved.", "I approve. Disregard.",
                "Approved. Strike that.", "Approved. Never mind.", "Approved. Cancel.", "I approve. Switch to B.",
                "I approve. Use B.", "Approved. Let's do B.", "Go with B.", "I approve. Double the cap.",
                "Lock it without the cap.", "Approved. Skip the cap.", "Update the cap and lock it.",
                "Lock it. Drop the cap.", "Approved. Add Canada.", "Approved. Go with B."):
            with self.subTest(words=words):
                self.assertFalse(SH.captured_lock(words, words, "1", LOG))
                with self.assertRaisesRegex(ValueError, "updated 4-line recap.*clean confirmation"):
                    self.check(quote=words)
        for words in SIM_VARIANTS + (SIM, "Approved (simulation)"):
            with self.assertRaises(ValueError):
                self.check(quote=words)
        self.assertFalse(SH.captured_lock("Approved.", "Approved. 9% seems high.", "1", LOG))

    def test_quantities(self):
        for token, magnitude in (("50bps", 50), ("50 bps", 50), ("50 basis points", 50), ("10x", 10),
                                 ("1.5x", 1.5), ("50 grand", 50000), ("a quarter", .25), ("quarter of", .25),
                                 ("half", .5), ("$40 thousand", 40000), ("$1.5 million", 1500000),
                                 (".5%", .5), ("twenty-five percent", 25), ("forty-five thousand", 45000)):
            with self.subTest(token=token):
                expected = {str(float(magnitude))}
                self.assertEqual(SH.numbers(token, words=True), expected)
                self.assertEqual(stage1_advisor.numbers(token), expected)
                active, _ = self.check(LOG.replace("8%", token), DECISION.replace("8%", token))
                self.assertEqual(active, expected)
        self.assertFalse(stage1_advisor.numbers("Q1 next quarter first quarter"))


class ProjectRecap(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def project(self, extra=(), final="Yes", simulated=False, decision=None, log=LOG, threshold=None):
        F.wt(self.root, stage1_advisor.LOG, log)
        F.wj(self.root, "run_start.json", {"simulation_mode": simulated})
        first_block = log[log.index("Frame:"):].split("\n[STAKEHOLDER]")[0]
        events = [("lead", OFFER), ("stakeholder", REPLY.split(" ", 1)[1].strip()), ("lead", first_block),
                  *extra, ("stakeholder", final)]
        captures = [dict(id=str(i), speaker=speaker, timestamp=f"2026-01-01T00:00:{i:02}Z")
                    for i, (speaker, _) in enumerate(events)]
        conv = SH.Conversation(dict(captures=captures), {str(i): body for i, (_, body) in enumerate(events)}, SOURCE)
        lock = dict(capture=captures[-1]["id"], quote=final)
        g = Gate("test", self.root)
        decision = decision or dict(decision_statement=DECISION)
        if threshold is None:
            return stage1_advisor.project_check(g, decision, conv, lock)
        with patch.object(SH, "conversation_checks", side_effect=[conv, None]), patch.object(
                SH, "lock_checks", return_value=lock), patch.object(SH, "source_checks"), patch.object(
                stage_gates, "stage2_term_checks"), patch.object(g, "load", return_value=decision), patch(
                "os.path.lexists", return_value=True):
            stage_gates.stage2_conversation_checks(g, dict(threshold=threshold))
        return next(c["result"] for c in g.checks if c["check"].startswith("Framing threshold"))

    def test_capture_and_record_binding(self):
        self.assertIsNone(self.project(log=LOG.replace("That one.", "Fabricated quote.")))
        self.assertIsNone(self.project([("lead", BLOCK.replace("8%", "9%"))]))
        for decision in ("Expansion. Exclude Canada.", "Expansion 8%.", "Staffing levels 8%. Exclude Canada.",
                         "Frame B: " + DECISION, DECISION + " Use 17%."):
            with self.subTest(decision=decision):
                self.assertIsNone(self.project(decision={"decision_statement": decision}))

    def test_capture_order_and_revisions(self):
        self.assertEqual(self.project(), ({"8.0"}, {"8.0", "9.0"}))
        self.assertIsNotNone(self.project(final=SIM, simulated=True))
        self.assertIsNone(self.project(final="Lock it. Use 7%."))
        change = ("stakeholder", "Use 7%.")
        self.assertIsNone(self.project([change, ("lead", "Ready?")]))
        revised = BLOCK.replace("8%", "7%")
        self.assertEqual(self.project([change, ("lead", revised)], log=LOG + "\n[STAKEHOLDER] Use 7%.\n" + revised,
                                      decision=dict(decision_statement=DECISION.replace("8%", "7%")))[0], {"7.0"})

    def test_nested_leaves_and_unlogged_withdrawal(self):
        self.assertIsNone(self.project(decision=dict(decision_statement=DECISION, rules={"Require 85% approval": True})))
        self.assertIsNotNone(self.project(decision=dict(decision_statement="Review expansion at 8%.", exclusions=["Canada"])))
        log = "Frame A [OWNER] Expansion\nRecommend A\n" + BLOCK
        for body in (log.replace(", not 9%", ""), LOG):
            self.assertEqual(self.project(log=body, threshold={"nested": ["rate\n8%"]}), "PASS")
            self.assertEqual(self.project(log=body, threshold={"nested": ["rate\n9%"]}), "FAIL")
        self.assertIsNone(self.project(decision=dict(decision_statement=DECISION, extra=[{"rate": "reuse\n9%"}])))
        self.assertIsNotNone(self.project(decision=dict(decision_statement="Review expansion. Exclude Canada.",
                                                       extras=[{"nested": "rate\n8%"}])))


class HarnessRecap(unittest.TestCase):
    def setUp(self):
        self.h = test_hardened_harness.Harness()
        self.addCleanup(self.h.doCleanups)
        self.h.setUp()

    def test_log_conversation_and_live_statistics(self):
        h = self.h
        for words in ("Three months and two accounts.", "That one.", "One more thing", "March 14", "Jan 5",
                      "This one, which one, the first one, the second one, no one, any one, every one."):
            with self.subTest(words=words), h.fork_run():
                h.put(stage1_advisor.LOG, h.advisor(words))
                h.gate(1)
        for words in ("32 rows", "1 record", "March 14 rows", "two accounts and 54.3%", "| count |"):
            with self.subTest(words=words), h.fork_run():
                h.put(stage1_advisor.LOG, h.advisor(words))
                self.assertIn("possible live statistic", str(h.gate(1, 1)))
        h.stakeholder(1)
        h.put("stage1/stage1_decision_v2.md", "Consider waiting. Win rate 54.3%.")
        self.assertIn("possible live statistic", str(h.gate(1, 1)))

    def test_clean_confirmation_at_write_and_replay(self):
        h = self.h
        h.stakeholder(1)
        h.gate(1)
        for words in ("Lock it tomorrow.", "Approved. Skip the cap.", "Approved. 9% seems high."):
            with self.subTest(words=words):
                refusal = h.cli("lock", 1, "--by", "stakeholder", "--approval", words, code=2)
                self.assertIn("updated 4-line recap", refusal)
        h.cli("lock", 1, "--by", "stakeholder", "--approval", "Good to lock.")
        self.assertIn("PASS", h.cli("verify", 1))
        h.root = h.home / "sim"
        h.cli("init", "--simulation", "--brief", h.note, "--db", h.home / "db", "--case-id", "sim")
        h.put("stage1/stage1_decision.md", "Consider waiting.")
        h.stakeholder(1)
        h.gate(1)
        h.cli("lock", 1, "--by", SIM, "--approval", SIM)
        self.assertIn("PASS", h.cli("verify", 1))

    def test_replaced_brief_threshold(self):
        h = self.h
        h.note.write_text("Use 90% instead of 95%.\nPARAM threshold 90%")
        h.put("stage1/stage1_decision.md", "Consider waiting. Use 90%.")
        h.stakeholder(1)
        h.gate(1)
        h.cli("lock", 1, "--by", "stakeholder", "--approval", "Yes")
        h.cli("catalog")
        h.stakeholder(2)
        for value in ("95%", "95.0"):
            with h.fork_run():
                h.put("stage2/stage2_question.md", f"Use {value}?")
                self.assertIn("discarded Stage 1", str(h.gate(2, 1)))
        h.put("stage2/stage2_question.md", "Use 90%?")
        h.gate(2)


PAIR_REFUSED = (("Lock it? yes/no", "yes?"), ("Should we defer the lock?", "yes"),
                ("Do you need more time to approve?", "yes"), ("Any changes before I lock it? yes/no", "yes"),
                ("Anything to change before we lock Stage 1? yes/no", "yes"),
                ("Do you approve, or do you want changes? yes/no", "yes"),
                ("Should I lock it or keep revising? yes/no", "yes"), ("Lock it? yes/no", "Yes, but wait"))
PAIR_OK = (("Lock it? yes/no", "yes"), ("Lock it? yes/no", "Yes!"), ("Lock Stage 1? yes/no", "yes"),
           ("Lock it? yes/no", "Yes, please"), ("Lock it? yes/no", "Yes, lock it"),
           ("Lock it? yes/no", "yes, go ahead"), ("Lock it? yes/no", "yes, approved"),
           ("Lock it? yes/no", "Yup"), ("Lock it? yes/no", "Yes, looks good."))


class Stage1ConfirmationPairs(unittest.TestCase):  # B3
    setUpClass = classmethod(ConfirmationPairs.setUpClass.__func__)
    project = ConfirmationPairs.project

    def test_pairs_in_project(self):
        for question, answer in PAIR_OK:
            with self.subTest(question=question, answer=answer):
                root = self.project(question, answer)
                SH.lock(root, "1", "answer", answer, question_capture="ask")
                self.assertEqual(stage_gates.g1(root)["result"], "PASS")
        for question, answer in PAIR_REFUSED:
            with self.subTest(question=question, answer=answer):
                root = self.project(question, answer)
                with self.assertRaisesRegex(SH.Refused, "bare Stakeholder"):
                    SH.lock(root, "1", "answer", answer, question_capture="ask")
                F.wj(root, SH.lock_rel("1"), dict(stage="1", capture="answer", quote=answer, by="stakeholder",
                                                  mode="REAL", lock_question={"id": "ask"}))
                ConfirmationPairs.assert_pair_fails(self, root)

    def test_pairs_in_harness(self):
        h = test_hardened_harness.Harness()
        self.addCleanup(h.doCleanups)
        h.setUp()
        for i, (question, answer) in enumerate(PAIR_OK):
            with self.subTest(question=question, answer=answer):
                h.root = h.home / f"ok{i}"
                h.cli("init", "--brief", h.note, "--db", h.home / "db", "--case-id", "pair")
                h.put("stage1/stage1_decision.md", "Consider waiting.")
                h.stakeholder(1)
                h.gate(1)
                h.cli("lock", 1, "--by", "stakeholder", "--approval", f"Parent: {question}\nStakeholder: {answer}")
                self.assertIn("PASS", h.cli("verify", 1))
        path = h.root / "stage1/lock.json"
        original = read(path)
        holder = type("H", (), {"h": h})()
        for question, answer in PAIR_REFUSED:
            words = f"Parent: {question}\nStakeholder: {answer}"
            with self.subTest(words=words):
                HarnessLocks.rewrite(holder, path, {**original, "approval": words})
                HarnessLocks.rewrite(holder, h.root / "gates/stage1_lock.json",
                                     dict(mode="REAL", **ref(h.root, path)))
                self.assertIn("confirmation pair", h.cli("verify", 1, code=2))
        h.root = h.home / "refused"
        h.cli("init", "--brief", h.note, "--db", h.home / "db", "--case-id", "pair")
        h.put("stage1/stage1_decision.md", "Consider waiting.")
        h.stakeholder(1)
        h.gate(1)
        for question, answer in PAIR_REFUSED:
            with self.subTest(question=question, answer=answer):
                h.cli("lock", 1, "--by", "stakeholder", "--approval", f"Parent: {question}\nStakeholder: {answer}",
                      code=2)


def summary(values="8%", scope="Canada", frame="A — Review expansion."):
    return f"Frame: {frame}\nNumbers: {values}\nExclusions: {scope}\n{stage1_advisor.QUESTION}"


class StructuredRecap(unittest.TestCase):
    def check(self, recap, decision=DECISION, reply=REPLY, brief=SOURCE, quote="Yes"):
        return stage1_advisor.check(OFFER + reply + recap, brief, decision, quote=quote)

    def test_markdown_and_required_fields(self):
        block = ("## **Frame:** A — Review expansion.\n*Numbers:* 8%\n"
                 "- Exclusions: Canada\n> Confirm to lock: Does this match what you want to lock?")
        self.check(block)
        for i in range(4):
            lines = block.splitlines()
            del lines[i]
            with self.subTest(i=i), self.assertRaises(ValueError):
                self.check("\n".join(lines))

    def test_unclean_confirmations(self):
        cases = {
            "CX-L1/CL-O02": ("Approved. Leave Canada in.", "Approved. Move the deadline to Friday.",
                             "Lock it, but keep Canada in.", "Approved, but go lower on the limit.",
                             "Lock it. Mexico is out too.", "Approved, with the exception of Canada."),
            "CX-L2/CL-O03": ("Approved. Make that B.", "Approved. B is my choice.", "Approved, Frame B.",
                             "Lock in Frame B.", "Lock Frame B.", "Approved for Frame B."),
            "CX-L3/CL-O04": ("Approved barring objections.", "Approved, I think.", "Approved. Only the frame.",
                             "Lock it so long as legal is fine with it.", "Approved. Legal is still reviewing.",
                             "Lock it temporarily.", "Approved with caveats.", "Approved, just need Dana's OK."),
            "CX-L4": ("Approved. Sam has the final say.", "Approved. Over to Sam for sign-off."),
            "CX-L5": ("Lock it next year.", "Lock it this weekend."),
            "CX-L6": ("Approved. Scratch my approval.", "Approved. Strike my approval."),
            "CX-L7": ("Approved. Simulated only.", "Approved. This is a mock approval.")}
        for case, replies in cases.items():
            for reply in replies:
                with self.subTest(case=case, reply=reply), self.assertRaises(ValueError):
                    self.check(summary(), quote=reply)
        with self.assertRaisesRegex(ValueError, "stale"):
            self.check(summary() + "\n[STAKEHOLDER] Leave Canada in.\n[STAKEHOLDER] Yes")

    def test_direct_and_v1_locks_and_confirmed_repeats(self):
        # CX-E1, CX-E2, CL-O18, CL-O19
        for words in ("Yes, please.", "Yes, that matches.", "Yes, it does.", "Yes, exactly.", "Yes, lock it.",
                      "Yes, that matches what I want to lock.", "Yes, that's right.", "Yes, thanks.",
                      "Recap approved.", "That's the one. Lock it.", "I confirm the recap as written.",
                      "Lock this one in.", "I approve this one.", "I agree that this is ready.",
                      "Lock it at 8%.", "Yes, lock it at 8%.", "Yes, 8% is right. Lock it.", "Lock it: 8%, no Canada."):
            with self.subTest(words=words):
                self.check(summary(), quote=words)
                self.assertTrue(SH.captured_lock(words, words, "1", summary()))
        for words in ("Lock it at 9%.", "Lock it: 8%, no Mexico."):
            with self.assertRaises(ValueError):
                self.check(summary(), quote=words)

    def test_scope_parity(self):
        # CX-F3/F4/F5, CL-O07/O08/O09/O20
        with self.assertRaises(ValueError):
            self.check(summary(), DECISION + " Exclude Mexico.")
        for label in ("Canada excluded", "leave Canada out", "leave out Canada", "Canada out of scope",
                      "skip Canada", "exclude Canada"):
            for phrase in ("Canada is excluded.", "Leave Canada out.", "Canada is out of scope."):
                with self.subTest(label=label, phrase=phrase):
                    self.check(summary(scope=label), "Review expansion at 8%. " + phrase)
            with self.assertRaises(ValueError):
                self.check(summary(scope=label), "Review expansion at 8%.")
        for item in ("UK", "EU", "Mexico", "Tier 2", "accounts under 50 seats"):
            reply = REPLY + f"[STAKEHOLDER] Skip {item}.\n"
            for sep in ("; ", ", "):
                block = summary(scope="Canada" + sep + item)
                with self.subTest(item=item, sep=sep):
                    with self.assertRaises(ValueError):
                        self.check(block, DECISION, reply)
                    self.check(block, f"Review expansion at 8%.\n- Exclude Canada\n- Exclude {item}", reply)
                    self.check(block, f"Review expansion at 8%.\nExclusions:\n- Canada\n- {item}", reply)

    def test_frame_and_none(self):
        # CX-N2/N3, CL-O15
        with self.assertRaises(ValueError):
            self.check(summary("None", "None"), "Review expansion. Require 95%.", brief=SOURCE + " Require 95%.")
        block = summary("None.", "None.", "A — Review expansion at 8%.")
        with self.assertRaises(ValueError):
            self.check(block, "Review expansion.")
        self.assertEqual(self.check(block, "Review expansion at 8%.")[0], {"8.0"})
        self.check(summary(), DECISION + " Should the 40 stores expand under the 8% limit?", "[STAKEHOLDER] We run 40 stores.\n" + REPLY,
                   SOURCE + " We run 40 stores.")

    def test_custom_and_article(self):
        # CL-O21/O22
        for start in ("U.S.", "R&D", "E-commerce"):
            self.check(summary(frame=start + " pricing review."), "Review pricing at 8%. Exclude Canada.")
        self.check(summary("None", "None", "B — Review staffing levels."), "A review of staffing levels.")

    def test_quantities_and_equivalence(self):
        # CX-N1/N5, CL-O10/O17
        for token in ("24h", "$9MM", "April 15th", "7pts", "45d"):
            with self.subTest(token=token), self.assertRaisesRegex(ValueError, "untraced"):
                self.check(summary(token), "Review expansion at " + token + ". Exclude Canada.")
        for said, value in (("one hundred twenty-five", "125"), ("2 to 3 million", "$2M to $3M"),
                            ("eight and a half", "8.5"), ("March 31st", "March 31"), ("$5MM", "$5 million"),
                            ("November 20, 2026", "2026-11-20")):
            with self.subTest(said=said):
                self.assertEqual(SH.numbers(said, True), SH.numbers(value, True))
                self.check(summary(value), f"Review expansion at {value}. Exclude Canada.",
                           f"[STAKEHOLDER] Use {said}.\n")
        with self.assertRaisesRegex(ValueError, "untraced"):
            self.check(summary("25"), "Review expansion at 25. Exclude Canada.",
                       "[STAKEHOLDER] Use one hundred twenty-five.\n")

    def test_caps_and_numeric_scope(self):
        # CX-E3, CL-O12/O13
        for cap in ("not to exceed", "no more than", "no greater than", "not above", "stop if sales drop"):
            self.assertEqual(self.check(summary(cap + " 8%"), f"Review expansion, {cap} 8%. Exclude Canada.")[0],
                             {"8.0"})
        for n in (50, 90):
            item = f"accounts under {n} days"
            active, trace = self.check(summary("90-day pilot", item),
                                       f"Review expansion, 90-day pilot. Exclude {item}.",
                                       f"[STAKEHOLDER] 90-day pilot. Exclude {item}.\n")
            self.assertFalse({f"{n}.0", "90.0"} & (trace-active))

    def test_replacements_and_withdrawals(self):
        # CL-O05/O06/O14, CX-T7
        for phrase in ("8%, down from 9%", "8% (was 9%)", "8% rather than 9%", "limit lowered from 9% to 8%"):
            active, trace = stage1_advisor.check(OFFER.replace("PROPOSED from ", "") +
                "[STAKEHOLDER] Make it 8%.\n" + summary(phrase), SOURCE, DECISION)
            self.assertEqual(trace - active, {"9.0"})
        offer = "Frame A [BRIEF] Review expansion across 40 stores.\nRecommend A\n"
        brief = "Consider expansion across 40 stores over 2 years. We have a 9% limit."
        drop = "[STAKEHOLDER] I'm back in two weeks. Drop the limit.\n"
        for first in ("", "[STAKEHOLDER] Yes.\n" + summary("None", "None", "A — Review expansion at 9%.") + "\n"):
            log = offer + first + drop + summary("None", "None")
            self.assertEqual(stage1_advisor.check(log, brief, "Review expansion."), (set(), {"9.0"}))

    def test_pre_offer_clarification(self):
        # CL-O23, CX-D3/CL-O11
        log = "[STAKEHOLDER] My ceiling is 8%.\nFrame A [STAKEHOLDER] Review expansion under 8%.\nRecommend A\n"
        with self.assertRaises(ValueError):
            stage1_advisor.check(log + summary(), "", DECISION)
        stage1_advisor.check(log + "[STAKEHOLDER] Yes, that frame.\n" + summary(), "", DECISION)
        initial = "Please review expansion at 8%."
        with self.assertRaises(ValueError):
            stage1_advisor.check(OFFER + summary(), SOURCE, DECISION, [initial], "Yes",
                                 timeline={"stakeholder": [(1, initial)], "lead": [(2, OFFER + summary())]})
        with self.assertRaises(ValueError):
            stage1_advisor.check(OFFER + summary(), SOURCE, DECISION, [initial], "Yes",
                                 timeline={"stakeholder": [(1, initial)], "lead": [(2, OFFER), (3, summary())]})


class StructuredProject(unittest.TestCase):
    setUpClass = classmethod(ConfirmationPairs.setUpClass.__func__)
    project = ConfirmationPairs.project

    def test_capture_evidence(self):
        # CX-P1/P2/P4, CL-O01/O24
        block = "Frame:" + F.ADVISOR_ROUND.split("Frame:")[1]
        for post, question, edit, result in (
                ("", QUESTION, "Use 12 instead of 10.", "FAIL"),
                (block.replace("Frame:", "**Frame:**"), QUESTION, "Use 12 instead of 10.", "FAIL"),
                (block, "Should I email the deck?", "", "FAIL"),
                (block, QUESTION, "", "PASS")):
            with self.subTest(post=post, question=question, edit=edit):
                root = self.project(question, "Yes")
                if post:
                    SH.capture(root, "1", "recap", "lead", "2026-11-09T10:58:00-06:00", post.encode())
                if edit:
                    SH.capture(root, "1", "edit", "stakeholder", "2026-11-09T10:59:00-06:00", edit.encode())
                SH.lock(root, "1", "answer", "Yes")
                self.assertEqual(stage_gates.g1(root)["result"], result)
        SH.capture(root, "1", "again", "stakeholder", "2026-11-09T11:03:00-06:00", b"Lock it.")
        self.assertEqual(stage_gates.g1(root)["result"], "PASS")
        (root / SH.lock_rel("1")).unlink()
        SH.lock(root, "1", "again", "Lock it.")
        self.assertEqual(stage_gates.g1(root)["result"], "PASS")
        SH.capture(root, "1", "stop", "stakeholder", "2026-11-09T11:04:00-06:00",
                   b"I retract my approval. Do not lock.")
        self.assertEqual(stage_gates.g1(root)["result"], "FAIL")

    def test_malformed_lock(self):
        # CX-T5
        root = self.project()
        F.wj(root, SH.lock_rel("1"), {"capture": []})
        for gate in (stage_gates.g1, stage_gates.g2):
            rec = gate(root)
            self.assertEqual(rec["result"], "FAIL")
            self.assertTrue(any("invalid capture" in c["check"] for c in rec["checks"]))

    def test_handoff_question_keys_and_decimal(self):
        # CX-T1/T2/T6
        root = self.project()
        SH.capture(root, "1", "edit", "stakeholder", "2026-11-09T10:58:00-06:00", b"Use 0.00001 instead of 10.")
        block = "Frame:" + F.ADVISOR_ROUND.split("Frame:")[1].replace("Above 10", "Above 0.00001")
        SH.capture(root, "1", "recap", "lead", "2026-11-09T10:59:00-06:00", block.encode())
        F.wt(root, stage1_advisor.LOG, F.ADVISOR_ROUND + "[STAKEHOLDER] Use 0.00001 instead of 10.\n" + block)
        decision = F.rj(root, SH.SUBJECT["1"])
        decision["agreed_question"] = decision["agreed_question"].replace("10", "0.00001")
        F.wj(root, SH.SUBJECT["1"], decision)
        F.render_receipt_views(root, "1")
        SH.lock(root, "1", "answer", "yes", question_capture="ask")
        self.assertEqual(stage_gates.g1(root)["result"], "PASS")
        framing = F.rj(root, SH.SUBJECT["2"])
        original = framing["question_sentence"]
        for value, question, expected in ((0.00001, "0.00001", ("PASS", "PASS")),
                                          (5, "0.00001", ("FAIL", "PASS")),
                                          ({"above 10": "expand", "default": 0.00001}, "0.00001", ("FAIL", "PASS")),
                                          ("0.00001", "10", ("PASS", "FAIL"))):
            framing.update(threshold=value, question_sentence=original.replace("10", question))
            F.wj(root, SH.SUBJECT["2"], framing)
            checks = stage_gates.g2(root)["checks"]
            for prefix, result in zip(("Framing threshold traced", "Framing question respects"), expected):
                self.assertEqual([c["result"] for c in checks if c["check"].startswith(prefix)], [result])


class StructuredHarness(unittest.TestCase):
    setUp = HarnessRecap.setUp

    def test_revised_parameter_and_frame(self):
        # CX-H1/H2
        h = self.h
        with h.fork_run():
            first = h.advisor("Use 7%.")
            h.put(stage1_advisor.LOG, first + "\n[STAKEHOLDER] Use 8%.\n" +
                  summary("8%", "None", "A — Consider waiting.") + "\nPARAM cap 8%")
            h.put("stage1/stage1_decision.md", "Consider waiting. Use 8%.")
            h.gate(1)
            h.cli("lock", 1, "--by", "stakeholder", "--approval", "Lock it at 8%.")
            h.cli("verify", 1)
        log = h.advisor("That one.").replace("Recommend A", "Frame B [OWNER] Review staffing.\nRecommend A")
        h.put(stage1_advisor.LOG, log)
        h.gate(1)
        h.cli("lock", 1, "--by", "stakeholder", "--approval", "Frame A approved.")
        h.put("logs/stakeholder/stage1_v2.md", log + "\n[STAKEHOLDER] Switch to staffing.\n" +
              summary("None", "None", "B — Review staffing."))
        h.put("stage1/stage1_decision_v2.md", "Review staffing.")
        h.gate(1)
        h.cli("lock", 1, "--by", "stakeholder", "--approval", "Frame B approved.")
        h.cli("verify", 1)

    def test_idioms_compounds_and_clarifications(self):
        # CX-H3, CL-O16/O23
        h = self.h
        for phrase in ("That's the right one.", "One change: wait.", "Go with the expansion one."):
            with h.fork_run():
                h.put(stage1_advisor.LOG, h.advisor(phrase))
                h.gate(1)
        with h.fork_run():
            h.put(stage1_advisor.LOG, h.advisor("Go with the expansion one."))
            h.put("stage1/stage1_decision.md", "Consider waiting.\nPARAM pick one")
            h.gate(1)
        with h.fork_run():
            h.put(stage1_advisor.LOG, h.advisor("Cap the budget at $2 million.").replace("Numbers: None",
                                                                                         "Numbers: $2 million"))
            h.put("stage1/stage1_decision.md", "Consider waiting. Budget $2 million.\nPARAM budget 2\nPARAM scale million")
            h.gate(1)
        with h.fork_run():
            h.stakeholder(1)
            h.gate(1)
            h.cli("lock", 1, "--by", "stakeholder", "--approval", "Lock this one in.")
            h.cli("verify", 1)
        h.put(stage1_advisor.LOG, "[STAKEHOLDER] My ceiling is 8%.\nFrame A [STAKEHOLDER] Review expansion under 8%."
              "\nRecommend A\n[STAKEHOLDER] Yes, that frame.\n" + summary(scope="None"))
        h.put("stage1/stage1_decision.md", "Review expansion at 8%.\nPARAM limit 8%")
        h.gate(1)

    def test_warning_and_dropped_frame_number(self):
        # CX-T3/T7
        h = self.h
        with h.fork_run():
            h.note.write_text("Use 90% instead of 95%.\nPARAM threshold 90%")
            h.put("stage1/stage1_decision.md", "Consider waiting. Use 90%.")
            h.stakeholder(1)
            h.close(1)
            h.cli("catalog")
            h.stakeholder(2)
            h.put("stage2/stage2_question.md", "Use 90%, not 95%?")
            h.gate(2)
        h.note.write_text("Require 95% in June 2026.")
        first = h.advisor("That one.").replace("A — Consider waiting.", "A — Consider waiting under the 95% rule.")
        h.put(stage1_advisor.LOG, first + "\n[STAKEHOLDER] Drop the percentage requirement.\n" +
              summary("None", "None", "A — Consider waiting."))
        h.close(1)
        h.cli("catalog")
        h.stakeholder(2)
        h.put("stage2/stage2_question.md", "Require 95%?")
        self.assertIn("discarded Stage 1", str(h.gate(2, 1)))


class RecapReview(unittest.TestCase):
    check = StructuredRecap.check

    def test_direct_approvals_and_frame_binding(self):
        for words in ("Yes lock it", "Go ahead and lock it.", "Yes, go ahead and lock it.", "Let's lock it.",
                      "Lock it as is.", "Looks good to me. Lock it.", "Perfect. Lock it.", "Sounds good, lock it.",
                      "That works. Lock it.", "All good, lock it.", "I'm good with this. Lock it.", "Yep, lock it.",
                      "Sure, lock it.", "Correct. Lock it.", "You can lock it.", "The recap is right. Lock it.",
                      "I have no changes. Lock it.", "Yes, that's what I want to lock.", "Approved, proceed.",
                      "Lock it at 8%, no changes.", "Approved at 8%.", "Correct.", "Yes, that's correct.",
                      "Yes, looks good to me.", "Approved as is.", "Approved. Let's proceed.", "Yes please.",
                      "I lock the agreed decision and question."):
            with self.subTest(words=words):
                self.check(summary(), quote=words)
                self.assertTrue(SH.captured_lock(words, words, "1", summary()))
        for words in ("Approved B.", "Agreed on B.", "Lock in B.", "Confirmed B.", "Signed off on B.",
                      "Approved at 9%.", "If anything changes, lock it.", "I need you to approve it."):
            with self.subTest(words=words):
                self.assertFalse(SH.captured_lock(words, words, "1", summary()))
                with self.assertRaises(ValueError):
                    self.check(summary(), quote=words)

    def test_scope_and_ordinary_negation(self):
        for note in ("No action.", "No causal claims", "No exclusions.", "Exclusions: None",
                     "There is no deadline.", "Do this without adding headcount.", "No individual-level targeting"):
            with self.subTest(note=note):
                self.check(summary(scope="None"), "Review expansion at 8%. " + note)
        for note in ("Exclude Canada from the review.", "Canada is excluded from this review.",
                     "Out of scope: Canada.", "Do not include Canada."):
            self.check(summary(), "Review expansion at 8%. " + note)
        self.check(summary(), "Review expansion, excluding Canada, at an 8% limit.")
        self.check(summary(), "Excluding Canada, review expansion at 8%.")
        for item, cap in (("50 accounts", "50%"), ("Tier 2", "2%")):
            block = summary("None", item)
            reply = f"[STAKEHOLDER] Exclude {item}.\n"
            decision = f"Review expansion. Exclude {item}."
            self.assertEqual(self.check(block, decision, reply)[0], set())
            with self.assertRaisesRegex(ValueError, "unconfirmed"):
                self.check(block, decision + f" Use a {cap} cap.", reply)

    def test_record_context(self):
        self.check(summary(), "Should we expand under an 8% limit? Exclude Canada.")
        self.check(summary(frame="Owner-corrected — Review pricing."), "Raise prices by 8%. Exclude Canada.")
        for note in ("Rejected Frame B: Review staffing levels.", "Rejected alternative: review staffing levels.",
                     "Alternative considered: review staffing levels.", "The 9% limit is rejected.",
                     "This replaces the 9% limit.", "9% is excluded.", "Not the 9% limit."):
            with self.subTest(note=note):
                self.check(summary(), DECISION + " " + note)
        facts = "In June 2026 we run 40 stores. Revenue is $40 million. Window 2026-01-01 to 2026-03-31."
        self.check(summary(), DECISION + " " + facts, brief=SOURCE + " " + facts)

    def test_handoff_distinguishes_limits_from_history(self):
        brief = "Review expansion in June 2026. Churn was 12% last year. We have a 9% limit."
        offer = "Frame A [BRIEF] Review expansion.\nRecommend A\n"
        for words in ("Drop the 9% limit.", "Forget the limit.", "Remove the 9% cap.", "We don't need a limit.",
                      "Make it 8%.", "Lower it from 9% to 8%.", "9% is too high. Use 8%."):
            value = "8%" if "8%" in words else "None"
            decision = "Review expansion." if value == "None" else "Review expansion at 8%."
            log = offer + f"[STAKEHOLDER] Churn was 12%. {words}\n" + summary(value, "None")
            with self.subTest(words=words):
                active, trace = stage1_advisor.check(log, brief, decision)
                self.assertEqual(trace - active, {"9.0"})
        log = offer.replace("[BRIEF] Review expansion.", "[PROPOSED from BRIEF] Review expansion in June 2026.")
        active, trace = stage1_advisor.check(log + REPLY + summary(), brief, DECISION)
        self.assertEqual(trace - active, {"9.0"})


class RecapReviewProject(unittest.TestCase):
    setUpClass = classmethod(ConfirmationPairs.setUpClass.__func__)
    project = ConfirmationPairs.project

    def test_missing_recap_and_intervening_changes(self):
        for question in ("Please confirm the new cutoff of 12.", "Actually, use the new cutoff of 12.",
                         "Should we also exclude Mexico?"):
            with self.subTest(question=question):
                root = self.project()
                SH.capture(root, "1", "change", "lead", "2026-11-09T10:57:00-06:00", question.encode())
                SH.capture(root, "1", "agree", "stakeholder", "2026-11-09T10:58:00-06:00", b"Yes")
                SH.lock(root, "1", "answer", "yes", question_capture="ask")
                self.assertEqual(stage_gates.g1(root)["result"], "FAIL")
        root = self.project()
        SH.lock(root, "1", "answer", "yes")
        rec = F.rj(root, SH.record_rel("1"))
        rec["captures"] = [c for c in rec["captures"] if c["id"] != "S1-recap"]
        F.wj(root, SH.record_rel("1"), rec)
        self.assertTrue(any("missing captured advisor recap" in c["detail"] for c in stage_gates.g1(root)["checks"]))

    def test_acknowledgements_and_lock_help(self):
        block = F.ADVISOR_ROUND[F.ADVISOR_ROUND.index("Frame:"):]
        for note in ("That matches.", "Yep", "Looks good to me."):
            root = self.project()
            SH.capture(root, "1", "ack", "stakeholder", "2026-11-09T10:58:00-06:00", note.encode())
            SH.lock(root, "1", "answer", "yes", question_capture="ask")
            SH.capture(root, "1", "thanks", "stakeholder", "2026-11-09T11:03:00-06:00", b"Thanks!")
            self.assertEqual(stage_gates.g1(root)["result"], "PASS")
        for question in ("Ready to lock?", block + "Reply yes to lock, or tell me what to change."):
            root = self.project(question, "Lock it.")
            SH.capture(root, "1", "ack", "lead", "2026-11-09T10:57:00-06:00", b"Got it, preparing the recap.")
            SH.capture(root, "1", "post", "lead", "2026-11-09T10:58:00-06:00", block.encode())
            SH.lock(root, "1", "answer", "Lock it.")
            self.assertEqual(stage_gates.g1(root)["result"], "PASS")

    def test_missing_id(self):
        root = self.project()
        SH.lock(root, "1", "answer", "yes")
        rec = F.rj(root, SH.record_rel("1"))
        del rec["captures"][-1]["id"]
        F.wj(root, SH.record_rel("1"), rec)
        for gate in (stage_gates.g1, stage_gates.g2):
            self.assertTrue(any("captures well-formed" in c["check"] and c["result"] == "FAIL"
                                for c in gate(root)["checks"]))

    def test_implicit_replacement_in_metric(self):
        root = self.project()
        words = "Raise the cutoff to 12."
        block = F.ADVISOR_ROUND[F.ADVISOR_ROUND.index("Frame:"):].replace("10", "12")
        SH.capture(root, "1", "edit", "stakeholder", "2026-11-09T10:57:00-06:00", words.encode())
        SH.capture(root, "1", "post", "lead", "2026-11-09T10:58:00-06:00", block.encode())
        F.wt(root, stage1_advisor.LOG, F.ADVISOR_ROUND.split("Frame:")[0] + "[STAKEHOLDER] " + words + "\n" + block)
        decision = F.rj(root, SH.SUBJECT["1"])
        decision["agreed_question"] = decision["agreed_question"].replace("10", "12")
        F.wj(root, SH.SUBJECT["1"], decision)
        F.render_receipt_views(root, "1")
        SH.lock(root, "1", "answer", "yes")
        self.assertEqual(stage_gates.g1(root)["result"], "PASS")
        framing = F.rj(root, SH.SUBJECT["2"])
        framing.update(metric="Order amount above 10", question_sentence=framing["question_sentence"].replace("10", "12"))
        F.wj(root, SH.SUBJECT["2"], framing)
        checks = stage_gates.g2(root)["checks"]
        for prefix in ("Framing question respects", "Framing threshold traced"):
            self.assertEqual([c["result"] for c in checks if c["check"].startswith(prefix)], ["FAIL"])


class RecapReviewHarness(unittest.TestCase):
    setUp = HarnessRecap.setUp

    def test_history_and_documented_approval(self):
        h = self.h
        first = h.advisor("Use 7%.")
        h.put(stage1_advisor.LOG, first)
        h.put("stage1/stage1_decision.md", "Consider waiting at 7%.\nPARAM cap 7%")
        h.gate(1)
        h.cli("lock", 1, "--by", "stakeholder", "--approval", "Lock it at 7%.")
        h.put("logs/stakeholder/stage1_v2.md", first + "\n[STAKEHOLDER] Make it 8%.\n" +
              summary("8%", "None", "A — Consider waiting.") + "\n[STAKEHOLDER] That matches.")
        h.put("stage1/stage1_decision_v2.md", "Consider waiting at 8%.\nPARAM cap 8%")
        h.gate(1)
        h.cli("lock", 1, "--by", "stakeholder", "--approval", "I lock the agreed decision and question.")
        h.cli("verify", 1)

    def test_conversational_values_and_declarations(self):
        h = self.h
        for words, token in (("I like the other one.", "one"), ("Option one.", "one"),
                             ("Decide this quarter.", "quarter"), ("Start with two stores.", "two"),
                             ("We lost 12 stores last year.", "12"), ("I was thinking 7%, but keep it at 95%.", "7%")):
            for param in ("", "\nPARAM noted " + token):
                with self.subTest(words=words, param=param), h.fork_run():
                    h.put(stage1_advisor.LOG, h.advisor(words))
                    h.put("stage1/stage1_decision.md", "Consider waiting." + param)
                    h.gate(1)
            if token == "one":
                with self.assertRaisesRegex(ValueError, "untraced"):
                    stage1_advisor.check(h.advisor(words).replace("Numbers: None", "Numbers: 1%"), "",
                                         "Consider waiting at 1%.")
        h.put(stage1_advisor.LOG, "Frame A [PROPOSED from SOURCE: policy] Consider waiting at 9%.\n"
              "Recommend A\n[STAKEHOLDER] Let's use 8% instead of 9%.\n" + summary("8%", "None", "A — Consider waiting."))
        h.put("stage1/stage1_decision.md", "Consider waiting at 8%.\nPARAM cap 8%")
        h.gate(1)

    def test_withdrawn_limit_in_stage_two_files(self):
        h = self.h
        h.put(stage1_advisor.LOG, h.advisor("Let's scrap the 95% requirement."))
        h.close(1)
        h.cli("catalog")
        h.stakeholder(2)
        h.put("stage2/stage2_question.md", "Consider waiting?")
        for path in ("stage2_question.md", "threshold.md", "rules.txt"):
            with self.subTest(path=path), h.fork_run():
                h.put("stage2/" + path, "Require 95%?")
                self.assertIn("discarded Stage 1", str(h.gate(2, 1)))
