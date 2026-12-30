"""Synthetic structural and post-lock multi-source checks."""
import json
import os
import re
import shlex
import sqlite3
import unittest
from contextlib import ExitStack, closing
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from gates import feasibility, lineage, provenance, project_provenance
from gates.common import sha256_file
from gates.harness import catalog, checks, evidence, execution
from gates.harness.__main__ import parser
from gates.harness.files import next_path, read
from gates.tests.test_hardened_harness import SyntheticRun
from gates.tests.test_v3_provenance import requires_sandbox


def graph(names=("left", "right")):
    sources = [dict(source_id=name, schema_ref="catalog", dictionary_ref="dictionary",
                    declared_keys=["id"]) for name in names]
    nodes = [dict(node_id=name, source_id=name, table=name, field="amount",
                  meaning="Duration", unit="minutes") for name in names]
    edges = [{"from": names[0], "to": name, "join_keys": ["id"], "cardinality": "1:1",
              "transformation": "identity", "effective_time": {}, "documented_basis": "shared ID"}
             for name in names[1:]]
    return dict(sources=sources, nodes=nodes, edges=edges,
                terms=[dict(term_id="duration", node_refs=list(names), proxy_status="direct")])


def table(db, name, rows):
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute(f'CREATE TABLE "{name}" (id TEXT, amount REAL DEFAULT 12345, date TEXT)')
        conn.executemany(f'INSERT INTO "{name}" VALUES(?,?,?)', rows)


ROWS = [("a", 3, "2025-01-01"), ("b", 4, "2025-02-01")]


