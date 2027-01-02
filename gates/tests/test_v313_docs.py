"""Hold the procedure docs to what the harness accepts. Each example runs as a bot would type it."""
import contextlib
import io
import json
import re
import shlex
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

from gates import executive_brief, handoff, review_identity, stage1_advisor
from gates.common import Gate, review_cost_checks
from gates.harness.__main__ import parser
from gates.tests import test_fix_v01_item2_handoff as packets
from gates.tests.test_hardened_harness import R, SyntheticRun
from gates.tests.test_v313_reviewer_fallback import Responses

REPO = Path(__file__).resolve().parents[2]
DOCS = sorted([*(REPO / "docs").glob("*.md"), *(REPO / "docs/roles").glob("*.md"), REPO / "README.md", REPO / "gates/README.md"])
VALUES = {"$stage": "1", "N": "1"}


def text(name):
    return (REPO / "docs" / name).read_text()


def commands(body, program):
    """Yield the arguments of each command in code blocks and inline code."""
    blocks = re.findall(r"^```(?:sh|text)?\n(.*?)^```", body, re.M | re.S)
    lines = [line for block in blocks for line in block.replace("\\\n", " ").splitlines()]
    for line in lines + re.findall(r"`([^`\n]+)`", re.sub(r"^```.*?^```", "", body, flags=re.M | re.S)):
        match = re.match(r"(?:PYTHONDONTWRITEBYTECODE=1 )?(?:python3 (?:-B )?-m gates\.)?" + program + r" +([a-z].*)", line.strip())
        if match:
            args = shlex.split(match[1], comments=True)
            yield [VALUES.get(arg, arg) for arg in args[:args.index("--") if "--" in args else None]]


class Commands(unittest.TestCase):
    def test_documented_harness_commands_parse(self):
        found = 0
        for path in DOCS:
            for args in commands(path.read_text(), "harness"):
                if len(args) < 2 or args[0] not in parser()._subparsers._group_actions[0].choices:
                    continue  # A bare command name in prose.
                with self.subTest(doc=path.name, args=args), contextlib.redirect_stderr(io.StringIO()) as error:
                    try:
                        parser().parse_args(args)
                    except SystemExit:
                        self.fail(error.getvalue())
                found += 1
        self.assertGreater(found, 70)

    def test_documented_runner_commands_complete_a_packet(self):
        case = packets.Handoff()
        case.setUp()
        self.addCleanup(case.tearDown)
        root, pid = Path(case.root), packets.PID
        (root / "body").write_text(packets.packet_body(case.root, pid))
        documented = {}
        for args in commands(text("handoff.md").split("## Runner commands")[1].split("##")[0], "handoff"):
            line = " ".join(args).split("[")[0]
            documented[args[0]] = line
        self.assertEqual(list(documented), ["request", "prepare", "send-record", "intake", "close"])
        for name in ("prepare", "send-record", "intake"):
            if name == "intake":
                case.write_output(pid)
                (root / "reply").write_bytes(packets.reply_body(pid))
            now = case.exp()
            filled = documented[name]
            for key, value in {"<root>": case.root, "<id>": pid, "<LINES:SHA256>": f"{now['lines']}:{now['sha256']}",
                               "<delivery acknowledgement>": "delivered", "<provider label>": "provider-a",
                               "<file>": str(root / ("body" if name == "prepare" else "reply"))}.items():
                filled = filled.replace(key, value)
            self.assertNotIn("<", filled)
            with contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(handoff.main(filled.split()), 0, out.getvalue())
        self.assertEqual(case.row()["status"], "answered")

    def test_documented_ledger_line(self):
        section = text("handoff.md").split("## Run ledger lines")[1]
        example = re.search(r"^```json\n(.+)\n```", section, re.M)[1]
        case = packets.Handoff()
        case.setUp()
        self.addCleanup(case.tearDown)
        with open(case.ledger, "a") as ledger:
            ledger.write(example + "\n")
        self.assertEqual(handoff.parent_lines(case.ledger)[-1]["event"], "paused, waiting on Gate Runner")
        with open(case.ledger, "a") as ledger:
            ledger.write("paused, waiting on Gate Runner\n")
        with self.assertRaisesRegex(handoff.Stop, "one JSON object"):
            handoff.parent_lines(case.ledger)
        for role in ("parent", "coordinator"):
            self.assertIn("handoff.md#run-ledger-lines", text(f"roles/{role}.md"))


