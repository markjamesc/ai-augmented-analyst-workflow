"""L144 reply handling and combined workflow startup checks."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from gates import derivability as gd, feasibility, packet, provenance, review_identity, version_check
from gates.common import sha256_file


class MissingLines(unittest.TestCase):
    def test_explicit_absence(self):
        for item in (
            "none", "nothing", "n/a", "not applicable", "Nothing!", "N/A.",
            "none needed for the verdict.", "none required for Stage 4", "none found at this review",
            "none remaining.", "none identified for stage 2F", "none at this stage", "none for this case",
            "nothing missing.", "Nothing   needed.", "nothing required for the packet",
            "no missing input", "no missing inputs.", "no missing inputs for this stage",
            "no inputs missing!", "no inputs are missing at this check",
        ):
            with self.subTest(item=item):
                self.assertRegex(item, gd.NONE_ITEM_RE)
                self.assertEqual(gd.missing_lines(f"- MISSING INPUT: {item}"), [])

    def test_real_items(self):
        items = ["none of the public files define region_id", "no mapping for status code 7",
                 "nothing in the schema explains discount_flag", "missing customer_tier definition",
                 "none needed_by_id", "no missing input_code definition",
                 "none (but region_id mapping is missing)",
                 "nothing missing except the region_id code list",
                 "no missing inputs other than the status code 7 mapping",
                 "none found for the region_id definition",
                 "none identified for status code 7",
                 "none required for Stage 4; region_id definition missing",
                 "none for this field: discount_flag meaning",
                 "not applicable?", "none (all provided).", "none at this stage of review"]
        for item in items:
            self.assertNotRegex(item, gd.NONE_ITEM_RE)
        body = "MISSING INPUT: none\n" + "\n".join(f"• missing input: {item}" for item in items)
        self.assertEqual(gd.missing_lines(body), items)


class RepositoryTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=version_check.ROOT)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def write(self, path, body):
        dest = self.root / path
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(body, encoding="utf-8")
        return {"path": path, "sha256": sha256_file(dest)}


class Replies(RepositoryTest):
    def setUp(self):
        super().setUp()
        self.old = {"id": "old", "status": "answered",
                    "reply": self.write("old.txt", "MISSING INPUT: old field")}
        self.active = {"id": "new", "status": "answered",
                       "reply": self.write("new.txt", "MISSING INPUT: new field")}

    def test_each_nonempty_supersession_key(self):
        for key in ("superseded_by", "superseded_at", "superseded_reason"):
            for status in ("answered", "captured"):
                with self.subTest(key=key, status=status):
                    packets = [dict(self.old, status=status, **{key: "value"}),
                               dict(self.active, status=status)]
                    self.assertEqual(gd.raised_in_replies(self.root, packets), [("new", "new field")])

    def test_empty_supersession_fields_keep_reply(self):
        for value in (None, "", "   ", 42):
            with self.subTest(value=value):
                packet_with_empty_field = dict(self.old, superseded_at=value)
                self.assertEqual(gd.raised_in_replies(self.root, [packet_with_empty_field]),
                                 [("old", "old field")])

    def test_gates_only_require_active_item(self):
        self.old.update(superseded_by="new", superseded_reason="Corrected the question",
                        superseded_at="2026-12-01T12:00:00Z")
        for status in ("answered", "captured"):
            self.active["status"] = status
            for item in ("new field", "none needed for the verdict."):
                self.active["reply"] = self.write("new.txt", "MISSING INPUT: " + item)
                self.write(packet.INDEX, json.dumps({"packets": [self.old, self.active]}))
                for gate in (gd.gd, packet.g0):
                    with self.subTest(gate=gate.__name__, status=status, item=item):
                        # Isolate derivability from G0's unrelated packet format checks.
                        result = gate(str(self.root))
                        checks = [c for c in result["checks"] if "Every MISSING INPUT" in c["check"]]
                        if item == "new field":
                            self.assertEqual(len(checks), 1)
                            self.assertEqual(checks[0]["result"], "FAIL")
                            self.assertIn("new: new field", checks[0]["detail"])
                            self.assertNotIn("old field", checks[0]["detail"])
                        else:
                            self.assertEqual(checks, [])
                            if gate == gd.gd:
                                self.assertEqual(result["result"], "PASS")


SLIM = """## Slimmed workflow
Stakeholder locks Stages 1, 2, and 5. Parent locks Stages 3 and 4 once their checks pass.
One Stakeholder confirm-or-correct round before Stage 1 and Stage 2 locks.
One independent review per stage (Stage 3, Stage 4, Stage 5).
Grounding check run once at the end of each stage.
Dropped:
- Per-message hash/byte/ack bookkeeping
- Coordinator sign-off and separate Gate Runner step for each small step
- Rerunning the full check after every send
- Extra rounds for wording-only fixes
- Second Stage 1 reviewer
- Stopping the run for mid-run tool bugs (fix, disclose, continue)
"""
GROUNDED = """applies_when causal_design term_checks meaning_holds
decision-bearing typed ground decisive condition"""
PROFILE = "Slimmed workflow profile. Run python3 -m gates.version_check at startup."


class VersionCheck(RepositoryTest):
    def setUp(self):
        super().setUp()
        self.write("docs/stages.md", SLIM + GROUNDED)
        self.write("docs/rules.md", PROFILE + "\napplies_when causal_design")
        self.write("docs/roles/parent.md", PROFILE)
        self.write("docs/judgment_checks.md", GROUNDED.replace("decisive condition", "first-patch"))
        for path in ("docs/stage1_advisor.md", "gates/stage1_advisor.py", "gates/harness/checks.py",
                     "gates/harness/__main__.py", "gates/lock_mode.py", "gates/harness/evidence.py",
                     "gates/version.py", "gates/provenance.py", "gates/review_identity.py",
                     "gates/adversarial.py", "gates/adversarial_oracle.py", "gates/sensitivity.py", "gates/published_output.py", "gates/monitor.py", "gates/monitor_watchdog.py",
                     "gates/feasibility.py", "gates/fragility.py", "gates/holds.py", "gates/legacy_holds.py", "gates/commitments.py", "gates/project_provenance.py", "gates/experiment.py", "gates/root_cause.py", "gates/tradeoffs.py", "gates/ml_branch.py", "gates/r/ml_usage_log.R",
                     "gates/harness/isolation.py", "gates/harness/execution.py", "gates/harness/files.py",
                     "docs/reentry.md", "requests/legacy_holds.json", "requests/index.md"):
            self.write(path, (version_check.ROOT / path).read_text())
        self.write("gates/design_inputs.py", "def stage4_checks(g, d, o): pass")
        self.write("gates/stage_gates.py", "from gates import design_inputs as DI\n"
                   "stage1_advisor.project_check(g)\nicf_ok = icf != action or (fallback_taken and names_other_branch)")
        self.write("gates/package.py", 'def declared_forward(root): return ["FORWARD file"]')

    def assert_failure(self, pillar):
        report = version_check.check_repo(self.root)
        self.assertEqual(report["result"], "FAIL", report)
        self.assertEqual([p for p, errors in report["failures"].items() if errors], [pillar], report)

    def test_complete(self):
        report = version_check.check_repo(self.root)
        self.assertEqual(report["result"], "PASS", report)

    def test_v3_identity(self):
        path = "gates/version.py"
        original = (self.root / path).read_text()
        for marker in ("v3.0.0-dev", "stage_gate", "execution_provenance"):
            with self.subTest(marker=marker):
                self.write(path, original.replace(marker, "wrong"))
                self.assert_failure("V3")

    def test_missing_v3_module(self):
        (self.root / "gates/harness/isolation.py").unlink()
        self.assert_failure("V3")

    def test_v3_runner_inventory(self):
        path = self.root / "gates/harness/files.py"
        path.write_text(path.read_text().replace('"project_provenance.py",', ''))
        self.assert_failure("V3")

    def test_skip_data_reintroduced(self):
        path = self.root / "gates/harness/checks.py"
        path.write_text(path.read_text() + "\ndef _check_skip_data(): pass\n")
        self.assert_failure("V3")

    def test_invalid_legacy_holds(self):
        self.write("requests/legacy_holds.json", "[]")
        self.assert_failure("V3")

    def test_finish_probes(self):
        with patch("gates.fragility.calculate", return_value={}):
            self.assert_failure("V3")
        with patch("gates.holds.coverage", return_value=None):
            self.assert_failure("V3")

    def test_provenance_mutations(self):
        for signals in ([], [{"code": "PROV_SNAPSHOT_MISMATCH"}]):
            with self.subTest(signals=signals), patch.object(provenance, "evaluate", return_value=signals):
                self.assert_failure("V3")

    def test_trace_always_complete(self):
        with patch.object(provenance, "parse_traces", return_value={"complete": True}):
            self.assert_failure("V3")

    def test_review_always_accepted(self):
        with patch.object(review_identity, "validate", return_value=None):
            self.assert_failure("V3")

    def test_feasibility_leak(self):
        compute = feasibility.compute

        def leak(*args):
            record, reopen = compute(*args)
            return record, [dict(row, count=1) for row in reopen]

        with patch.object(feasibility, "compute", side_effect=leak):
            self.assert_failure("V3")

    def test_no_sandbox_tools(self):
        with patch.dict(os.environ, PATH=""), patch("shutil.which", return_value=None):
            report = version_check.check_repo(self.root)
            self.assertEqual(report["result"], "PASS", report)

    def test_simulation_must_default_off(self):
        path = self.root / "gates/lock_mode.py"
        path.write_text(path.read_text().replace('"simulation_mode", False', '"simulation_mode", True'))
        self.assert_failure("V2")

    def test_each_slim_rule(self):
        for line in SLIM.splitlines():
            with self.subTest(line=line):
                self.write("docs/stages.md", SLIM.replace(line, "") + GROUNDED)
                self.assert_failure("A")

    def test_startup_command(self):
        self.write("docs/roles/parent.md", "Slimmed workflow")
        self.assert_failure("A")

    def test_grounded(self):
        for marker in GROUNDED.split():
            with self.subTest(marker=marker):
                self.write("docs/stages.md", SLIM + GROUNDED.replace(marker, ""))
                self.assert_failure("B")

    def test_contradiction(self):
        self.write("docs/judgment_checks.md", GROUNDED +
                   '\nDo not write "MISSING INPUT: none." unless your packet says the gate accepts it.')
        self.assert_failure("C")

    def test_missing_code(self):
        for path, content, pillar in [
            ("design_inputs", "", "B"), ("stage_gates", "fallback_taken and names_other_branch", "B"),
            ("stage_gates", "from gates import design_inputs", "C"), ("package", "", "C"),
        ]:
            with self.subTest(path=path, pillar=pillar):
                dest = self.root / "gates" / (path + ".py")
                original = dest.read_bytes()
                dest.write_text(content + "\nstage1_advisor.project_check(g)", encoding="utf-8")
                self.assert_failure(pillar)
                dest.write_bytes(original)

    def test_live_regressions(self):
        for func in ("missing_lines", "raised_in_replies"):
            with self.subTest(func=func), patch.object(gd, func, return_value=[]):
                self.assert_failure("C")

    def test_cli(self):
        for code in (0, 1):
            if code:
                self.write("docs/stages.md", GROUNDED)
            run = subprocess.run([sys.executable, "-B", "-m", "gates.version_check", str(self.root), "--json"],
                                 cwd=version_check.ROOT, capture_output=True, text=True)
            self.assertEqual(run.returncode, code, run.stdout + run.stderr)
            if not code:
                self.assertEqual(run.stdout.splitlines()[0], "Combined workflow PASS")
            self.assertEqual(json.loads(run.stdout.splitlines()[-1]), version_check.check_repo(self.root))


class Manifest(unittest.TestCase):
    def test_tracked_files_and_digests(self):
        root = version_check.ROOT
        tracked = subprocess.check_output(["git", "ls-files", "-z"], cwd=root, text=True).split("\0")
        expected = sorted(path for path in tracked if path and path != "MANIFEST.sha256")
        lines = (root / "MANIFEST.sha256").read_text().splitlines()
        entries = [line.split("  ", 1) for line in lines]
        self.assertEqual([path for digest, path in entries], expected)
        for digest, path in entries:
            with self.subTest(path=path):
                self.assertEqual(sha256_file(root / path), digest)
