"""Adversarial review binding tests. Never refresh evidence under test."""
import time
import unittest

from gates import review_identity
from gates.harness.files import read, ref
from gates.tests.test_hardened_harness import SyntheticRun


class Identity(SyntheticRun, unittest.TestCase):
    def emit(self, stage=3, model="builder-model", tool="builder", code=0):
        self.cli("identity", "--stage", stage, "--builder-tool", tool, "--builder-model", model, code=code)
        return self.root / f"gates/reviews/stage{stage}.json"

    def reject(self, path, **changes):
        with self.fork_run():
            local = self.root / path.relative_to(path.parents[2])
            local.chmod(0o644)
            self.put(local, dict(read(local), **changes)).chmod(0o444)
            with self.assertRaises(ValueError):
                review_identity.validate(self.root, read(local)["stage"], time.time_ns())

    def test_builder_only(self):
        for n in (1, 2):
            path = self.emit(n)
            review_identity.validate(self.root, n, time.time_ns())
            self.reject(path, reviewer_tool={"tool": "claude"})

    def test_models_and_commands(self):
        self.review(self.design())
        for model in ("fake", " FAKE ", "", " ", "unknown", "default"):
            self.emit(model=model, code=2)
        self.emit(model="fake", tool="claude", code=2)
        path = self.emit()
        for value in ("other", "none", "", " ", "unknown", "default"):
            self.reject(path, reviewer_model=value)
        for model in ("", " ", "unknown", "default", "fake"):
            with self.fork_run():
                meta = self.root / "logs/reviews/stage3_claude.json"
                data = read(meta)
                data["model"] = model
                if model == "fake":
                    data["cmd"].extend(["--model", "other"])
                meta.chmod(0o644)
                self.put(meta, data).chmod(0o444)
                self.emit(code=2)

    def test_first_failure_and_subjects(self):
        subjects = self.design()
        self.review(subjects, verdict="FAIL")
        self.review(subjects, 2)
        path = self.emit()
        item = read(path)
        self.assertTrue(item["resolved_findings"])
        for value in (None, "0"*64, item["review_capture_ref"]["sha256"],
                      read(self.root / item["review_capture_ref"]["path"])["stdout_sha256"]):
            self.reject(path, first_response_sha256=value)
        for refs in ([], item["subject_refs"] + [item["subject_refs"][0]]):
            self.reject(path, subject_refs=refs)
        self.reject(path, reviewed_at=1)
        self.reject(path, reviewed_at=time.time_ns() + 10**12)
        self.reject(path, reviewer_tool="none")
        with self.fork_run():
            local = self.root / "gates/reviews/stage3.json"
            data = read(local)
            del data["first_response_sha256"]
            local.chmod(0o644)
            self.put(local, data).chmod(0o444)
            self.cli("gate", 3, code=1)
        subjects[0].write_text("changed")
        self.cli("gate", 3, code=1)

    def test_overwrite_after_pass(self):
        self.review(self.design())
        path = self.emit()
        self.cli("gate", 3)
        path.chmod(0o644)
        self.put(path, dict(read(path), builder_model="different")).chmod(0o444)
        self.assertIn("in-place overwrite", self.cli("lock", 3, "--by", "parent", code=2))

    def test_stage_four_requires_rebuild(self):
        self.tracks()
        path = self.emit(4)
        self.reject(path, review_capture_ref=read(self.root / "gates/reviews/stage3.json")["review_capture_ref"])
        self.reject(path, reviewer_session="none")

    def test_recover_incomplete_review(self):
        subjects = self.design()
        for problem in ("crash", "missing model", "malformed verdict"):
            with self.subTest(problem=problem), self.fork_run():
                tool = self.home / "claude"
                original = tool.read_bytes()
                if problem == "crash":
                    tool.write_text("#!/bin/sh\nexit 7\n")
                model = [] if problem == "missing model" else ["--model", "fake"]
                body = "**VERDICT: PASS**" if problem == "malformed verdict" else "VERDICT: PASS"
                try:
                    self.cli("review", "--stage", 3, "--tool", "claude", "--prompt", self.note,
                             "--effort", "high", *model, "--", tool, body, code=7 if problem == "crash" else 0)
                finally:
                    tool.write_bytes(original)
                self.emit(code=2)
                self.review(subjects, 2)
                item = read(self.emit())
                first = self.root / "logs/reviews/stage3_claude.stdout"
                self.assertEqual(item["first_response_sha256"], ref(self.root, first)["sha256"])
                self.assertEqual(item["findings"], [ref(self.root, first)])
                self.assertEqual(item["resolved_findings"], item["findings"])
                self.assertEqual(item["verdict"], "PASS")
                self.cli("gate", 3)

    def test_latest_failure_overrides_pass(self):
        subjects = self.design()
        self.review(subjects)
        self.review(subjects, 2, "FAIL")
        item = read(self.emit())
        self.assertEqual(item["verdict"], "FAIL")
        self.assertEqual(item["resolved_findings"], [])
        with self.assertRaises(ValueError):
            review_identity.validate(self.root, 3, time.time_ns())

    def test_earlier_builder_model_rejected_across_tools(self):
        subjects = self.design()
        self.cli("review", "--stage", 3, "--tool", "claude", "--prompt", self.note,
                 "--model", " BUILDER-MODEL ", "--effort", "high", "--", self.home / "claude", "aborted")
        self.review(subjects, 2)
        self.emit(tool="codex", code=2)

    def test_missing_model(self):
        self.design()
        self.cli("review", "--stage", 3, "--tool", "claude", "--prompt", self.note, "--effort", "high",
                 "--", self.home / "claude", "VERDICT: PASS")
        self.emit(code=2)
        self.cli("gate", 3, code=1)