class ReviewCosts(unittest.TestCase):
    def check(self, rows, stage="2"):
        with tempfile.TemporaryDirectory() as root:
            (Path(root) / "artifacts").mkdir()
            (Path(root) / "artifacts/review_costs.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows))
            gate = Gate("G2", root)
            review_cost_checks(gate, stage)
            return gate.checks[-1]["result"], gate.extra["review_rounds"]

    def test_natural_spellings_count(self):
        example = json.loads(re.search(r'`(\{"stage": "2", "role".*?\})`', text("roles/parent.md"))[1])
        for stage in ("2", 2):
            for roles in (("second_designer", "risk_reviewer"), ("second-designer", "risk-reviewer"), ("Second Designer", "Risk Reviewer")):
                with self.subTest(stage=stage, roles=roles):
                    self.assertEqual(self.check([dict(example, stage=stage, role=role) for role in roles]), ("PASS", 2))
        for change in (dict(stage="3"), dict(round="1"), dict(elapsed_minutes=-1), dict(role="lead_designer")):
            with self.subTest(change=change):
                self.assertEqual(self.check([dict(example, role="second_designer"), dict(example, **change)])[0], "FAIL")


class FallbackRoles(Responses, SyntheticRun, unittest.TestCase):
    fixture_version = None

    def test_role_docs_match_the_reply_check(self):
        for stage, role in review_identity.ROLES.items():
            section = text(f"roles/{role}.md").split("## Fallback review in the slim harness")[1]
            for words in ("VERDICT: PASS", "VERDICT: FAIL", "`CHECKS`", "`END_REVIEW`", "--fallback", "leave out the VERDICT line"):
                self.assertIn(words, section)
            self.assertIn("Write no `PRODUCED FILES:`, `ANSWERED` or `END_REPLY` lines", section)
        self.invoke(3, "Usage limit reached", code=1)
        good = self.packet_reply(3, "VERDICT: PASS\nChecked.")
        # The ending for project packets, which the section above replaces.
        self.invoke(3, good + "\nPRODUCED FILES:\n- none\nANSWERED CASE-3-02\nEND_REPLY CASE-3-02-S1 abc", fallback=True, code=1)
        self.invoke(3, good, fallback=True)

    def test_packet_tells_a_blocked_reviewer_what_to_do(self):
        (self.home / "claude").write_text(f'#!/bin/sh\ncat > "{self.home}/seen"\n')
        self.cli("review", "--stage", 3, "--tool", "claude", "--prompt", self.note, "--model", "independent",
                 "--effort", "high", "--", self.home / "claude", code=1)
        packet = (self.home / "seen").read_text()
        self.assertTrue(packet.startswith(self.note.read_text()))
        self.assertIn("leave out the VERDICT line", packet)
        self.assertEqual(packet.splitlines()[-2:], self.packet_reply(3, "").splitlines()[-2:])


class TrackB(SyntheticRun, unittest.TestCase):
    def test_delivered_script_reads_the_snapshot(self):
        section = text("roles/analyst-r-b.md").split("## Fallback review in the slim harness")[1]
        self.assertIn("PROV_NO_SNAPSHOT_OPEN", section)
        self.assertIn("input/data.sqlite", section)
        read = 'stopifnot(length(readBin("input/data.sqlite", "raw", n=1)) == 1)'
        self.assertIn(read, R)
        self.tracks(r=R.replace(read, ""))
        self.assertIn("PROV_NO_SNAPSHOT_OPEN", str(self.gate(4, 1)["checks"]))

    def test_second_partial_file_preserves_the_first(self):
        name = "stage4/track_b.R"
        self.put(name, "first partial")
        args = ("supersede", "--stage", 4, "--file", "track_b.R", "--reason", "Partial output")
        self.cli(*args)
        partial = self.put(name, "second partial")
        self.assertIn("Already archived", self.cli(*args, code=2))
        self.assertIn("If that name is already archived", text("hardened_harness.md"))
        saved = self.home / "second-partial.R"
        partial.rename(saved)
        self.assertEqual(saved.read_text(), "second partial")
        self.assertEqual((self.root / "stage4/history/track_b.R").read_text(), "first partial")
        self.cli("resume")

    def test_partial_files_from_a_failed_attempt(self):
        """Follow the documented cleanup, then deliver under the names that the reviewed design lists."""
        self.assertIn('harness supersede "$run" --stage 4 --file track_b.R', text("hardened_harness.md"))
        self.review(self.design())
        self.close(3)
        for name, body in (("track_b.R", "cut off"), ("track_b_result.json", '{"answer":')):
            self.put("stage4/" + name, body)
            self.cli("supersede", "--stage", 4, "--file", name, "--reason", "Partial output from a failed capture")
        with patch.object(self, "design", lambda: [self.root / "stage3/stage3_design.md"]), \
                patch.object(self, "review", lambda subjects: None), \
                patch.object(self, "close", lambda stage: None):
            self.tracks()
        self.assertEqual(self.gate(4)["verdict"], "PASS")


class Wording(unittest.TestCase):
    def test_ordinary_sentences_exclude_nothing(self):
        """Stage 1 must say what happens when the evidence cannot be worked out."""
        for words in ("Keep the current schedule when the share cannot be worked out.", "Wait until the survey is carried out.",
                      "Hold until we find out.", "Act once the crews are sent out."):
            with self.subTest(words=words):
                self.assertEqual(stage1_advisor.record_scopes(words, {"canada"})[0], set())
        for words in ("Leave Canada out.", "Canada out.", "Canada is out.", "Canada is out of scope.", "Canada is excluded."):
            with self.subTest(words=words):
                self.assertEqual(stage1_advisor.record_scopes(words, {"canada"})[0], {"canada"})

    def test_explicit_exclusions_ending_in_a_verb(self):
        for words, item in (("Leave contract work out.", "contract work"),
                            ("The training set is out.", "training set")):
            with self.subTest(words=words):
                self.assertEqual(stage1_advisor.record_scopes(words, set())[0], {item})

    def test_documented_headline_figures(self):
        example = json.loads("{" + re.search(r'`("key_numbers": .*?)`', text("stages.md"))[1] + "}")
        self.assertEqual(executive_brief.key_numbers(dict(example, decision_action="act")), example["key_numbers"])

    def test_owner_is_not_asked_before_the_sign_off(self):
        explorer = text("roles/explorer.md")
        self.assertIn("ask the owner for nothing before the final Stage 5 sign-off", explorer)
        self.assertNotIn("for owner adoption before Stage 1", explorer)
        for name in ("stages.md", "handoff.md", "reentry.md", "hardened_harness.md"):
            self.assertRegex(text(name), r"(?i)contact(?:ing)? the owner|owner request")

    def test_technical_lock_uses_only_existing_owner_records(self):
        for name in ("stages.md", "roles/parent.md"):
            with self.subTest(name=name):
                self.assertIn("Do not request Stage 3 approval", text(name))

    def test_second_mode_check_needs_a_mode(self):
        self.assertIn("An ordinary run has no mode file, so skip that second check.", text("stages.md"))

    def test_only_the_parent_locks(self):
        self.assertIn("every harness command except `lock` and `signoff`, which the Parent runs", text("orchestration_templates.md"))


if __name__ == "__main__":
    unittest.main()
