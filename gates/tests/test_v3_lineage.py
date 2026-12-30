"""Synthetic structural and post-lock multi-source checks."""
import json
import os
import sqlite3
import unittest
from contextlib import closing
from copy import deepcopy
from unittest.mock import patch

from gates import feasibility, lineage
from gates.common import sha256_file
from gates.harness import catalog, checks, evidence
from gates.harness.files import next_path, read
from gates.tests.test_hardened_harness import SyntheticRun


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
