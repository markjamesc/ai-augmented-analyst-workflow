"""Stage 2 skip decisions, including read-only replay of optional case evidence."""
import sqlite3
import tempfile
import os
import unittest
from contextlib import closing
from pathlib import Path

from gates.harness import checks
from gates.tests import test_hardened_harness as harness


ROUND = "no_surprise_skip is not allowed"
REQUIRED = "a brief Stage 2 surprise round with the Stakeholder is required"


class SkipTests(unittest.TestCase):
    def prepare(self, values=(), field="secret", question="Consider waiting?"):
        h = harness.Harness()
        self.addCleanup(h.doCleanups)
        h.setUp()
        if values:
            # Populate the source before freezing a fresh run with matching hashes.
            db = h.home / "db"
            with closing(sqlite3.connect(db)) as conn:
                conn.executemany("""INSERT INTO "a'b"(secret) VALUES (?)""", [(v,) for v in values])
                conn.commit()
            h.root = h.home / "populated"
            h.cli("init", "--brief", h.note, "--db", db, "--case-id", "c02")
        h.stakeholder(1)
        h.put("stage1/stage1_decision.md", f"Consider waiting. Required field: {field}")
        h.close(1)
        h.cli("catalog")
        h.put("stage2/stage2_question.md", question)
        return h

    def test_clean_skip(self):
        h = self.prepare()
        checks.record_stage2_no_surprise_skip(h.root, "Matches")
        h.gate(2)

    def test_sentinel_at_threshold_blocks_record_and_gate(self):
        h = self.prepare([" nA\t", *map(str, range(8))])
        with self.assertRaises(ValueError) as error:
            checks.record_stage2_no_surprise_skip(h.root, "Matches")
        message = str(error.exception)
        for part in (ROUND, REQUIRED, "high missingness", "secret"):
            self.assertIn(part, message)
        self.assertNotRegex(message.replace("Stage 2", ""), r"\d|nA|HIDDEN")
        self.assertFalse((h.root / "logs/stakeholder/stage2.md").exists())
        h.put("logs/stakeholder/stage2.md", checks.SKIP + "\nSchema confirmed: Matches")
        self.assertIn(message, str(h.gate(2, 1)))

    def test_question_only_combined_null_and_blank(self):
        h = self.prepare([None, " \t\n", *map(str, range(17))], "id", "Consider `SECRET`?")
        self.assertIn("high missingness", h.cli("stage2-skip", "--reason", "Matches", code=2))

    def test_below_threshold(self):
        h = self.prepare(["NA", *map(str, range(9))])
        checks.record_stage2_no_surprise_skip(h.root, "Matches")

    def test_unreferenced_column(self):
        h = self.prepare([None], "id")
        checks.record_stage2_no_surprise_skip(h.root, "Matches")

    def test_conditional_field_is_not_scored_over_all_rows(self):
        question = "Across all rows: `id`.\nAcross eligible rows: `secret`."
        h = self.prepare(["N/A"], question=question)
        checks.record_stage2_no_surprise_skip(h.root, "Matches")
        h.gate(2)

    def audit_snapshot(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        (root / "input").mkdir()
        names = ("id", "type", "on_scene_time_gmt", "search_basis", "contraband_found")
        with closing(sqlite3.connect(root / "input/data.sqlite")) as db:
            db.execute(f"CREATE TABLE records ({', '.join(names)})")
            db.execute("INSERT INTO records VALUES (1, 'NA', NULL, 'N/A', '')")
            db.commit()
        table = {"name": "records", "columns": [{"name": n} for n in names]}
        return root, {"objects": [table]}

    def test_nested_and_wrapped_audits(self):
        root, schema = self.audit_snapshot()
        for question in (
            "Across all rows:\n  - `type`\nAcross eligible rows:\n  - `search_basis`",
            "- Across all rows: `id`,\n  `type`\n- Across eligible rows: `id`,\n  `search_basis`",
        ):
            with self.subTest(question=question):
                with self.assertRaisesRegex(ValueError, r"high missingness.*\(type\)") as error:
                    checks._check_skip_data(root, schema, "search_basis", question)
                self.assertNotIn("search_basis", str(error.exception))
                checks._check_skip_data(root, schema, "search_basis", question.replace("`type`", "`id`"))

    def test_question_reference_outside_paired_audit(self):
        root, schema = self.audit_snapshot()
        question = "Check `type`.\nAcross all rows: `id`\nAcross eligible rows: `search_basis`"
        with self.assertRaisesRegex(ValueError, r"high missingness.*\(type\)"):
            checks._check_skip_data(root, schema, "id", question)

    def test_same_indent_prose_ends_conditional_audit(self):
        root, schema = self.audit_snapshot()
        question = "Across all rows: `id`\nAcross eligible rows: `search_basis`\nCheck `type`."
        with self.assertRaisesRegex(ValueError, r"high missingness.*\(type\)"):
            checks._check_skip_data(root, schema, "type", question)

    def test_incomplete_audit_falls_back_to_question(self):
        root, schema = self.audit_snapshot()
        for whole, subset in (("", "`id`"), ("`id`", "TBD"), ("", "")):
            with self.subTest(whole=whole, subset=subset):
                question = f"Check `type`.\nAcross all rows: {whole}\nAcross eligible rows: {subset}"
                with self.assertRaisesRegex(ValueError, "high missingness.*type"):
                    checks._check_skip_data(root, schema, "id", question)

    def test_unknown_and_population_denominators_do_not_exempt(self):
        root, schema = self.audit_snapshot()
        for header in ("Across deduplicated rows", "Across total rows", "Across all rows",
                       "Across unspecified rows", "Stop-level missingness rates (denominator: row_count)",
                       "Stop-level missingness rates (denominator: opaque_metric)"):
            with self.subTest(header=header):
                question = f"Across all rows: id\n{header}: `type`\nAcross eligible rows: search_basis"
                with self.assertRaisesRegex(ValueError, "high missingness.*type"):
                    checks._check_skip_data(root, schema, "type", question)

    def test_lafd_single_line_audit(self):
        root, schema = self.audit_snapshot()
        question = ("  - Across all deduplicated rows: blank `id`.\n"
                    "  - Across non-cancelled emergency rows: blank/unparseable `on_scene_time_gmt`.")
        checks._check_skip_data(root, schema, "on_scene_time_gmt", question)

    def test_austin_single_line_audit(self):
        root, schema = self.audit_snapshot()
        for denominator in ("conducted searches `search_conducted = 1`", "all conducted searches"):
            with self.subTest(denominator=denominator):
                question = ("- **Stop-level missingness rates (denominator: `deduplicated_row_count`):** `type`.\n"
                            f"- **Search-level missingness rates (denominator: {denominator}):** "
                            "Class D undocumented `search_basis` and blank/invalid `contraband_found`.\n"
                            "- **Other rate:** `on_scene_time_gmt`.")
                with self.assertRaisesRegex(ValueError, r"high missingness.*\(on_scene_time_gmt, type\)"):
                    checks._check_skip_data(root, schema, "search_basis contraband_found", question)

    def test_partial_statistics_still_scan_for_sentinels(self):
        root, schema = self.audit_snapshot()
        table = schema["objects"][0]
        table["row_count"] = 1
        column = table["columns"][1]
        column["null_count"] = 0
        for stats in ({}, {"blank_count": 0}):
            with self.subTest(stats=stats):
                column.update(stats)
                with self.assertRaisesRegex(ValueError, "high missingness.*type"):
                    checks._check_skip_data(root, schema, "type", "")

    def test_recorded_flags(self):
        # The protected schema validator independently rejects enriched catalogs.
        h = self.prepare()
        path = h.root / "stage2/stage2_catalog.json"
        for key, level in (("surprises", 0), ("conflicts", 1), ("ambiguities", 2), ("data_quality_flags", 2)):
            with self.subTest(key=key):
                schema = checks.read(path)
                table = next(o for o in schema["objects"] if o["type"] == "table")
                (schema, table, table["columns"][1])[level][key] = ["private detail"]
                with self.assertRaises(ValueError) as error:
                    checks._check_skip_data(h.root, schema, "secret", "")
                message = str(error.exception)
                self.assertIn(key, message)
                self.assertIn(REQUIRED, message)
                self.assertNotIn("private detail", message)
                if level == 2:
                    self.assertIn("secret", message)

    def test_recorded_rates(self):
        for stats in ({"missing_pct": 10}, {"null_rate": 0.1},
                      {"null_rate": 0.09, "blank_rate": 0.01},
                      {"row_count": 100, "null_count": 9, "blank_count": 1},
                      {"row_count": 20, "null_count": 1, "blank_count": 1}):
            with self.subTest(stats=stats):
                column = dict(stats, name="secret")
                schema = {"objects": [{"name": "records", "columns": [column]}]}
                with self.assertRaisesRegex(ValueError, "high missingness.*secret"):
                    checks._check_skip_data(Path(self.id()), schema, "secret", "")

    def test_unreadable_snapshot(self):
        schema = {"objects": [{"name": "records", "columns": [{"name": "secret"}]}]}
        with self.assertRaisesRegex(ValueError, "Cannot.*snapshot"):
            checks._check_skip_data(Path(self.id()), schema, "secret", "")

    def test_real_skips_read_only(self):
        lafd = Path(os.environ["V2_RC2_LAFD_RUN_DIR"]) if os.environ.get("V2_RC2_LAFD_RUN_DIR") else Path("__unavailable__")
        austin = Path(os.environ["V2_RC2_AUSTIN_RUN_DIR"]) if os.environ.get("V2_RC2_AUSTIN_RUN_DIR") else Path("__unavailable__")
        if not (lafd.is_dir() and austin.is_dir()):
            self.skipTest("RC2 case evidence unavailable")
        for root in (lafd, austin):
            schema = checks.read(root / "stage2/stage2_catalog.json")
            self.assertEqual(set(schema), {"db_sha256_before", "db_sha256_after", "objects"})
            for obj in schema["objects"]:
                for col in obj.get("columns", []):
                    self.assertEqual(set(col), {"cid", "name", "type", "notnull", "dflt_value", "pk", "hidden"})
            record = (root / "logs/stakeholder/stage2.md").read_text()
            self.assertTrue(checks.stage2_skip(record))
            if root == lafd:
                checks.check_schema_confirmation(root, record)
            else:
                with self.assertRaisesRegex(ValueError, "high missingness.*\\btype\\b") as error:
                    checks.check_schema_confirmation(root, record)
                message = str(error.exception)
                self.assertIn("contraband_drugs", message)
                self.assertIn("contraband_weapons", message)
                self.assertNotRegex(message, r"\b(?:contraband_found|search_basis)\b")
