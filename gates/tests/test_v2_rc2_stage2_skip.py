"""Stage 2 skip decisions, including read-only replay of optional case evidence."""
import sqlite3
import tempfile
import os
import unittest
from contextlib import closing
from pathlib import Path

from gates.harness import checks
from gates import feasibility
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

    def post_lock(self, h, reopen=False):
        h.cli("stage2-skip", "--reason", "Matches")
        h.gate(2)
        h.cli("lock", 2, "--by", "parent")
        expected = '[{"term":"secret","failure_type":"field_incomplete"}]' if reopen else '[]'
        self.assertEqual(h.cli("feasibility", code=int(reopen)).strip(), expected)

    def test_sentinel_at_threshold_after_lock(self):
        self.post_lock(self.prepare([" nA\t", *map(str, range(8))]), True)

    def test_question_only_combined_null_and_blank(self):
        self.post_lock(self.prepare([None, " \t\n", *map(str, range(17))], "id", "Consider `SECRET`?"), True)

    def test_below_threshold(self):
        h = self.prepare(["NA", *map(str, range(9))])
        self.post_lock(h)

    def test_unreferenced_column(self):
        h = self.prepare([None], "id")
        self.post_lock(h)

    def test_conditional_field_is_not_scored_over_all_rows(self):
        question = "Across all rows: `id`.\nAcross eligible rows: `secret`."
        h = self.prepare(["N/A"], question=question)
        self.post_lock(h)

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

    def failures(self, root, schema, decision, question):
        with closing(sqlite3.connect(root / "input/data.sqlite")) as db:
            rows = feasibility.assess(db, schema, "Required fields: " + decision.replace(" ", ","), question)
        return [r["term"] for r in rows if r["failure_type"]]

    def test_nested_and_wrapped_audits(self):
        root, schema = self.audit_snapshot()
        for question in (
            "Across all rows:\n  - `type`\nAcross eligible rows:\n  - `search_basis`",
            "- Across all rows: `id`,\n  `type`\n- Across eligible rows: `id`,\n  `search_basis`",
        ):
            with self.subTest(question=question):
                self.assertEqual(self.failures(root, schema, "search_basis", question), ["type"])
                self.assertEqual(self.failures(root, schema, "search_basis", question.replace("`type`", "`id`")), [])

    def test_question_reference_outside_paired_audit(self):
        root, schema = self.audit_snapshot()
        question = "Check `type`.\nAcross all rows: `id`\nAcross eligible rows: `search_basis`"
        self.assertEqual(self.failures(root, schema, "id", question), ["type"])

    def test_same_indent_prose_ends_conditional_audit(self):
        root, schema = self.audit_snapshot()
        question = "Across all rows: `id`\nAcross eligible rows: `search_basis`\nCheck `type`."
        self.assertEqual(self.failures(root, schema, "type", question), ["type"])

    def test_incomplete_audit_falls_back_to_question(self):
        root, schema = self.audit_snapshot()
        for whole, subset in (("", "`id`"), ("`id`", "TBD"), ("", "")):
            with self.subTest(whole=whole, subset=subset):
                question = f"Check `type`.\nAcross all rows: {whole}\nAcross eligible rows: {subset}"
                self.assertEqual(self.failures(root, schema, "id", question), ["type"])

    def test_unknown_and_population_denominators_do_not_exempt(self):
        root, schema = self.audit_snapshot()
        for header in ("Across deduplicated rows", "Across total rows", "Across all rows",
                       "Across unspecified rows", "Stop-level missingness rates (denominator: row_count)",
                       "Stop-level missingness rates (denominator: opaque_metric)"):
            with self.subTest(header=header):
                question = f"Across all rows: id\n{header}: `type`\nAcross eligible rows: search_basis"
                self.assertEqual(self.failures(root, schema, "type", question), ["type"])

    def test_lafd_single_line_audit(self):
        root, schema = self.audit_snapshot()
        question = ("  - Across all deduplicated rows: blank `id`.\n"
                    "  - Across non-cancelled emergency rows: blank/unparseable `on_scene_time_gmt`.")
        self.assertEqual(self.failures(root, schema, "on_scene_time_gmt", question), [])

    def test_austin_single_line_audit(self):
        root, schema = self.audit_snapshot()
        for denominator in ("conducted searches `search_conducted = 1`", "all conducted searches"):
            with self.subTest(denominator=denominator):
                question = ("- **Stop-level missingness rates (denominator: `deduplicated_row_count`):** `type`.\n"
                            f"- **Search-level missingness rates (denominator: {denominator}):** "
                            "Class D undocumented `search_basis` and blank/invalid `contraband_found`.\n"
                            "- **Other rate:** `on_scene_time_gmt`.")
                self.assertEqual(self.failures(root, schema, "search_basis contraband_found", question), ["on_scene_time_gmt", "type"])

    def test_partial_statistics_still_scan_for_sentinels(self):
        root, schema = self.audit_snapshot()
        table = schema["objects"][0]
        table["row_count"] = 1
        column = table["columns"][1]
        column["null_count"] = 0
        for stats in ({}, {"blank_count": 0}):
            with self.subTest(stats=stats):
                column.update(stats)
                self.assertEqual(self.failures(root, schema, "type", ""), ["type"])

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
                    checks._check_skip_flags(schema)
                message = str(error.exception)
                self.assertIn(key, message)
                self.assertIn(REQUIRED, message)
                self.assertNotIn("private detail", message)
                if level == 2:
                    self.assertIn("secret", message)

    def test_catalog_disclosures(self):
        h = self.prepare()
        h.stakeholder(2)
        for key in ("missing_pct", "null_rate", "row_count", "blank_count"):
            with self.subTest(key=key), h.fork_run():
                path = h.root / "stage2/stage2_catalog.json"
                data = checks.read(path)
                data["objects"][0][key] = 123456
                path.chmod(0o644)
                h.put(path, data)
                rec = str(h.gate(2, 1))
                self.assertIn("schema-only catalog", rec)
                self.assertNotIn("123456", rec)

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
            checks.check_schema_confirmation(root, record)