class Lineage(SyntheticRun, unittest.TestCase):
    def setup_graph(self, left=ROWS, right=ROWS, cross=False, clock="date", csv_text=None, source="rates"):
        self.root = self.home / "joined"
        db = self.home / "left.db"
        table(db, "left", left)
        table(self.home / "right.sqlite" if cross else db, "right", right)
        if clock != "date":
            with closing(sqlite3.connect(db)) as conn:
                for name in ("left", "right"):
                    conn.execute(f'ALTER TABLE "{name}" RENAME COLUMN date TO "{clock}"')
        args = ["--db", db]
        if cross:
            csv = self.home / "rates.csv"
            csv.write_text(csv_text or "id,amount,date\na,3,2025-01-01\nb,4,2025-02-01\n")
            args = ["--source", f"left={db}", "--source", f"right={self.home / 'right.sqlite'}",
                    "--source", f"{source}={csv}"]
        self.cli("init", "--case-id", "joined", "--brief", self.note, *args)
        field = f"{source}.amount" if cross else "id"
        self.put("stage1/stage1_decision.md", f"Consider waiting. Required field: {field}")
        self.framing()
        return graph(("left", "right", source)) if cross else graph()

    def score(self, data, code=0):
        self.put(lineage.FAMILY, data)
        self.assertIn("PASS", self.cli("lineage"))
        self.close(2)
        return json.loads(self.cli("lineage", "--post-lock", code=code))

    def test_legacy(self):
        self.framing()
        self.close(2)
        self.assertIsNone(lineage.validate_prelock(self.root))
        self.assertNotIn("sources", catalog.catalog(self.root))
        self.assertEqual(lineage.approved_snapshots(self.root)["data"]["path"], "input/data.sqlite")
        self.assertNotIn("lineage", feasibility.compute(self.root, 10**20)[0])

    def test_one_database(self):
        data = self.setup_graph()
        self.put(lineage.FAMILY, data)
        with patch.object(lineage, "_assess", side_effect=AssertionError):
            self.assertIn("lock", self.cli("lineage", "--post-lock", code=2))
        result = self.score(data)
        self.assertEqual(result["terms"][0]["ruling"], "yes")
        self.assertEqual(result["edges"], [{"from": "left", "to": "right", "ruling": "yes", "defects": []}])
        self.cli("feasibility")
        self.assertEqual(read(self.root / "gates/feasibility/stage2.json")["lineage"], result)

    @requires_sandbox
    def test_one_database_stage4(self):
        self.score(self.setup_graph())
        self.cli("feasibility")
        python = sql_runner("input/data.sqlite")
        r = """
library(dplyr)

## Load and reconcile both tables from the same frozen database ####
compare_tables <- function(path) {
  db <- DBI::dbConnect(RSQLite::SQLite(), path, flags = RSQLite::SQLITE_RO)
  on.exit(DBI::dbDisconnect(db))
  tables <- c("left", "right") %>%
    purrr::map(~ DBI::dbReadTable(db, .x) %>% janitor::clean_names() %>% select(id, amount))
  joined <- purrr::reduce(tables, inner_join, by = join_by(id), relationship = "one-to-one")
  stopifnot(nrow(joined) > 0, !anyNA(joined))
  list(answer = as.integer(all(joined$amount.x == joined$amount.y)))
}
""" + deliver_r('compare_tables("input/data.sqlite")')
        with patch.object(self, "design", self.design_files):
            self.tracks(python, r)
        self.put("stage4/track_a.sql", "SELECT min(l.amount = r.amount) FROM [left] l JOIN [right] r USING(id)")
        result = self.gate(4)["stage4"]
        for item in result["provenance"]["manifests"]:
            self.assertNotIn("snapshots", read(self.root / item["path"]))
        self.cli("verify", 4)

    def test_cross_database_csv(self):
        data = self.setup_graph(cross=True)
        self.assertIn("missing stage2/lineage", str(self.gate(2, 1)))
        result = self.score(data)
        self.assertEqual([e["ruling"] for e in result["edges"]], ["yes", "yes"])
        self.assertFalse(checks.detect_stage2_material_surprise("Required field: rates.amount", catalog.catalog(self.root)))
        self.assertEqual(self.cli("feasibility"), "[]\n")
        record = read(self.root / "gates/feasibility/stage2.json")
        self.assertIn(dict(term="rates.amount", feasible="yes", failure_type=None), record["terms"])
        self.review(self.design_files())
        self.gate(3)
        schema = catalog.catalog(self.root)
        self.assertEqual(set(schema["sources"]), {"left", "right", "rates"})
        self.assertNotIn("12345", json.dumps(schema))
        for source in schema["sources"].values():
            self.assertEqual(source["db_sha256_before"], source["db_sha256_after"])
            for obj in source["objects"]:
                self.assertNotIn("sql", obj)
                self.assertTrue(all(c["dflt_value"] is None for c in obj["columns"]))
        files = lineage.verify_snapshots(self.root, lineage.approved_snapshots(self.root))
        self.assertEqual(len(files), 4)
        for stage in range(2, 6):
            hashes = {r["path"]: r["sha256"] for r in evidence.inputs(self.root, stage)}
            for path in files | {self.root / lineage.FAMILY}:
                self.assertEqual(hashes[str(path.relative_to(self.root))], sha256_file(path))
        csv = self.root / "input/sources/rates.csv"
        csv.chmod(0o644)
        csv.write_text("changed")
        csv.chmod(0o444)
        with self.assertRaisesRegex(ValueError, "changed snapshot"):
            lineage.verify_postlock(self.root)

    def test_boundary(self):
        data = self.setup_graph()
        for key in ("observed_cardinality", "actual_cardinality", "match_rate", "row_count", "null_rate",
                    "missing_rate", "drift", "examples", "sample_values", "observed_values"):
            with self.subTest(key=key), self.assertRaises(ValueError):
                bad = deepcopy(data)
                bad["edges"][0][key] = "hidden"
                self.put(lineage.FAMILY, bad)
                lineage.validate_prelock(self.root)
        for text in ("match rate 92%", "42 rows", "observed cardinality many", "example: abc",
                     "sample values abc", "drift is high", "coverage = good", "ninety percent of station keys join",
                     "eighty stations unmatched", "42k rows", "0 rows"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                data["nodes"][0]["meaning"] = text
                self.put(lineage.FAMILY, data)
                lineage.validate_prelock(self.root)
        self.assertIn("structural", str(self.gate(2, 1)))
        data["nodes"][0]["meaning"] = "Threshold of 95% in June 2026"
        self.put(lineage.FAMILY, data)
        lineage.validate_prelock(self.root)
        for row, key in ((data["edges"][0], "documented_basis"), (data["sources"][0], "dictionary_ref"),
                         (data["terms"][0], "proxy_status"), (data["nodes"][0], "unit")):
            old = row[key]
            row[key] = "42k rows"
            self.put(lineage.FAMILY, data)
            with self.assertRaisesRegex(ValueError, "statistic"):
                lineage.validate_prelock(self.root)
            row[key] = old

    def test_references(self):
        data = self.setup_graph()
        for group, key, value in (("nodes", "source_id", "absent"), ("edges", "from", "absent"),
                                  ("edges", "to", "absent"), ("terms", "node_refs", ["absent"]),
                                  ("nodes", "table", "absent"), ("nodes", "field", "absent"),
                                  ("edges", "join_keys", ["absent"])):
            with self.subTest(key=key), self.assertRaises(ValueError):
                bad = deepcopy(data)
                bad[group][0][key] = value
                self.put(lineage.FAMILY, bad)
                lineage.validate_prelock(self.root)

    def test_fanout(self):
        result = self.score(self.setup_graph(ROWS * 2, ROWS * 2), 1)
        self.assertIn("LINEAGE_M2M_JOIN", result["edges"][0]["defects"])
        self.assertIn("LINEAGE_M2M_JOIN", self.cli("feasibility", code=1))
        self.note.write_text("FEASIBILITY_ACCEPT duration LINEAGE_M2M_JOIN")
        self.stakeholder(2)
        self.close(2)
        self.assertIn("LINEAGE_M2M_JOIN", self.cli("feasibility", code=1))

    def test_wrong_identifiers(self):
        result = self.score(self.setup_graph(right=[("z", 1, "2025-02-01")]), 1)
        self.assertIn("LINEAGE_KEY_MISMATCH", result["terms"][0]["defects"])

    def test_units_and_expiry(self):
        data = self.setup_graph()
        data["nodes"][1]["unit"] = "seconds"
        data["edges"][0]["effective_time"] = {"valid_to": "2024-12-31"}
        result = self.score(data, 1)
        self.assertEqual(result["defects"], ["LINEAGE_EXPIRED_MAPPING", "LINEAGE_UNIT_MISMATCH"])

    def test_coverage_freshness_missingness_and_drift(self):
        rows = ROWS + [("c", 6, "2025-03-01")]
        result = self.score(self.setup_graph(rows, [ROWS[0], ("b", None, "2025-02-01")]), 1)
        self.assertEqual(result["defects"], ["LINEAGE_COVERAGE", "LINEAGE_DRIFT",
                                              "LINEAGE_FRESHNESS", "LINEAGE_MISSINGNESS"])
        self.assertEqual(result["ruling"], "partly")

    def test_lineage_redaction_and_reentry(self):
        rows = ROWS + [("c", 6, "2025-03-01")]
        result = self.score(self.setup_graph(rows, [ROWS[0], ("b", None, "2025-02-01")]), 1)
        self.assertEqual(set(result), {"ruling", "defects", "edges", "terms"})
        self.assertEqual(set(result["edges"][0]), {"from", "to", "ruling", "defects"})
        self.assertEqual(set(result["terms"][0]), {"term_id", "ruling", "defects"})
        output = self.cli("feasibility", code=1)
        record = read(self.root / "gates/feasibility/stage2.json")
        self.assertEqual(record["result"], "REOPEN")
        self.assertEqual(record["lineage"], result)
        self.assertNotRegex(output + json.dumps(result), r"\d|matched_keys|missing_rate|coverage|first|last")
        lines = [f"FEASIBILITY_ACCEPT duration {code}" for code in result["defects"]]
        for approvals, status in ((lines[:-1], 1), (lines, 0)):
            self.note.write_text("\n".join(approvals))
            self.stakeholder(2)
            self.close(2)
            failures = json.loads(self.cli("feasibility", code=status))
            self.assertEqual([r["failure_type"] for r in failures], result["defects"][len(approvals):])

    def test_dates_and_connectivity(self):
        data = self.setup_graph(clock="flight_date")
        bad = deepcopy(data)
        bad["edges"] = []
        self.put(lineage.FAMILY, bad)
        with self.assertRaisesRegex(ValueError, "disconnected"):
            lineage.validate_prelock(self.root)
        edge = data["edges"][0]
        edge["effective_time"] = "until winter"
        self.put(lineage.FAMILY, data)
        with self.assertRaisesRegex(ValueError, "effective_time"):
            lineage.validate_prelock(self.root)
        edge["effective_time"] = dict(window_start="2025-01-01", valid_to="2025-01-15")
        self.assertEqual(self.score(data, 1)["defects"], ["LINEAGE_EXPIRED_MAPPING"])
        for window in (dict(start="2025-01-15"), dict(valid_from="2025-01-15"),
                       dict(window_start="2025-03-01", end="2025-02-10")):
            edge["effective_time"] = window
            report = lineage._assess(self.root, data, lineage.approved_snapshots(self.root), catalog.catalog(self.root))
            self.assertIn("LINEAGE_EXPIRED_MAPPING", report["defects"])

    def test_missing_horizon(self):
        data = self.setup_graph(clock="day")
        data["edges"][0]["effective_time"] = {"end": "2020-01-01"}
        self.assertEqual(self.score(data, 1)["defects"], ["LINEAGE_EXPIRED_MAPPING"])
        data["edges"][0]["effective_time"] = {"window_start": "2025-01-01", "end": "2025-01-15"}
        report = lineage._assess(self.root, data, lineage.approved_snapshots(self.root), catalog.catalog(self.root))
        self.assertEqual(report["ruling"], "no")

    def test_csv_missing_values_and_keys(self):
        rows = [("NA", 1, "2025-01-01"), ("b", 4, "2025-02-01")]
        data = self.setup_graph(rows, rows, cross=True, csv_text="id,amount,date\nNA, nA ,2025-01-01\nb,N/a,2025-02-01\n")
        result = self.score(data, 1)
        self.assertIn("LINEAGE_COVERAGE", result["edges"][1]["defects"])
        self.assertIn("LINEAGE_UNPOPULATED", result["edges"][1]["defects"])
        self.assertIn("field_unpopulated", self.cli("feasibility", code=1))

    def test_missing_keys_do_not_establish_cardinality(self):
        rows = [(" n/a ", 3, "2025-01-01")] * 2 + ROWS
        result = self.score(self.setup_graph(rows, rows), 1)
        self.assertEqual(result["defects"], ["LINEAGE_COVERAGE"])

    def test_shared_table_names(self):
        with closing(sqlite3.connect(":memory:")) as left, closing(sqlite3.connect(":memory:")) as right:
            left.executescript("CREATE TABLE t(id); INSERT INTO t VALUES(1)")
            right.executescript("CREATE TABLE t(id, amount); INSERT INTO t VALUES(2, 'NA')")
            sources = {"left": {"tables": {"t": ["id"]}}, "right": {"tables": {"t": ["id", "amount"]}}}
            rows = feasibility.assess(None, {"sources": sources}, "Required fields: t.id, t.amount",
                                      "Across all rows: id\nAcross rows where t.id = 2: t.amount",
                                      sources=[(left, sources["left"]), (right, sources["right"])])
            self.assertEqual({r["term"]: r["failure_type"] for r in rows},
                             {"t.amount": "field_unpopulated", "t.id": None})

    def test_catalog_identifiers(self):
        data = self.setup_graph(cross=True, source="noaa_2024_daily",
                                csv_text="id,amount,samples\na,3,2025-01-01\nb,4,2025-02-01\n")
        data["edges"][1]["effective_time"] = {"from_field": "date", "to_field": "samples"}
        self.assertEqual(self.score(data)["ruling"], "yes")

    def test_schema_ref_paths(self):
        data = self.setup_graph()
        source = data["sources"][0]
        for name in ("stage2/stage2_profile.json", "stage2/stage2_catalog.json 42 rows"):
            source["schema_ref"] = name
            self.put(lineage.FAMILY, data)
            with self.assertRaisesRegex(ValueError, "statistic"):
                lineage.validate_prelock(self.root)
        self.put("stage2/stage2_profile.json", catalog.catalog(self.root))
        for name in ("stage2/stage2_catalog.json", "stage2_catalog.json", "stage2/stage2_profile.json"):
            source["schema_ref"] = name
            self.put(lineage.FAMILY, data)
            lineage.validate_prelock(self.root)

    def bridge(self):
        names = ("orders", "crosswalk", "customers", "payments")
        self.root = self.home / "bridge"
        db = self.home / "bridge.db"
        for name in names:
            table(db, name, ROWS if name in names[:2] else ROWS[1:])
        self.cli("init", "--case-id", "bridge", "--brief", self.note, "--db", db)
        self.put("stage1/stage1_decision.md", "Consider waiting. Required field: id")
        self.framing()
        data = graph(names)
        data["edges"][1]["from"] = "crosswalk"
        data["edges"][2].update({"from": "payments", "to": "customers"})
        data["terms"][0]["node_refs"] = ["orders", "payments"]
        return data

    def test_bridge_relock(self):
        data = self.bridge()
        self.score(data, 1)
        for key, value in (("cardinality", "n:n"), ("transformation", "aggregate")):
            revised = deepcopy(data)
            revised["edges"][1][key] = value
            self.put(next_path(self.root / lineage.FAMILY), revised)
            self.stakeholder(2)
            self.gate(2)
            self.assertIn("LINEAGE_MEANING_CHANGED", self.cli("lock", 2, "--by", "parent", code=2))

    def test_bridge_acceptance(self):
        report = self.score(self.bridge(), 1)
        self.assertEqual([e["defects"] for e in report["edges"]], [[], ["LINEAGE_COVERAGE"], []])
        self.assertEqual(json.loads(self.cli("feasibility", code=1)),
                         [dict(term="duration", failure_type="LINEAGE_COVERAGE")])
        self.note.write_text("FEASIBILITY_ACCEPT duration LINEAGE_COVERAGE")
        self.stakeholder(2)
        self.close(2)
        self.assertEqual(self.cli("feasibility"), "[]\n")

    def test_unassigned_duplicate_coverage(self):
        from gates import feasibility_ruling
        from gates.common import Gate
        from gates.harness.files import ref

        data = self.bridge()
        data["edges"].append(dict(data["edges"][1], **{"from": "other", "to": "lookup"}))
        data["nodes"].extend([dict(data["nodes"][1], node_id="other"),
                              dict(data["nodes"][2], node_id="lookup")])
        self.score(data, 1)
        self.note.write_text("FEASIBILITY_ACCEPT duration LINEAGE_COVERAGE")
        self.stakeholder(2)
        self.close(2)
        self.assertEqual(json.loads(self.cli("feasibility", code=1)),
                         [dict(term="lineage", failure_type="LINEAGE_COVERAGE")])
        gate = Gate("G2F", self.root)
        framing = {"lineage": ref(self.root, self.root / lineage.FAMILY)}
        feasibility_ruling.lineage_checks(gate, framing, post_lock=True, within={"duration"},
                                          conditions=[dict(term="duration", limit="partial coverage")])
        self.assertEqual(gate.checks[-1]["check"], "Lineage feasibility")
        self.assertEqual(gate.result()["result"], "FAIL")

    def test_outgoing_relock(self):
        data = self.setup_graph(ROWS * 2, ROWS * 2)
        data["terms"][0]["node_refs"] = ["left"]
        self.score(data, 1)
        data["edges"][0]["cardinality"] = "n:n"
        self.put("stage2/lineage_v2.json", data)
        self.stakeholder(2)
        self.gate(2)
        self.assertIn("LINEAGE_MEANING_CHANGED", self.cli("lock", 2, "--by", "parent", code=2))

    def test_relock(self):
        data = self.setup_graph()
        self.score(data)
        before = catalog.catalog(self.root)
        after = deepcopy(before)
        after["objects"][0]["columns"][1]["type"] = "TEXT"
        self.assertEqual(lineage.detect_meaning_change(data, data, before, after), "LINEAGE_MEANING_CHANGED")
        data["nodes"][0]["meaning"] = "Elapsed duration"
        self.put("stage2/lineage_v2.json", data)
        with self.assertRaisesRegex(ValueError, "LINEAGE_MEANING_CHANGED"):
            evidence.prerequisites(self.root, 3)
        self.assertIn("LINEAGE_MEANING_CHANGED", self.cli("lineage", "--post-lock", code=2))
        self.stakeholder(2)
        self.gate(2)
        self.assertIn("LINEAGE_MEANING_CHANGED", self.cli("lock", 2, "--by", "parent", code=2))
        self.cli("lock", 2, "--by", "stakeholder", "--approval", "Approved")
        self.assertEqual(lineage.verify_postlock(self.root)["ruling"], "yes")

    def test_prelock_never_queries_rows(self):
        self.put(lineage.FAMILY, self.setup_graph())
        calls = []
        connect = sqlite3.connect

        def trace(database, **options):
            self.assertTrue(database.endswith("?mode=ro&immutable=1"))
            db = connect(database, **options)
            db.set_trace_callback(calls.append)
            return db

        with patch("sqlite3.connect", trace):
            self.cli("lineage")
            self.gate(2)
        self.assertIn("PRAGMA query_only=ON", calls)
        self.assertTrue(all(q.startswith("PRAGMA") or "sqlite_master" in q for q in calls))

    def test_conversion_and_declared_unit(self):
        data = self.setup_graph()
        data["nodes"][1]["unit"] = "seconds"
        data["edges"][0]["transformation"] = "convert minutes to seconds"
        self.assertEqual(self.score(data)["ruling"], "yes")
        data["sources"][1]["units"] = {"amount": "hours"}
        self.put("stage2/lineage_v2.json", data)
        self.stakeholder(2)
        self.close(2)
        result = json.loads(self.cli("lineage", "--post-lock", code=1))
        self.assertIn("LINEAGE_UNIT_MISMATCH", result["defects"])

    def test_planned_experiment_with_source_named_data(self):
        self.root = self.home / "named_data"
        primary = self.home / "primary.db"
        table(primary, "left", ROWS)
        other = self.home / "other.db"
        table(other, "right", ROWS)
        self.cli("init", "--case-id", "named_data", "--brief", self.note, "--source", f"data={primary}",
                 "--source", f"right={other}")
        self.put("stage1/stage1_decision.md", "Consider waiting. Required field: id")
        data = graph()
        data["sources"][0]["source_id"] = data["nodes"][0]["source_id"] = "data"
        self.put(lineage.FAMILY, data)
        self.design()
        self.put("stage3/modes.json", dict(active_modes=["experiment"], ml_mode="None", status="ready",
                 why="Random assignment", rejected="Observation", experiment=dict(mode="randomized")))
        self.put("stage3/experiment_design.json", dict(timing="planned"))
        message = "Multi-source planned experiments require --source only (without --db)"
        result = self.cli("mode-check", code=2)
        self.assertNotIn(message, result)
        self.assertIn("Obtain experiment_agreement", result)

    def test_planned_experiment_with_db_and_source(self):
        self.root = self.home / "mixed"
        primary = self.home / "primary.db"
        table(primary, "left", ROWS)
        other = self.home / "other.db"
        table(other, "right", ROWS)
        self.cli("init", "--case-id", "mixed", "--brief", self.note, "--db", primary,
                 "--source", f"right={other}")
        self.put("stage1/stage1_decision.md", "Consider waiting. Required field: id")
        data = graph()
        data["sources"][0]["source_id"] = data["nodes"][0]["source_id"] = "data"
        self.put(lineage.FAMILY, data)
        self.design()
        self.put("stage3/modes.json", dict(active_modes=["experiment"], ml_mode="None", status="ready",
                 why="Random assignment", rejected="Observation", experiment=dict(mode="randomized")))
        self.put("stage3/experiment_design.json", dict(timing="planned"))
        message = "Multi-source planned experiments require --source only (without --db)"
        self.assertIn(message, self.cli("mode-check", code=2))
        # Simulate a Stage 3 lock created before the mode check was added.
        with patch.object(evidence, "locked_snapshot"):
            self.assertIn(message, self.cli("outcomes", "--db", other, "--looks", self.note, code=2))
        self.assertFalse((self.root / "outcomes").exists())

    def test_db_plus_source_and_live_unit(self):
        self.root = self.home / "with_primary"
        primary = self.home / "primary.db"
        other = self.home / "other.db"
        table(primary, "left", ROWS)
        table(other, "right", ROWS)
        with closing(sqlite3.connect(other)) as db, db:
            db.execute("ALTER TABLE [right] ADD COLUMN amount_unit TEXT DEFAULT 'hours'")
        self.cli("init", "--case-id", "primary", "--brief", self.note, "--db", primary,
                 "--source", f"right={other}", "--simulation")
        self.put("stage1/stage1_decision.md", "Consider waiting. Required field: id")
        self.framing()
        data = graph()
        data["sources"][0]["source_id"] = data["nodes"][0]["source_id"] = "data"
        self.assertIn("LINEAGE_UNIT_MISMATCH", self.score(data, 1)["defects"])

    def test_recheck_after_assessment(self):
        self.score(self.setup_graph(cross=True))
        path = self.root / "input/sources/right.sqlite"

        def change(*args):
            path.chmod(0o644)
            path.write_bytes(b"changed")
            path.chmod(0o444)

        with patch.object(lineage, "_assess", change), self.assertRaisesRegex(ValueError, "changed snapshot"):
            lineage.verify_postlock(self.root)

    def test_invalid_source_id(self):
        self.root = self.home / "bad"
        self.assertIn("invalid", self.cli("init", "--case-id", "bad", "--source", "../bad=bad.db", code=2))
        self.assertFalse((self.root / "input/bad.sqlite").exists())

    def test_upstream_meaning(self):
        data = graph()
        data["terms"][0]["node_refs"] = ["right"]
        for group, key, value in (("terms", "proxy_status", "proxy"), ("nodes", "field", "other"),
                                  ("nodes", "unit", "seconds"), ("nodes", "meaning", "Elapsed time"),
                                  ("edges", "transformation", "aggregate"), ("sources", "schema_ref", "other"),
                                  ("sources", "dictionary_ref", "other"), ("sources", "time_basis", "date")):
            with self.subTest(key=key):
                revised = deepcopy(data)
                revised[group][0][key] = value
                self.assertEqual(lineage.detect_meaning_change(data, revised), "LINEAGE_MEANING_CHANGED")

    def test_project_lineage_binding(self):
        from gates import feasibility_ruling, stakeholder
        from gates.common import Gate, record_gate
        from gates.harness.files import ref, save

        data = self.setup_graph()
        path = self.put(lineage.FAMILY, data)
        framing = {"lineage": ref(self.root, path)}
        gate = Gate("G2", self.root)
        feasibility_ruling.lineage_checks(gate, {})
        self.assertEqual(gate.result()["result"], "FAIL")
        # A project uses a G2 receipt and a captured framing lock.
        start = self.root / "run_start.json"
        inputs = read(start)["inputs"]
        start.unlink()
        save(start, dict(inputs=inputs))
        gate = Gate("G2", self.root)
        for rel in (stakeholder.SUBJECT["2"], stakeholder.lock_rel("2")):
            save(self.root / rel, framing)
            gate.use(rel)
        feasibility_ruling.lineage_checks(gate, framing)
        self.assertEqual(gate.result()["result"], "PASS")
        record_gate(self.root, gate.result())
        post = Gate("G2F", self.root)
        feasibility_ruling.lineage_checks(post, framing, post_lock=True)
        self.assertEqual(post.result()["result"], "PASS", post.checks)
        self.assertEqual(post.checks[-1]["detail"]["terms"][0]["ruling"], "yes")

    def test_relative_project_gates_and_owner_ruling(self):
        from gates import stage_gates
        from gates.common import record_gate
        from gates.harness.files import ref, save
        from gates.tests import fixture_project as fixture
        from gates.tests import test_fix_v01_item5_lock_split as ruling

        for expected, right, bounded in (("partly", ROWS[:1], False), ("no", [("z", 4, "2025-02-01")], False),
                                         ("partly", ROWS[1:], True)):
            self.root = self.home / ("bounded" if bounded else expected)
            root = os.path.relpath(self.root)
            db = self.root / "input/data.sqlite"
            db.parent.mkdir(parents=True)
            table(db, "left", ROWS)
            table(db, "right", right)
            db.chmod(0o444)
            save(self.root / "run_start.json", dict(inputs={"data.sqlite": sha256_file(db)}))
            data = graph()
            data["terms"][0]["term_id"] = "active customer status"
            path = self.root / lineage.FAMILY
            path.parent.mkdir()
            save(path, data)
            key = "stage2_framing.json"
            framing = dict(fixture.EXTRAS[key], lineage=ref(self.root, path))
            fixture.build_r_project(str(self.root), last=2, extras={key: framing})
            chat = [*ruling.CHAT2_RULING[:-1], ("S2-M02", *ruling.CHAT2_RULING[-1][1:])]
            limit, quote = ruling.LIMIT, ruling.QUOTE
            if bounded:
                limit = "active customer status is partly confirmed with no more than 10% missing"
                quote = f"if {limit}, proceed and state that limit"
                chat[1] = (*chat[1][:3], f"Feasibility ruling: {quote}. Anything else comes back to me.")
            with patch.object(fixture, "CHAT2", chat):
                fixture.add_stage2(str(self.root), str(self.home / "pin"))
            receipt = stage_gates.g2(root)
            self.assertEqual(receipt["result"], "PASS", [c for c in receipt["checks"] if c["result"] == "FAIL"])
            record_gate(root, receipt)
            term = dict(term="active customer status", confirmed="partly", limit=limit)
            condition = dict(term=term["term"], accept=["partly"], limit=limit)
            if bounded:
                term["measured"] = {"share_missing": {"count": 3, "of": 100}}
                condition["bound"] = dict(measure="share_missing", max=10)
            fixture.add_feasibility(root, feas="partly", extra_q={"terms": [
                term,
                dict(term="order amount", confirmed="yes")]})
            before = stage_gates.g2f(root)
            check = next(c for c in before["checks"] if c["check"] == "Lineage feasibility")
            self.assertEqual(check["result"], "FAIL")
            self.assertEqual(check["detail"]["ruling"], expected)
            self.assertNotRegex(json.dumps(check["detail"]), r"\d|matched_keys|coverage|first|last")
            conditional = "artifacts/stage2_feasibility_ruling.json"
            fixture.wj(root, conditional, dict(capture="S2-M02R", quote=quote, conditions=[condition]))
            ruled = stage_gates.g2f(root)
            self.assertEqual([c["check"] for c in ruled["checks"] if c["result"] == "FAIL"],
                             [] if expected == "partly" and not bounded else ["Lineage feasibility"])
            if bounded:
                self.assertEqual(check["detail"]["defects"], ["LINEAGE_COVERAGE"])
                self.assertEqual(ruled["result"], "FAIL")
            else:
                (self.root / conditional).unlink()
            name = stage_gates.FEASIBILITY
            record = fixture.rj(root, name)
            record["owner_decision"] = fixture.owner_2f_decision(root, words="Proceed with partial coverage.")
            fixture.wj(root, name, record)
            fixture.review(root, "artifacts/stage2f/reviews/risk_reviewer_feasibility.json", "risk_reviewer", [name])
            after = stage_gates.g2f(root)
            self.assertEqual([c["check"] for c in after["checks"] if c["result"] == "FAIL"],
                             [] if expected == "partly" else ["Lineage feasibility"])


WEATHER_SQL = """
WITH reports AS (
    SELECT STATION, datetime(DATE, '+1 hour') AS local_clock,
           CAST(HourlyPrecipitation AS REAL) AS rain_mm
    FROM weather.noaa WHERE REPORT_TYPE = 'FM-15'
)
SELECT sum(CASE WHEN rain_mm >= 1 THEN delay_minutes ELSE 0 END)
FROM flights JOIN reports
  ON STATION = CASE origin WHEN 'ORD' THEN 'USW00094846' WHEN 'MDW' THEN 'USW00014819' END
 AND date(local_clock) = flight_date
 AND CAST(strftime('%H', local_clock) AS INTEGER) = departure_hour
WHERE CAST(strftime('%Y', flight_date) AS INTEGER) = 2026
"""

def sql_runner(database, setup="", query='Path("stage4/track_a.sql").read_text()'):
    return """
import json, os, sqlite3
from pathlib import Path

if "HARNESS_FIXTURES" in os.environ:
    edge = json.loads(Path(os.environ["HARNESS_FIXTURES"]).read_text())["fixtures"][0]
    result = {"edge": {"answer": sum(edge["inputs"])}}
    target = Path(os.environ["HARNESS_FIXTURE_OUT"]) / "a.json"
else:
    db = sqlite3.connect("file:/work/%s?mode=ro&immutable=1", uri=True)
    %s
    answer, = db.execute(%s).fetchone()
    result = {"answer": answer}
    target = Path(os.environ["HARNESS_LIVE_OUT"])
target.write_text(json.dumps(result))
""" % (database, setup, query)


ATTACH = """db.execute("ATTACH DATABASE 'file:/work/input/sources/noaa.sqlite?mode=ro&immutable=1' AS weather")"""
FLIGHTS_PY = sql_runner("input/sources/bts.sqlite", ATTACH)


def deliver_r(expression):
    return """
## Deliver ####
if (nzchar(Sys.getenv("HARNESS_FIXTURES"))) {
  edge <- jsonlite::read_json(Sys.getenv("HARNESS_FIXTURES"), simplifyVector = TRUE)
  result <- list(edge = list(answer = sum(unlist(edge$fixtures$inputs))))
  target <- file.path(Sys.getenv("HARNESS_FIXTURE_OUT"), "b.json")
} else {
  result <- %s
  target <- Sys.getenv("HARNESS_LIVE_OUT")
}
jsonlite::write_json(result, target, auto_unbox = TRUE)
""" % expression


FLIGHTS_R = """
library(dplyr)

## Config ####
cfg <- list(
  tables = c(bts = "flights", noaa = "noaa"),
  stations = tibble(origin = c("ORD", "MDW"), station = c("USW00094846", "USW00014819")),
  weather = c("hourly_precipitation", "hourly_visibility", "hourly_wind_speed"),
  rain_mm = 1, cdt_offset_seconds = 3600, report = "FM-15"
)

## Load ####
read_source <- function(table, source_id) {
  path <- sprintf("/work/input/sources/%s.sqlite", source_id)
  db <- DBI::dbConnect(RSQLite::SQLite(), path, flags = RSQLite::SQLITE_RO)
  on.exit(DBI::dbDisconnect(db))
  DBI::dbReadTable(db, table) %>% janitor::clean_names()
}

align_weather <- function(weather, cfg) {
  # Parse the fixed LST clock literally. The June flights use CDT throughout.
  reports <- weather %>%
    filter(report_type == cfg$report) %>%
    select(station, date, all_of(cfg$weather)) %>%
    tidyr::pivot_longer(all_of(cfg$weather), names_to = "measure", values_to = "reading") %>%
    mutate(reading = as.numeric(reading)) %>%
    tidyr::pivot_wider(names_from = measure, values_from = reading) %>%
    mutate(local_clock = as.POSIXct(date, format = "%Y-%m-%dT%H:%M:%S", tz = "UTC") +
             cfg$cdt_offset_seconds,
           flight_date = format(local_clock, "%Y-%m-%d"),
           departure_hour = as.integer(format(local_clock, "%H")))
  stopifnot(!anyNA(reports))
  reports
}

## Derive and group ####
rain_delay <- function(data, cfg) {
  flights <- data$bts %>%
    select(origin, flight_date, departure_hour, delay_minutes) %>%
    left_join(cfg$stations, join_by(origin), relationship = "many-to-one")
  weather <- align_weather(data$noaa, cfg)
  keys <- join_by(station, flight_date, departure_hour)
  stopifnot(nrow(anti_join(flights, weather, keys)) == 0)
  joined <- flights %>%
    left_join(weather, keys, relationship = "many-to-one") %>%
    mutate(wet_delay = if_else(hourly_precipitation >= cfg$rain_mm, delay_minutes, 0))
  stopifnot(nrow(joined) == nrow(flights), !anyNA(joined))
  joined %>% summarise(answer = sum(wet_delay)) %>% as.list()
}

""" + deliver_r("cfg$tables %>% purrr::imap(read_source) %>% rain_delay(cfg)")


class FlightWeather(SyntheticRun, unittest.TestCase):
    def weather_graph(self):
        self.root = self.home / "weather"
        self.note.write_text("Require 95% in June 2026. ORD USW00094846 MDW USW00014819. LST +1h to CDT.")
        db = self.home / "bts.sqlite"
        with closing(sqlite3.connect(db)) as conn:
            conn.executescript("""
                CREATE TABLE flights(origin TEXT, flight_date TEXT, departure_hour INTEGER, delay_minutes INTEGER);
                INSERT INTO flights VALUES ('ORD','2026-06-10',15,12), ('MDW','2026-06-10',16,5),
                                           ('ORD','2026-06-10',16,30);
                CREATE VIEW schedule AS SELECT *,
                    CASE origin WHEN 'ORD' THEN 'USW00094846' WHEN 'MDW' THEN 'USW00014819' END AS station_id,
                    printf('%sT%02d:00:00', flight_date, departure_hour) AS local_clock,
                    printf('%sT%02d:00:00', flight_date, departure_hour - 1) AS lst
                    FROM flights;
            """)
        csv = self.home / "noaa.csv"
        csv.write_text("STATION,DATE,REPORT_TYPE,HourlyPrecipitation,HourlyVisibility,HourlyWindSpeed\n"
                       "USW00094846,2026-06-10T14:00:00,FM-15,2.5,10,4\n"
                       "USW00014819,2026-06-10T15:00:00,FM-15,1.0,8,6\n"
                       "USW00094846,2026-06-10T15:00:00,FM-15,0.0,16,3\n")
        self.cli("init", "--case-id", "weather", "--brief", self.note,
                 "--source", f"bts={db}", "--source", f"noaa={csv}")
        self.put("stage1/stage1_decision.md", "Consider waiting. Required field: flights.flight_date")
        self.framing()
        data = graph(("bts", "noaa"))
        data["sources"][0].update(declared_keys=["station_id", "lst"], time_basis="flight_date")
        data["sources"][1].update(declared_keys=["STATION", "DATE"], time_basis="DATE",
                                  units=dict(HourlyPrecipitation="mm", HourlyVisibility="km", HourlyWindSpeed="m/s"))
        data["nodes"][0].update(table="schedule", field="station_id", meaning="Airport station", unit="identifier")
        data["nodes"][1].update(field="STATION", meaning="Weather station", unit="identifier")
        data["nodes"].append(dict(node_id="rain", source_id="noaa", table="noaa",
                                  field="HourlyPrecipitation", meaning="Hourly rain", unit="mm"))
        data["edges"][0].update(join_keys={"station_id": "STATION", "lst": "DATE"},
                                transformation="NOAA LST +1h to BTS CDT in June",
                                documented_basis="ORD USW00094846 MDW USW00014819")
        data["terms"][0].update(term_id="station alignment")
        data["terms"].append(dict(term_id="rain", node_refs=["rain"], proxy_status="direct"))
        return data

    def test_wrong_units_and_dst(self):
        data = self.weather_graph()
        data["nodes"][-1]["unit"] = "inches"
        data["edges"][0].update(join_keys={"station_id": "STATION", "local_clock": "DATE"},
                                transformation="identity")
        self.put(lineage.FAMILY, data)
        self.close(2)
        failures = self.cli("feasibility", code=1)
        self.assertIn("LINEAGE_UNIT_MISMATCH", failures)
        self.assertIn("LINEAGE_KEY_MISMATCH", failures)

    def prepare_tracks(self):
        self.put(lineage.FAMILY, self.weather_graph())
        self.close(2)
        self.assertEqual(self.cli("feasibility"), "[]\n")
        with patch.object(self, "design", self.design_files):
            self.tracks(FLIGHTS_PY, FLIGHTS_R)
        self.put("stage4/track_a.sql", WEATHER_SQL)
        for track in "ab":
            self.put(f"stage4/track_{track}_result.json", {"answer": 17})

    @requires_sandbox
    def test_weather_replay(self):
        self.prepare_tracks()
        self.put("stage4/run_track_a.py", sql_runner("input/sources/bts.sqlite",
                 'assert list(Path("input/sources").glob("*.sqlite"))\n    ' + ATTACH))
        result = self.gate(4)["stage4"]
        self.assertEqual(result["parity"]["verdict"], "PASS")
        self.assertEqual(result["provenance"]["verdict"], "PASS")
        for ref in result["provenance"]["manifests"]:
            manifest = read(self.root / ref["path"])
            self.assertEqual(manifest["used_sources"], ["bts", "noaa"])
            self.assertEqual([s["source_id"] for s in manifest["snapshots"]], ["bts", "noaa"])
            for row in manifest["snapshots"]:
                self.assertTrue(row["used"] and row["unchanged"])
                for key in ("expected", "before", "after", "opened"):
                    self.assertEqual(row[key + "_sha256"], sha256_file(self.root / row["path"]))
            csv = manifest["snapshots"][1]["csv"]
            self.assertFalse(csv["used"])
            self.assertIsNone(csv["opened_sha256"])
        self.cli("verify", 4)
        self.check_manifest(manifest)
        self.check_planned_open(manifest)
        path = self.root / "input/sources/noaa.sqlite"
        path.chmod(0o644)
        path.write_bytes(b"changed")
        path.chmod(0o444)
        self.assertIn("PROV_SNAPSHOT_MISMATCH", self.cli("verify", 4, code=2))

    @requires_sandbox
    def test_missing_or_unauthorized(self):
        self.prepare_tracks()
        for code, script in (
            ("PROV_NO_SNAPSHOT_OPEN", sql_runner("input/sources/bts.sqlite", query='"SELECT 17"')),
            ("PROV_UNAUTHORIZED_READ", sql_runner("input/sources/bts.sqlite", """
    try:
        Path("/work/stage3/fixtures.json").read_bytes()
    except FileNotFoundError:
        pass
    """ + ATTACH))):
            with self.subTest(code=code), self.fork_run():
                self.put("stage4/run_track_a.py", script)
                result = self.gate(4, 1)["stage4"]
                self.assertEqual(result["parity"]["verdict"], "PASS")
                self.assertIn(code, {s["code"] for s in result["provenance"]["signals"]})

    def check_planned_open(self, manifest):
        m = deepcopy(manifest)
        m["snapshot"]["origin"] = "outcomes/v1/outcomes.sqlite"
        expected = provenance.snapshot_expectations(self.root, read(self.root / "run_start.json"))
        expected.update({k: m[k] for k in ("execution_id", "mode", "workflow_version", "stage3_lock")})
        expected.update(snapshot_sha256=m["snapshot"]["expected_sha256"],
                        sources={s["path"]: s["reviewed_sha256"] for s in m["sources"]},
                        outputs={k: v["output"]["sha256"] for k, v in m["invocations"].items()})
        self.assertEqual(provenance.evaluate(m, expected), [
            dict(code="PROV_NO_SNAPSHOT_OPEN", track=m["track"], invocations=["live"], subject="input/data.sqlite")])
        live = m["invocations"]["live"]
        extra = "input/sources/extra.sqlite"
        self.put(extra, "unapproved")
        parsed = dict(accesses=[(1, "/work/" + extra, "read")])
        grants = {"/work/" + row["path"]: "snapshot" for row in m["snapshots"]}
        live["reads"].extend(provenance.classify(parsed, self.root, grants, [], m["track"])["reads"])
        self.assertIn(dict(code="PROV_UNAUTHORIZED_READ", track=m["track"], invocations=["live"], subject=extra),
                      provenance.evaluate(m, expected))
        (self.root / extra).unlink()
        live["reads"] = []
        m["used_sources"] = []
        for item in provenance.snapshot_files(m["snapshots"]):
            item.update(used=False, opened_sha256=None)
        for timed_out, complete in ((True, True), (False, False)):
            live.update(timed_out=timed_out, complete=complete)
            self.assertEqual([s["code"] for s in provenance.evaluate(m, expected)],
                             [] if timed_out else ["PROV_TRACE_INCOMPLETE"])

    def check_manifest(self, manifest):
        for change in (
                lambda m: m["snapshots"].reverse(),
                lambda m: m["invocations"]["live"]["reads"].append(
                    {"class": "snapshot", "path": "input/sources/unknown.sqlite"}),
                lambda m: m["snapshots"][0].update(path="input/sources/../bts.sqlite"),
                lambda m: m["snapshots"][1]["csv"].update(before_sha256="invalid"),
                lambda m: m["snapshots"][1].update(used=False),
                lambda m: m.update(used_sources=["bts"]),
                lambda m: m["snapshots"][1]["csv"].update(unchanged=False)):
            bad = deepcopy(manifest)
            change(bad)
            with self.assertRaises(ValueError):
                provenance.validate(bad)

    @requires_sandbox
    def test_csv_instead_of_sqlite(self):
        self.prepare_tracks()
        script = sql_runner("input/sources/bts.sqlite", """
    import csv
    db.execute("ATTACH DATABASE ':memory:' AS weather")
    db.execute("CREATE TABLE weather.noaa(STATION, DATE, REPORT_TYPE, HourlyPrecipitation, "
               "HourlyVisibility, HourlyWindSpeed)")
    with open("/work/input/sources/noaa.csv") as stream:
        rows = csv.reader(stream)
        next(rows)
        db.executemany("INSERT INTO weather.noaa VALUES(?,?,?,?,?,?)", rows)""")
        self.put("stage4/run_track_a.py", script)
        result = self.gate(4)["stage4"]
        csv_only = read(self.root / result["provenance"]["manifests"][0]["path"])
        noaa = csv_only["snapshots"][1]
        self.assertFalse(noaa["used"])
        self.assertIsNone(noaa["opened_sha256"])
        csv = noaa["csv"]
        self.assertTrue(csv["used"])
        self.assertEqual(csv["opened_sha256"], sha256_file(self.root / csv["path"]))
        self.assertEqual(csv_only["used_sources"], ["bts", "noaa"])
        self.cli("verify", 4)

        def project_signals(m):
            bound = []
            issues = project_provenance.manifest_signals(
                self.root, m, m["track"], m["execution_id"], m["stage3_lock"],
                {"sha256": m["snapshot"]["expected_sha256"]}, lambda item, code: bound.append(item))
            self.assertIn(dict(path=csv["path"], sha256=sha256_file(self.root / csv["path"])), bound)
            return issues

        csv_only["trace"] = csv_only["invocations"]["live"]["trace"]
        self.assertEqual(project_signals(csv_only), set())
        csv["expected_sha256"] = "0" * 64
        self.assertIn("PROV_SNAPSHOT_MISMATCH", project_signals(csv_only))

    def test_snapshot_handles(self):
        self.weather_graph()
        start = read(self.root / "run_start.json")
        approved = lineage.approved_snapshots(self.root, start)
        manifest = dict(track="track_a", snapshots=provenance.snapshot_records(approved),
                        snapshot=dict(path="input/data.sqlite", expected_sha256=start["inputs"]["data.sqlite"]))
        csv = self.root / approved["noaa"]["csv"]["path"]
        csv.chmod(0o644)
        with ExitStack() as stack, self.assertRaisesRegex(ValueError, "PROV_SNAPSHOT_MISMATCH"):
            execution.open_snapshots(self.root, manifest, stack)
        csv.chmod(0o444)
        original = csv.rename(self.home / "copy.csv")
        csv.symlink_to(original)
        with ExitStack() as stack, self.assertRaisesRegex(ValueError, "PROV_SNAPSHOT_MISMATCH"):
            execution.open_snapshots(self.root, manifest, stack)
        csv.unlink()
        original.rename(csv)
        with ExitStack() as stack:
            handles = execution.open_snapshots(self.root, manifest, stack)
            self.assertEqual(len(handles), 4)
            # Equal bytes at a new inode must still fail the post-execution check.
            data = csv.read_bytes()
            csv.unlink()
            csv.write_bytes(data)
            csv.chmod(0o444)
            execution.recheck_snapshots(manifest, handles)
            self.assertFalse(manifest["snapshots"][1]["csv"]["unchanged"])
        for fd, *_ in handles.values():
            with self.assertRaises(OSError):
                os.fstat(fd)

        # --db with --source has one shared primary mount.
        approved["data"] = dict(format="sqlite", path="input/data.sqlite", sha256=start["inputs"]["data.sqlite"])
        manifest["snapshots"] = provenance.snapshot_records(approved)
        with ExitStack() as stack:
            handles = execution.open_snapshots(self.root, manifest, stack)
            self.assertEqual(len(handles), 4)
            execution.recheck_snapshots(manifest, handles)
            self.assertTrue(all(item["unchanged"] for item in provenance.snapshot_files(manifest["snapshots"])))


class LineageDocs(SyntheticRun, unittest.TestCase):
    docs = Path(__file__).resolve().parents[2] / "docs"

    def test_links_and_contract(self):
        guide = self.docs / "multi_source_lineage.md"
        body = guide.read_text()
        for name in ("hardened_harness.md", "orchestration_templates.md"):
            links = re.findall(r"\]\((multi_source_lineage\.md)(#[\w-]+)?\)", (self.docs / name).read_text())
            self.assertTrue(links, name)
            for path, anchor in links:
                self.assertEqual((self.docs / path).resolve(), guide.resolve())
                if anchor:
                    self.assertIn("## " + anchor[1:].replace("-", " "), body.lower())
        for phrase in ("Compatibility and opt-in", "pre-lock boundary", "Post-lock G2F feasibility",
                       "Single-database multi-table", "Cross-database", "Role duties", "**Designer**",
                       "**Stakeholder**", "**Gate Runner**", "stage2/lineage_v2.json", "used_sources",
                       "LINEAGE_MEANING_CHANGED", "rc24.1", "CAST(strftime(...) AS INTEGER)"):
            self.assertIn(phrase, body)
        self.assertNotRegex(body, r"/(?:home/box|workspace/scratch)|run_r\d|\x40\w|(?i:philosoph\w*)")
        commands = re.findall(r"^python3 -m gates\.harness (.+)$", body, re.M)
        cli = parser()
        parsed = [cli.parse_args(shlex.split(line)) for line in commands]
        self.assertTrue(any(a.action == "init" and len(a.source) > 1 for a in parsed))
        for command in ('catalog "$run"', 'lineage "$run"', 'lineage "$run" --post-lock',
                        'feasibility "$run"', 'lock "$run" 2 --by stakeholder', 'gate "$run" 4',
                        'verify "$run" 4'):
            self.assertTrue(any(line == command or line.startswith(command + " ") for line in commands), command)

    def test_worked_examples(self):
        body = (self.docs / "multi_source_lineage.md").read_text()
        single, cross = map(json.loads, re.findall(r"```json\n(.*?)\n```", body, re.S))
        sql, = re.findall(r"```sql\n(.*?)\n```", body, re.S)
        self.assertIn("CAST(strftime('%H', f.departure_utc) AS INTEGER)", sql)
        self.assertEqual(sql.lower().count("strftime("), 1)
        for graph_data, schemas in [
            (single, {"data": "CREATE TABLE orders(customer_id); CREATE TABLE customers(customer_id);"}),
            (cross, {"flights": "CREATE TABLE schedule(station, departure_utc, wind_kt);",
                     "weather": "CREATE TABLE hourly(station_id, hour_utc, wind_ms);"})]:
            with self.subTest(sources=list(schemas)):
                self.root = self.home / next(iter(schemas))
                args = []
                for name, ddl in schemas.items():
                    path = self.home / f"{name}.sqlite"
                    with closing(sqlite3.connect(path)) as db:
                        db.executescript(ddl)
                    args.extend(["--db", path] if name == "data" else ["--source", f"{name}={path}"])
                self.cli("init", "--case-id", "docs", "--brief", self.note, *args)
                self.cli("catalog")
                self.put(lineage.FAMILY, graph_data)
                self.assertIn("PASS", self.cli("lineage"))

        with closing(sqlite3.connect(self.home / "flights.sqlite")) as db:
            db.execute("ATTACH DATABASE ? AS weather", (str(self.home / "weather.sqlite"),))
            db.execute("INSERT INTO schedule VALUES ('A','2026-06-01T09:00:00',5)")
            db.execute("INSERT INTO weather.hourly VALUES ('A','2026-06-01T09:00:00',1)")
            self.assertEqual(db.execute(sql).fetchall(), [(9, 5, 3600 / 1852)])
