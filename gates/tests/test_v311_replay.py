"""Replay of Stages 3 to 5: an old five-stage run, runs that stop earlier, and rows that must fail."""
import contextlib
import json
import re
import shutil
import unittest
from pathlib import Path
from unittest.mock import patch

from gates import adversarial, adversarial_oracle, feasibility, fragility, holds, lineage, review_identity
from gates.common import ToolError, sha256_file
from gates.harness import checks, evidence, isolation, replay, tracks
from gates.harness.files import read
from gates.tests import rate_subject
from gates.tests.test_hardened_harness import SyntheticRun
from gates.tests.test_v3_adversarial import generated
from gates.tests.test_v3_fragility import fixture
from gates.tests.test_v3_provenance import requires_sandbox
from gates.version import WORKFLOW_VERSION


def rows(shown):
    """Map (stage, check) to the result and flags of each table row."""
    found = re.findall(r"(?m)^([1-5]) +(\S+(?: \S+)*) {2,}(PASS|REOPEN|FAIL|n/a|not present|not locked) +(.+)$", shown)
    return {(int(stage), check): (result, flags) for stage, check, result, flags in found}


class Partial(SyntheticRun, unittest.TestCase):
    def test_missing_stages_are_not_failures(self):
        self.design()
        shown = rows(self.cli("replay"))
        self.assertEqual({k: v for k, v in shown.items() if k[0] > 2}, {
            (3, "all checks"): ("not locked", "-"), (4, "all checks"): ("not present", "-"),
            (5, "all checks"): ("not present", "-")})
        self.assertEqual({result for (stage, _), (result, _) in shown.items() if stage < 3}, {"PASS"})
        self.gate(3, 1)  # The design has no review yet.
        self.assertEqual(rows(self.cli("replay"))[3, "all checks"], ("not locked", "last gate FAIL"))

    def test_stage_three_alone(self):
        self.review(self.design())
        self.close(3)
        shown = rows(self.cli("replay"))
        self.assertEqual([check for (stage, check), (result, _) in shown.items() if stage == 3 and result == "PASS"], [
            "recorded lock", "technical lock", "gate checks", "design files", "analysis mode", "fragility",
            "sensitivity", "review"])
        self.assertEqual(shown[4, "all checks"], ("not present", "-"))
        lock = self.root / "stage3/lock.json"
        lock.rename(self.home / "lock.json")  # The registry still names it.
        found = rows(self.cli("replay", code=1))
        self.assertEqual((found[3, "recorded lock"][0], found[3, "other checks"][0]), ("FAIL", "FAIL"))


