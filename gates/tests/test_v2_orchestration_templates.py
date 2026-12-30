"""Lint: the Parent orchestration review and tool-run templates exist, are linked, and keep the harness contract tokens."""
import os
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DOC = "docs/orchestration_templates.md"

REQUIRED_TOKENS = (
    "VERDICT: PASS",
    "VERDICT: FAIL",
    "gates.harness review",
    "--stage 3",
    "--stage 5",
    "gates.harness tool-run",
    "--name track_b_codex",
    "--tool codex",
    "--model",
    "--effort",
    "--strace",
    "--prompt",
    "claude-opus-5-6",
    "--restricted",
    "--strict-mcp-config",
    "stage3_claude_review",
    "stage5_claude_critique",
    "track_a_result.json",
    "run/logs/stakeholder/",
)


def read(rel):
    with open(os.path.join(REPO, rel), encoding="utf-8") as fh:
        return fh.read()


class OrchestrationTemplatesLint(unittest.TestCase):
    def test_template_doc_exists(self):
        self.assertTrue(os.path.isfile(os.path.join(REPO, DOC)), f"missing {DOC}")

    def test_template_doc_keeps_contract_tokens(self):
        body = read(DOC)
        for token in REQUIRED_TOKENS:
            with self.subTest(token=token):
                self.assertIn(token, body)

    def test_blind_choice_precedes_design_review(self):
        body = read(DOC)
        before, review = body.split('harness review "$run" --stage 3', 1)
        for token in ("docs/mode_selection.md", "LOCKED DECISION", "LOCKED QUESTION",
                      "--name mode_check", "logs/mode_check.stdout", "SEALED MODE CHOICE"):
            self.assertIn(token, before)
        self.assertIn("stage3_design.md", review)

    def test_stakeholder_log_rule_is_stages_1_and_2_only(self):
        body = read(DOC)
        line = next((ln for ln in body.splitlines() if "run/logs/stakeholder/" in ln), "")
        self.assertIn("stage1.md", line)
        self.assertIn("stage2.md", line)
        self.assertIn("only", line)

    def test_linked_from_parent_and_harness_docs(self):
        self.assertIn("orchestration_templates.md", read("docs/roles/parent.md"))
        self.assertIn("orchestration_templates.md", read("docs/hardened_harness.md"))


if __name__ == "__main__":
    unittest.main()