@requires_sandbox
@unittest.skipUnless(shutil.which("Rscript"), "needs Rscript")
class FiveStages(SyntheticRun, unittest.TestCase):
    """One run recorded as v3.0.0 and replayed by the current version."""

    def finish(self):
        self.tracks()
        self.close(4)
        self.cli("fragility")
        self.cli("holds")
        self.put("stage5/stage5_conclusion.md", "Wait.")
        self.put("stage5/stage5_submission.json", {"decision": "wait"})
        self.review(review_identity.subjects(self.root, 5), stage=5)
        self.close(5)

    def later(self, code=0):
        """Replay as the current version, whose runner files differ from those of the run."""
        with patch("gates.provenance.WORKFLOW_VERSION", WORKFLOW_VERSION), \
                patch.object(evidence, "runner_files", side_effect=AssertionError), \
                patch.object(evidence, "save", side_effect=AssertionError), \
                patch.object(holds, "save", side_effect=AssertionError), \
                patch.object(feasibility, "save", side_effect=AssertionError):
            shown = self.cli("replay", code=code)
        return shown, {k: v for k, v in rows(shown).items() if k[0] > 2}

    def test_replay(self):
        self.assertNotEqual(self.fixture_version, WORKFLOW_VERSION)
        self.finish()
        before = {p: (p.stat().st_mode, p.stat().st_mtime_ns, p.is_file() and sha256_file(p)) for p in self.root.rglob("*")}
        shown, found = self.later()
        self.assertEqual({k: v for k, v in found.items() if v[0] != "PASS"}, {
            (5, "disclosures"): ("n/a", "introduced in v3.1.0"), (5, "independent sweeps"): ("n/a", "introduced in v3.1.0")})
        self.assertEqual({stage: [check for n, check in found if n == stage] for stage in (4, 5)}, {
            4: ["recorded lock", "technical lock", "gate checks", "isolated tracks", "analysis mode"],
            5: ["recorded lock", "sign-off lock", "gate checks", "disclosures", "independent sweeps", "holds and limits",
                "analysis mode", "fragility", "holds", "critique", "hold registration"]})
        self.assertEqual(found[4, "isolated tracks"], ("PASS", "rerun"))
        self.assertEqual(found[5, "analysis mode"], ("PASS", "no mode declared"))
        self.assertEqual(before, {p: (p.stat().st_mode, p.stat().st_mtime_ns, p.is_file() and sha256_file(p))
                                  for p in self.root.rglob("*")})
        for check in (self.old_identity, self.recorded_feasibility, self.another_machine, self.no_isolation, self.failures,
                      self.tampering):
            with self.subTest(check.__name__):
                check()

    def old_identity(self):
        """The live checks refuse an old run's runner files and manifests. Replay judges both by the recorded start."""
        aid = read(self.root / "stage4/lock.json")["receipt"]["attempt_id"]
        with patch("gates.provenance.WORKFLOW_VERSION", WORKFLOW_VERSION), \
                self.assertRaisesRegex(ValueError, "invalid execution provenance"):
            tracks.run_tracks(self.root, aid, True)
        with patch.object(evidence, "runner_files", return_value=[]), patch.object(lineage, "enabled", return_value=True), \
                patch.object(lineage, "check_meaning_lock"), self.assertRaisesRegex(ValueError, "runner mismatch"):
            feasibility.validate(self.root, read(self.root / "gates/stage3_gate.json")["gate_started_epoch_ns"])

    def recorded_feasibility(self):
        """A newer checker may list more terms than the saved record, which was exact for its own version."""
        assess = feasibility.assess
        started = read(self.root / "gates/stage3_gate.json")["gate_started_epoch_ns"]
        with patch.object(feasibility, "assess", side_effect=lambda *args, **kwargs: [
                *assess(*args, **kwargs), dict(term="view.id", feasible="yes", failure_type=None)]):
            with self.assertRaisesRegex(ValueError, "invalid feasibility record"):
                feasibility.validate(self.root, started)
            self.assertEqual(self.later()[1][3, "gate checks"], ("PASS", "-"))

    def another_machine(self):
        """A newer interpreter that writes the same outputs passes with a note. Other outputs fail."""
        identity, invoke = tracks.runtime_identity, tracks.invoke

        def upgraded(*args, **kwargs):
            data, env = identity(*args, **kwargs)
            return dict(data, runtime=dict(data["runtime"], version="99")), env

        def altered(*args):
            value, error = invoke(*args)
            args[2]["invocations"][args[3]]["output"]["sha256"] = "0" * 64
            return value, error
        with patch.object(tracks, "runtime_identity", side_effect=upgraded):
            shown, found = self.later()
            self.assertEqual(found[4, "isolated tracks"], ("PASS", "rerun"))
            self.assertIn("PASS stage 4 isolated tracks: The rerun wrote the recorded outputs with another runtime", shown)
            with patch.object(tracks, "invoke", side_effect=altered):
                shown, found = self.later(code=1)
        self.assertEqual(found[4, "isolated tracks"], ("FAIL", "PROV_OUTPUT_MISMATCH"))
        self.assertRegex(shown, "FAIL stage 4 isolated tracks: execution replay mismatch .*track_a ran with another runtime")

    def no_isolation(self):
        """Without a sandbox the recorded outputs are judged, and the row says that nothing was rerun."""
        with patch.object(isolation, "canary", side_effect=ToolError("missing bwrap")), \
                patch.object(tracks, "run_tracks", side_effect=AssertionError):
            shown, found = self.later()
            self.assertEqual(found[4, "isolated tracks"], ("PASS", "recorded evidence only"))
            self.assertIn("PASS stage 4 isolated tracks: Not rerun because of missing bwrap.", shown)
            with patch.object(tracks, "expected", return_value={"edge": {"answer": 2}}):
                found = self.later(code=1)[1]
        self.assertEqual(found[4, "isolated tracks"][0], "FAIL")

    def failures(self):
        """Each failing check marks its own row and leaves the others alone."""
        for key, target in (((5, "holds"), (holds, "check_finish")), ((5, "holds and limits"), (checks, "check_stage5_holds_and_limits")),
                            ((5, "critique"), (checks, "review"))):
            with patch.object(*target, side_effect=ValueError("SAMPLE_CODE detail")):
                shown, found = self.later(code=1)
            failed = {k for k, v in found.items() if v[0] == "FAIL"}
            self.assertEqual(failed, {key, (3, "review")} if key[1] == "critique" else {key})
            self.assertEqual(found[key], ("FAIL", "SAMPLE_CODE"))
            self.assertIn(f"FAIL stage {key[0]} {key[1]}: SAMPLE_CODE detail", shown)

    def tampering(self):
        with self.fork_run():
            (self.root / "gates/holds/registered.json").unlink()
            found = self.later(code=1)[1]
            self.assertEqual({k for k, v in found.items() if v[0] == "FAIL"}, {(5, "hold registration")})
        with self.fork_run():
            self.put("stage5/stage5_conclusion.md", "Expand.")
            found = self.later(code=1)[1]
            self.assertEqual(found[5, "recorded lock"][0], "FAIL")
        # A check that writes to the copy stops the replay.
        with patch.object(replay, "evaluate", side_effect=lambda root: [(root / "note").write_text("x")] and []):
            self.assertIn("a check changed the scratch copy", self.cli("replay", code=2))


@requires_sandbox
class AgreedDefects(SyntheticRun, unittest.TestCase):
    """Both tracks agree on an action that the locked rule forbids and on a wrong count within the declared tolerance.

    The checker of the time judged neither. Replay must, also where it cannot rerun the tracks."""
    LIVE = json.dumps(dict(rate=79, action="expand"))

    def design(self):
        subjects = super().design()
        coverage, cases = generated(47)
        with subjects[0].open("a") as f:
            f.write(" stage4/track_b.py\nTOLERANCE eligible 1 rounding")
        subjects[1].write_text(json.dumps([dict(c, expected=adversarial_oracle.evaluate(c["inputs"])) for c in cases]))
        subjects[-2].write_text(json.dumps(coverage))
        subjects[-1].write_text(json.dumps(fixture()["declaration"]))
        subjects.insert(-1, Path(self.cli("sensitivity").strip()))
        return subjects

    @staticmethod
    def lenient(rule=True, cases=True):
        """Turn off the judgments that the recorded checker lacked."""
        judge, baseline = adversarial.judge, fragility.baseline
        off = contextlib.ExitStack()
        if rule:  # The design's own fixtures were always judged.
            off.enter_context(patch.object(fragility, "baseline", side_effect=lambda rule, data, fixture=False: (
                baseline(rule, data, True) if fixture else ({}, None, None))))
        if cases:
            off.enter_context(patch.object(adversarial, "judge", side_effect=lambda *args: [
                dict(row, verdict="PASS", first_difference=None) for row in judge(*args)]))
        return off

    def test_replay_judges_the_recorded_actions(self):
        self.root = self.home / "rates"
        self.note.write_text("Require 95% in June 2026. Require 80%.")
        self.cli("init", "--brief", self.note, "--db", self.home / "db", "--case-id", "rates")
        self.put("stage1/stage1_decision.md", "Consider waiting. Required field: id")
        script = Path(rate_subject.__file__).read_text().replace('{"answer":1}', self.LIVE)
        script = script.replace("return dict(result, missing", "return dict(result, eligible=len(records) + 1, missing")
        self.tracks(script)
        self.put("stage4/track_b.py", script)
        self.put("stage4/runners.json", {f"track_{k}": dict(cmd=["python3", "stage4/" + p], results="batch.json")
                                         for k, p in (("a", "run_track_a.py"), ("b", "track_b.py"))})
        for t in "ab":
            self.put(f"stage4/track_{t}_result.json", self.LIVE)
        with self.lenient():
            self.close(4)

        def tracks_row(code):
            shown = self.cli("replay", code=code)
            self.assertEqual([k for k, v in rows(shown).items() if v[0] == "FAIL"], [(4, "isolated tracks")] * code)
            return rows(shown)[4, "isolated tracks"], shown
        wrong = "track_a.case_001.eligible mismatch"
        self.assertEqual(tracks_row(1)[0], ("FAIL", "FRAG_ACTION_MISMATCH"))  # The rerun finds both.
        with patch.object(isolation, "canary", side_effect=ToolError("missing bwrap")):
            row, shown = tracks_row(1)
            self.assertEqual(row, ("FAIL", "FRAG_ACTION_MISMATCH"))
            for text in ("Not rerun because of missing bwrap.", wrong, wrong.replace("track_a", "track_b")):
                self.assertIn(text, shown)
            with self.lenient(rule=False):
                row, shown = tracks_row(1)
                self.assertEqual((row, wrong in shown), (("FAIL", "FRAG_ACTION_MISMATCH"), False))
            with self.lenient(cases=False):
                row, shown = tracks_row(1)
                self.assertEqual((row, wrong in shown), (("FAIL", "see below"), True))
            with self.lenient():
                self.assertEqual(tracks_row(0)[0], ("PASS", "recorded evidence only"))
                # A saved source that the reviewed design no longer names is found without a rerun too.
                with patch.object(tracks, "reviewed", return_value=None):
                    self.assertIn("absent from reviewed design", tracks_row(1)[1])


if __name__ == "__main__":
    unittest.main()
