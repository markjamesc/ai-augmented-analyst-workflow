"""Fast local checks for the procedure, using only invented data."""
import json
import re
import shutil
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

from gates import dryrun, feasibility, lineage, ml_branch as ml, stage1_advisor as advisor
from gates.common import Gate
from gates.harness import catalog, checks, models, modes
from gates.harness.files import read
from gates.tests.test_hardened_harness import SyntheticRun


SIDE = "\nSIDE_METRIC none"


class Current(SyntheticRun):
    """Runs of the current version, whose framing names its side metrics."""
    fixture_version = None

    def setUp(self):
        super().setUp()
        self.put("stage1/stage1_decision.md", "Consider waiting. Required field: id" + SIDE)

    def framing(self):
        super().framing()
        self.put("stage2/stage2_question.md", "Use 95% in June 2026?" + SIDE)


class Procedure(Current, unittest.TestCase):
    def test_decision_and_catalog_rescan(self):
        self.stakeholder(1)
        for word in ("model_decision", "ml_design", "harness action", "mode_records", "Mode A", "mode B",
                     "stage3/modes.json"):
            with self.assertRaisesRegex(ValueError, "business rule"):
                checks.business_rule("Consider waiting. " + word)
        self.put("stage1/stage1_decision_v2.md", "Consider waiting. Mode A")
        self.assertIn("business rule", str(self.gate(1, 1)))
        self.put("stage1/stage1_decision_v3.md", "Consider waiting. rc24.1 FM-2 S3-5 G4C H7" + SIDE)
        self.gate(1)
        self.cli("catalog")
        self.put("stage2/stage2_question.md", "Wait?")
        catalog.validate(self.root, 3)
        self.put("stage3/notes.md", "rc24.1 38.4%")
        with self.assertRaisesRegex(ValueError, "statistic"):
            catalog.validate(self.root, 3)

    def test_draft_then_inline_model(self):
        self.put("stage1/stage1_decision.md", "Consider waiting.\nPARAM limit 10%\nPARAM cutoff 5" + SIDE)
        statement = "[STAKEHOLDER] Triage units. Flag or wait, otherwise wait."
        self.put("logs/stakeholder/stage1.md", statement)
        record = dict(mode="A", minimum=.1, minimum_kind="relative", minimum_param="limit", statement=statement,
                      threshold="cutoff", value=5, action="Triage", above="Flag", below="wait", fallback="wait",
                      score_comparison="gt")
        d = dict(active_modes=["model"], ml_mode="A", status="ready", why="Predict", rejected="No simple rule",
                 ml_design=dict(metrics=dict(minimum_kind="relative", min_improvement_over_baseline=.1)),
                 model_decision=record)
        spec = self.put(self.home / "draft.json", d)
        self.cli("mode-check", "--stage1-draft", "--spec", spec)
        self.put("stage3/modes.json", d)
        self.assertEqual(modes.declaration(self.root), d)
        self.assertEqual(modes.governing(self.root, d)["model_decision"], record)
        for key in record.keys() - {"minimum_kind", "score_comparison"}:
            self.put("stage3/modes.json", dict(d, model_decision={k: v for k, v in record.items() if k != key}))
            with self.assertRaises(ValueError, msg=key):
                modes.declaration(self.root)
        for key, block in models.CONDITIONS.items():
            agreed = dict(d, model_decision={**record, key: True})
            self.put(spec, agreed)
            self.assertIn(key, self.cli("mode-check", "--stage1-draft", "--spec", spec, code=2))
            agreed["ml_design"] = dict(d["ml_design"], **{block: {**d["ml_design"].get(block, {}), key: True}})
            self.put(spec, agreed)
            self.cli("mode-check", "--stage1-draft", "--spec", spec)
            # A design may not tighten a condition the owner declined, or read a loose value as consent.
            for value in (False, "yes"):
                self.put(spec, dict(agreed, model_decision={**record, key: value}))
                self.assertIn(key, self.cli("mode-check", "--stage1-draft", "--spec", spec, code=2))
        record["minimum"] = .2
        self.put(spec, d)
        self.assertIn("Threshold", self.cli("mode-check", "--stage1-draft", "--spec", spec, code=2))
        self.assertFalse((self.root / "stage1/lock.json").exists())

    def test_draft_branches_before_lock(self):
        """A draft may not pass when its branch actions are missing from the Stage 1 decision."""
        spec = self.home / "draft.json"
        lines = dict(win="Win: expand", loss="Loss: hold", fallback="Fallback: hold")

        def check(d, framing, code=0):
            self.put("stage1/stage1_decision.md", "\n".join(["Consider waiting.", *framing]) + SIDE)
            self.put(spec, d)
            return self.cli("mode-check", "--stage1-draft", "--spec", spec, code=code)

        for active, block, names in (
                (["experiment"], dict(experiment=dict(mode="randomized")), ("win", "loss", "fallback")),
                (["tradeoffs"], dict(tradeoffs=dict(mode="net_benefit")), ("win", "fallback")),
                (["experiment", "tradeoffs"], {}, ("win", "loss", "fallback"))):
            branches = dict(win="expand", loss="hold", fallback="hold")
            d = dict(active_modes=active, ml_mode="None", decision_rule=dict(
                fallback="hold", branches={k: branches[k] for k in names}), **block)
            framing = [lines[k] for k in names]
            with self.subTest(active=active):
                check(d, framing)
                check(d, [f"Mode {k}: {branches[k]}" for k in names])
                for name in names:
                    self.assertIn("Stage 1 for " + name, check(d, [lines[k] for k in names if k != name], 2))
                self.assertIn("Stage 1 for win", check(d, [*framing, "Win: wait"], 2))
                shared = dict(d, decision_rule=dict(branches=dict.fromkeys(names, "hold")))
                self.assertIn("loss cannot", check(shared, framing, 2))
                for rule in (None, {}, dict(branches={}), dict(branches=dict(win="expand")),
                             dict(branches=dict(fallback="hold"))):
                    self.assertIn("decision_rule.branches", check(dict(d, decision_rule=rule), framing, 2))
        # Declining a recorded mode leaves nothing to lock.
        check(dict(active_modes=["normal"], ml_mode="None", experiment=dict(mode="none", reason="Allocation refused")), [])

    def test_draft_root_cause_branches(self):
        docs = (Path(__file__).parents[2] / "docs/harness_modes.md").read_text()
        body = re.search(r"`{3}text\n(Root cause mobile:.*?)\n`{3}", docs, re.S)[1]
        spec = self.put(self.home / "draft.json", re.search(r"`{3}json\n(.*?)\n`{3}", docs, re.S)[1])
        self.put("stage1/stage1_decision.md", "Consider waiting.\n" + body)
        self.cli("mode-check", "--stage1-draft", "--spec", spec)
        self.put("stage1/stage1_decision.md", "Consider waiting.\n" + body.replace("Root cause paid: hold\n", ""))
        self.assertIn("Stage 1: paid", self.cli("mode-check", "--stage1-draft", "--spec", spec, code=2))

    def test_locked_design_keeps_agreed_conditions(self):
        from unittest.mock import patch
        record = dict(minimum=0, require_every_group_improvement=True)
        d = dict(ml_mode="A", allowed_claim_types=[], ml_design=dict(metrics=dict(min_improvement_over_baseline=0)))
        with patch.object(ml, "design_checks"), self.assertRaisesRegex(ValueError, "require_every_group_improvement"):
            models.design(self.root, d, record)

    def test_side_metrics_before_locks(self):
        self.stakeholder(1)
        self.put("stage1/stage1_decision.md", "Consider waiting. Required field: id")
        self.assertIn("SIDE_METRIC", self.cli("mode-check", code=2))
        self.assertIn("SIDE_METRIC", str(self.gate(1, 1)))
        self.put("stage1/stage1_decision_v2.md", "Consider waiting. Required field: id\n- SIDE_METRIC cancellations")
        self.cli("mode-check")
        self.close(1)
        self.cli("catalog")
        self.put("stage2/stage2_question.md", "Wait?")
        self.stakeholder(2)
        self.assertIn("SIDE_METRIC", str(self.gate(2, 1)))
        self.put("stage2/stage2_question_v2.md", "Wait?\n* SIDE_METRIC diversions")
        self.gate(2)

    def test_side_metric_lines(self):
        for bullet in ("", "- ", "* ", "  - "):
            self.assertEqual(checks.side_metrics(bullet + "SIDE_METRIC On time rate"), {"on time rate"})
            self.assertEqual(checks.side_metrics(bullet + "SIDE_METRIC none"), set())
            for bad in ("SIDE_METRIC", "SIDE_METRIC: none", "SIDE_METRIC a, b", "SIDE_METRIC none\nSIDE_METRIC a"):
                with self.assertRaisesRegex(ValueError, "SIDE_METRIC", msg=bad):
                    checks.side_metrics(bullet + bad)

    def test_percent_and_decimal(self):
        self.stakeholder(1)
        notes = self.put("stage1/notes.md", "Use 0.950.")
        catalog.validate(self.root, 1)
        notes.write_text("Use 0.951.")
        with self.assertRaisesRegex(ValueError, "statistic"):
            catalog.validate(self.root, 1)

    def test_identity_before_gate(self):
        self.framing()
        self.assertIn("review identity", self.cli("gate", 2, code=1))
        self.cli("identity", "--stage", 2, "--builder-tool", "builder", "--builder-model", "example")
        self.cli("gate", 2)


class Practice(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = self.home = Path(tmp.name)
        for directory in ("stage1", "stage2", "input", "logs/stakeholder"):
            (self.root / directory).mkdir(parents=True)
        db = self.root / "input/data.sqlite"
        with closing(sqlite3.connect(db)) as conn, conn:
            conn.executescript("CREATE TABLE trips(id, duration); INSERT INTO trips VALUES (1,317.52),(2,NULL)")
        db.chmod(0o444)
        self.put("run_start.json", dict(inputs={"data.sqlite": lineage.sha256_file(db)}))
        self.put("input/brief.md", "Consider waiting.")
        self.put("stage1/stage1_decision.md", "Required field: duration")
        self.put("logs/stakeholder/stage1.md", "Agreed")
        self.put("stage2/stage2_question.md", "Check duration")
        self.put("stage2/stage2_catalog.json", catalog.catalog(self.root))
        self.data = dict(sources=[dict(source_id="data", schema_ref="catalog", dictionary_ref="dictionary",
                                      declared_keys=["id"])],
                         nodes=[dict(node_id="trip", source_id="data", table="trips", field="duration",
                                     meaning="Duration", unit="minutes", filter="Eligible trips")],
                         edges=[], terms=[dict(term_id="elapsed", node_refs=["trip"], proxy_status="direct")])
        self.put(lineage.FAMILY, self.data)

    put = SyntheticRun.put
    cli = SyntheticRun.cli

    def test_dry_run(self):
        out = self.practice()
        before = set(self.root.rglob("*"))
        self.cli("dry-run", "--verdict-out", out)
        self.assertEqual(set(self.root.rglob("*")) - before, {self.root / "timings.log"})
        verdict = read(out)
        self.assertEqual(verdict["result"], "REOPEN")
        self.assertEqual(verdict["feasibility"], [dict(term="duration", feasible="partly", defects=["field_incomplete"])])
        self.assertEqual(verdict["lineage"]["terms"][0]["term_id"], "elapsed")
        self.assertNotRegex(out.read_text(), r"\d|%|rows|count|mean|rate|estimate|snapshot")
        self.assertNotIn("317", json.dumps(dryrun.extract_verdict_only(dict(
            lineage=dict(ruling="yes", terms=[], count=317), result="PASS",
            terms=[dict(term="duration", feasible="yes", eligible_rows=["duration > 317"])]))))

    def practice(self):
        """Mark a synthetic copy and name a verdict path outside it."""
        self.put("run_start.json", dict(read(self.root / "run_start.json"), simulation_mode=True))
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        return Path(tmp.name) / "verdict.json"

    def test_dry_run_guards(self):
        out = self.practice()
        practice = read(self.root / "run_start.json")
        for live in ({k: v for k, v in practice.items() if k != "simulation_mode"}, dict(practice, simulation_mode=False)):
            self.put("run_start.json", live)
            self.assertIn("practice only", self.cli("dry-run", "--verdict-out", out, code=2))
        self.put("run_start.json", practice)
        (out.parent / "link").symlink_to(self.root)
        for inside in (self.root / "verdict.json", self.root / "stage2/verdict.json", out.parent / "link/verdict.json"):
            self.assertIn("outside the run", self.cli("dry-run", "--verdict-out", inside, code=2))
            self.assertFalse(inside.exists())
        self.assertFalse(out.exists())
        self.cli("dry-run", "--verdict-out", out)
        log = (self.root / "timings.log").read_text().splitlines()
        self.assertEqual([line.split()[0] for line in log], ["dry-run"] * 6)

    def test_dry_run_without_lineage(self):
        (self.root / lineage.FAMILY).unlink()
        out = self.practice()
        self.cli("dry-run", "--verdict-out", out)
        self.assertEqual(read(out)["lineage"], dict(ruling="not_applicable", terms=[]))
        verdict = dryrun.extract_verdict_only(dict(lineage={}, terms=[], result="PASS"))
        self.assertEqual((verdict["lineage"]["ruling"], verdict["result"]), ("not_applicable", "PASS"))

    def test_dry_run_reports_fanout(self):
        out = self.practice()
        db = self.root / "input/data.sqlite"
        db.chmod(0o644)
        with closing(sqlite3.connect(db)) as conn, conn:
            conn.executescript("CREATE TABLE legs(id, miles); INSERT INTO legs VALUES (1,5),(1,6); INSERT INTO trips VALUES (1,9)")
        db.chmod(0o444)
        self.put("run_start.json", dict(read(self.root / "run_start.json"), inputs={"data.sqlite": lineage.sha256_file(db)}))
        self.put("stage2/stage2_catalog.json", catalog.catalog(self.root))
        self.data["nodes"].append(dict(node_id="leg", source_id="data", table="legs", field="miles",
                                       meaning="Distance", unit="minutes"))
        self.data["edges"].append({"from": "trip", "to": "leg", "transformation": "identity", "join_keys": ["id"],
                                   "cardinality": "1:n", "effective_time": {}, "documented_basis": "shared ID"})
        self.put(lineage.FAMILY, self.data)
        self.cli("dry-run", "--verdict-out", out)
        self.assertIn("LINEAGE_M2M_JOIN", read(out)["lineage"]["terms"][0]["defects"])

    def test_every_lineage_code_is_shared(self):
        source = Path(lineage.__file__).read_text()
        emitted = set(re.findall(r'append\("(\w+)"\)', source)) & set(re.findall(r"\b(?:LINEAGE|field)_\w+", source))
        self.assertEqual(emitted, lineage.DEFECTS)
        self.assertIs(dryrun.GRAPH_CODES, lineage.DEFECTS)

    def test_supersede(self):
        self.put("stage2/lineage_v2.json", dict(self.data, terms=[]))
        self.put("stage2/lineage_v3.json", self.data)
        with self.assertRaises(ValueError):
            lineage.validate_prelock(self.root)
        self.cli("lineage", "--supersede", "lineage_v2.json", "--reason", "Missing terms")
        catalog.validate(self.root, 2)
        self.assertEqual(lineage.validate_prelock(self.root), self.data)

    def test_retired_leak(self):
        self.put("stage2/lineage_v2.json", {"notes": "Coverage was 83.6%"})
        self.cli("lineage", "--supersede", "lineage_v2.json", "--reason", "Wrong shape")
        self.put("stage2/lineage_v3.json", self.data)
        with self.assertRaisesRegex(ValueError, "statistic"):
            catalog.validate(self.root, 2)

    def test_first_explicit_acceptance(self):
        (self.root / lineage.FAMILY).unlink()
        self.put("stage2/lock.json", dict(locked_at_epoch_ns=1, by="stakeholder"))
        self.put("logs/stakeholder/stage2.md", "FEASIBILITY_ACCEPT duration field_incomplete")
        self.assertEqual(feasibility.compute(self.root, 2)[1], [])

    def test_conditions_stop_at_question_fields(self):
        schema = dict(tables={"trips": ["duration", "kind", "extra"]})
        terms = feasibility.plan(schema, "", "Across rows where kind = 'extra': duration")[3]
        self.assertEqual(set(terms), {"kind", "duration"})


class Boundaries(unittest.TestCase):
    def test_relative(self):
        for model, base, higher, expected in [(9, 10, False, True), (9.01, 10, False, False),
                                              (.77, .7, True, True), (-.9, -1, True, True),
                                              (1, 0, True, False), (0, 0, False, False)]:
            self.assertEqual(ml._beats(model, base, higher, .1, minimum_kind="relative"), expected)
        self.assertTrue(ml._beats(9.01, 10, False, .1))

    def test_cutoff(self):
        self.assertTrue(models.flagged(5, dict(value=5)))
        self.assertTrue(models.flagged(5, dict(value=5, score_comparison="ge")))
        strict = dict(value=5, score_comparison="gt")
        self.assertFalse(models.flagged(5, strict))
        self.assertTrue(models.flagged(5.001, strict))

    def test_groups(self):
        c = SimpleNamespace(md=dict(metrics=dict(primary="mae", higher_is_better=False)),
                            split=lambda: dict(group_column="city"), target=lambda: "y",
                            ids_in=lambda p: ["a", "b"] if p == "test" else ["train"],
                            frame=[dict(row_id=k, city=k, y="0") for k in ("a", "b", "train")],
                            predictions=[{"row_id": k, ".pred": "0", ".pred_baseline": "2"} for k in ("a", "b")])
        self.assertTrue(ml._every_group_improves(c))
        for score in ("2", "3"):
            c.predictions[1][".pred"] = score
            self.assertFalse(ml._every_group_improves(c))

    def test_interval(self):
        for enabled, lower, lift in [(True, 0., False), (True, -.01, False), (True, .01, True), (False, 0., True)]:
            u = dict(use="report_only", replicates=200, level=.9, require_lower_bound_gt_zero=enabled)
            c = SimpleNamespace(mode="A", md=dict(identification=dict(assumptions=[dict(id="stable")]),
                                uncertainty=u, metrics=dict(higher_is_better=False)), receipt_rel="test", dir="test",
                                missing=lambda *args: None, _sc=dict(model=1, base=2, probs=[]),
                                draws=[dict(replicate=str(i+1), improvement=str(lower if i < 100 else 2))
                                       for i in range(200)], uncertainty=dict(u, estimate=1, lower=lower, upper=2),
                                receipt=dict(claims_beats_baseline=True, lift_supported=lift, fallback_applied=not lift,
                                    disclosure="Interval checked", claim=dict(type="descriptive", statement="Estimate"),
                                    assumptions_status=[dict(id="stable", status="held", evidence="Checked")]))
            gate = Gate("practice", Path.cwd())
            ml.r_uncertainty(gate, c)
            ml.r_claim(gate, c)
            models.checked(gate)

    def test_confirmation_and_staleness(self):
        prompt = "Here's the decision: Wait. Do you confirm it?"
        self.assertTrue(advisor.final_confirmation(prompt, "Yes, lock it.", 1))
        self.assertTrue(advisor.unchanged("Yes, I confirm it.", "", "REAL"))
        self.assertFalse(advisor.unchanged("Yes, I confirm it, with changes.", "", "REAL"))
        tagged = "Yes, lock it. (SIMULATED_STAKEHOLDER_LOCK)"
        self.assertTrue(advisor.clean_lock(tagged, "", "SIMULATED"))
        self.assertFalse(advisor.clean_lock(tagged, "", "REAL"))

    def test_number_words(self):
        catalog.check_statistics("Two alternatives with a non-zero cutoff", set(), "", "", "rule", workflow=True)
        for words in ("one half", "two thirds", "zero rows", "non-zero counts"):
            with self.assertRaises(ValueError):
                catalog.check_statistics(words, set(), "", "", "rule", workflow=True)

    @unittest.skip("known-deferred: unrestricted number words can disclose counts and fractions")
    def test_unrestricted_numbers(self):
        catalog.check_statistics("two rows", set(), "", "", "rule", workflow=True)

    @unittest.skip("known-deferred: a qualified reply can change the rule and requires a fresh confirmation")
    def test_qualified_lock(self):
        self.assertTrue(advisor.final_confirmation("Here's the decision: Wait. Do you confirm it?",
                                                   "Yes, I confirm it, with changes.", 1))


class Walk(Current, unittest.TestCase):
    def test_documented_order(self):
        docs = (Path(__file__).parents[2] / "docs/multi_source_lineage.md").read_text()
        graph = json.loads(re.findall(r"`{3}json\n(.*?)\n`{3}", docs, re.S)[1])
        from gates.tests.test_v3_fragility import fixture
        self.root = self.home / "walk"
        sources = []
        for name, definition in (("flights", "schedule(station, departure_utc, wind_kt)"),
                                 ("weather", "hourly(station_id, hour_utc, wind_ms)")):
            path = self.home / (name + ".sqlite")
            with closing(sqlite3.connect(path)) as db, db:
                db.execute("CREATE TABLE " + definition)
                db.execute("INSERT INTO " + definition.split("(")[0] + " VALUES ('A', '2026-06-01T09:00:00', 1)")
            sources.extend(["--source", f"{name}={path}"])
        self.cli("init", "--case-id", "walk", "--brief", self.note, *sources)
        self.assertEqual(read(self.root / "run_start.json")["version_check"], "PASS")

        def close(stage):
            self.cli("identity", "--stage", stage, "--builder-tool", "builder", "--builder-model", "example")
            self.cli("gate", stage)
            self.cli("lock", stage, "--by", "parent" if stage == 3 else "stakeholder", "--approval", "Approved")
            self.assertIn("PASS", self.cli("verify", stage))

        self.put("stage1/stage1_decision.md", "Consider waiting. Required field: wind_kt\nSIDE_METRIC cancellations")
        self.cli("mode-check")
        self.stakeholder(1)
        close(1)
        self.cli("catalog")
        self.put("stage2/stage2_question.md", "Check wind_kt?\nSIDE_METRIC diversions")
        self.put(lineage.FAMILY, graph)
        self.cli("lineage")
        self.stakeholder(2)
        close(2)
        self.cli("feasibility")
        d = fixture()["declaration"]
        d["rule"]["branches"][0]["when"][0]["threshold"] = 95
        subjects = self.design_files()
        self.put("stage3/plausible_ranges.json", d)
        self.put("stage3/fixtures.json", {"fixtures": [dict(id="edge", inputs=[1],
                                                          expected=dict(rate=95, action="expand"))]})
        subjects.append(Path(self.cli("sensitivity").strip()))
        self.review(subjects)
        close(3)
        self.put("stage5/holds.json", dict(holds=[]))
        reason = "The trial has ended permanently."
        body = "Expand.\nCancellations: +2%\nDiversions: unchanged\nSecond source confirmed it.\n" + reason
        data = dict(no_holds_reason=reason)
        checks.finish_disclosures(self.root, body, data)
        for line, error in (("Cancellations: +2%", "cancellations"), ("Diversions: unchanged", "diversions"),
                            ("Second source confirmed it.", "second source"), (reason, "no_holds_reason")):
            with self.assertRaisesRegex(ValueError, error):
                checks.finish_disclosures(self.root, body.replace(line, ""), data)
        with self.assertRaisesRegex(ValueError, "no_holds_reason"):
            checks.finish_disclosures(self.root, body, {})
        self.put("stage5/holds_declaration.json", data)
        checks.finish_disclosures(self.root, body, {})
        (self.root / "stage5/holds_declaration.json").unlink()
        self.put("stage5/holds.json", dict(holds=[dict(status="active")]))
        checks.finish_disclosures(self.root, body, {})
        self.sweeps()

    def sweeps(self):
        from unittest.mock import patch
        from gates import fragility
        from gates.harness.files import ref
        expected = dict(baseline_action="expand", nearest_change_actions=["hold_steady"],
                        nearest_changes=[dict(change="-0.1", value="94.9")])
        with self.assertRaisesRegex(ValueError, "fragility_track_a"):
            fragility.check_independence(self.root)
        for key, lang, ext in (("a", "SQL", "sql"), ("b", "R", "R")):
            live = self.put(f"stage4/track_{key}_result.json", dict(rate=95, action="expand"))
            code = """WITH inputs AS (
              SELECT CAST(json_extract(:inputs,'$.rate') AS REAL) AS x,
                     json_extract(:design,'$.rule.branches[0].when[0].threshold') AS cutoff,
                     json_extract(:design,'$.ranges[0].step') AS step,
                     json_extract(:design,'$.rule.branches[0].action') AS high,
                     json_extract(:design,'$.rule.otherwise') AS low)
              SELECT json_object('baseline_action',CASE WHEN x >= cutoff THEN high ELSE low END,
              'nearest_change_actions',json_array(CASE WHEN x-step < cutoff THEN low ELSE high END),
              'nearest_changes',json_array(json_object('change',printf('%.1f',-step),
              'value',printf('%.1f',x-step)))) FROM inputs"""
            script = self.put(f"stage5/fragility_track_{key}.{ext}", code if key == "a" else "# synthetic R")
            record = dict(track=key.upper(), language=lang, inputs=dict(rate="95"), script=ref(self.root, script),
                          source=ref(self.root, live), results=expected)
            path = self.put(f"stage5/fragility_track_{key}.json", record)
        replay = fragility.replay_sweep
        with patch.object(fragility, "replay_sweep", side_effect=lambda root, script, *args:
                          expected if script.suffix == ".R" else replay(root, script, *args)):
            fragility.check_independence(self.root)
            for invalid in (read(live), dict(record, track="A"), dict(record, results=dict(expected, baseline_action="wait")),
                            dict(record, results=dict(expected, nearest_change_actions=[None]))):
                self.put(path, invalid)
                with self.assertRaisesRegex(ValueError, "fragility_track_b"):
                    fragility.check_independence(self.root)

    def test_missing_baseline_in_both_sweeps(self):
        from unittest.mock import patch
        from gates import fragility
        from gates.harness.files import ref
        from gates.tests.test_v3_fragility import fixture
        d = fixture()["declaration"]
        d["rule"]["branches"][0]["when"][0]["threshold"] = 95
        self.put("stage3/plausible_ranges.json", d)
        query = """SELECT json_object('baseline_action', NULL, 'nearest_change_actions', json_array(NULL),
                   'nearest_changes', json_array(NULL), 'reason', CASE json_type(:inputs, '$.rate')
                   WHEN 'text' THEN 'baseline_infeasible' WHEN 'null' THEN 'baseline_infeasible' ELSE 'input_missing' END)
                   WHERE json_valid(:design)"""
        replay = fragility.replay_sweep

        def save(key, live, inputs, reason):
            language, ext = ("SQL", "sql") if key == "a" else ("R", "R")
            source = self.put(f"stage4/track_{key}_result.json", live)
            script = self.put(f"stage5/fragility_track_{key}.{ext}", query if key == "a" else "# synthetic R")
            results = dict(baseline_action=None, nearest_change_actions=[None], nearest_changes=[None], reason=reason)
            self.put(f"stage5/fragility_track_{key}.json", dict(
                track=key.upper(), language=language, source=ref(self.root, source), script=ref(self.root, script),
                inputs=inputs, results=results))
            return results

        missing = dict(live=dict(other=1), inputs={}, reason="input_missing")
        blank = dict(live=dict(rate=None, action="expand"), inputs=dict(rate=None), reason="baseline_infeasible")
        impossible = dict(live=dict(rate=101.5, action="expand"), inputs=dict(rate="101.5"), reason="baseline_infeasible")
        for a, b in ((missing, missing), (blank, blank), (impossible, impossible), (missing, blank), (blank, missing)):
            save("a", **a)
            r = save("b", **b)
            with self.subTest(a=a["reason"], b=b["reason"]), patch.object(
                    fragility, "replay_sweep", side_effect=lambda root, script, *args:
                    r if script.suffix == ".R" else replay(root, script, *args)):
                if a is b:
                    fragility.check_independence(self.root)
                else:
                    with self.assertRaisesRegex(ValueError, "disagree on baseline, its reason"):
                        fragility.check_independence(self.root)
        # A record may not claim a different cause, and one missing track cannot match a measured one.
        save("a", **dict(missing, reason="baseline_infeasible"))
        with self.assertRaisesRegex(ValueError, "fragility_track_a"):
            fragility.check_independence(self.root)

    def track_sweeps(self, d, *live):
        """Save honest records for both tracks. Replays return what each record saved."""
        from unittest.mock import patch
        from gates import fragility
        from gates.harness.files import ref
        saved = {}
        for key, language, ext, data in (("a", "SQL", "sql", live[0]), ("b", "R", "R", live[-1])):
            source = self.put(f"stage4/track_{key}_result.json", data)
            script = self.put(f"stage5/fragility_track_{key}.{ext}", "synthetic " + key)
            inputs, results = fragility.sweep_results(d, fragility.evidence_values(source))
            saved[script.name] = results
            self.put(f"stage5/fragility_track_{key}.json", dict(
                track=key.upper(), language=language, source=ref(self.root, source), script=ref(self.root, script),
                inputs=inputs, results=results))
        stub = patch.object(fragility, "replay_sweep", side_effect=lambda root, script, *args: saved[script.name])
        stub.start()
        self.addCleanup(stub.stop)
        return [saved["fragility_track_a.sql"], saved["fragility_track_b.R"]]

    def test_only_a_straddled_bar_excuses_disagreement(self):
        self.check_disclosed_disagreement(modes.STRADDLE)

    def test_root_cause_attribution_disagreement_finishes_with_disclosure(self):
        self.check_disclosed_disagreement("attribution_disagreement")

    def check_disclosed_disagreement(self, allowed_reason):
        from unittest.mock import patch
        from gates import executive_brief, fragility
        from gates.tests.test_v3_fragility import fixture
        d = fixture()["declaration"]
        d["rule"]["branches"][0]["when"][0]["threshold"] = 95
        del d["rule"]["action_pointer"]
        self.put("stage3/plausible_ranges.json", d)
        self.put("stage3/stage3_design.md", "Rule")
        self.put("stage3/lock.json", dict(locked_at_epoch_ns=1, artifacts=[dict(path="stage3/plausible_ranges.json")]))
        self.put("stage4/lock.json", {})
        above, below, missing = dict(rate=95), dict(rate=94.9999999), dict(other=1)

        def fell(*reasons):
            return patch.object(modes, "fallback", return_value=dict(
                state="fallback", reasons=list(reasons), decision_action="wait"))

        def refused():
            with self.assertRaisesRegex(ValueError, "tracks disagree"):
                fragility.check_independence(self.root)

        for pair in ((missing, above), (above, missing), (above, below)):
            self.track_sweeps(d, *pair)
            refused()
            for reason in ("within_chance", "no_lift", "plan_locked_late", "model_fallback"):
                with self.subTest(pair=pair, reason=reason), fell(reason):
                    refused()
        for pair in ((missing, above), (above, missing)):  # A straddle needs a reading on both sides of the bar.
            self.track_sweeps(d, *pair)
            with fell(allowed_reason):
                refused()

        a, b = self.track_sweeps(d, above, below)
        self.assertEqual((a["baseline_action"], b["baseline_action"]), ("expand", "hold_steady"))
        with fell(allowed_reason):
            fragility.check_independence(self.root)
            report = fragility.report(self.root)
            self.assertEqual(report["reason"], "tracks_disagree")
            self.assertEqual({k: v["baseline_action"] for k, v in report["track_disagreement"].items()},
                             dict(track_a="expand", track_b="hold_steady"))
            fragility.write_current(self.root / "stage5/fragility.json", report)
            self.assertIn("sensitivity checks disagreed", " ".join(executive_brief.finish_limits(self.root / "stage5")))
            with self.assertRaisesRegex(ValueError, "FRAG_DISAGREEMENT_UNDISCLOSED"):
                fragility.check_finish(self.root, "Operational Action: wait", dict(decision_action="wait"))
            body = "Operational Action: wait\ntracks_disagree. Track A selects expand and Track B selects hold steady."
            fragility.check_finish(self.root, body, dict(decision_action="wait"))
            # A quiet range in one track cannot support robustness when the other track disagrees.
            with patch.object(fragility, "report", return_value=dict(report, overall="no_flip_in_range")), \
                    self.assertRaisesRegex(ValueError, "FRAG_UNSUPPORTED_CLAIM"):
                fragility.check_finish(self.root, body + "\nThe measured rule makes the decision robust in the tested range.",
                                       dict(decision_action="wait"))
            self.track_sweeps(d, above)
            self.assertNotIn("track_disagreement", fragility.report(self.root))
        # Without the straddle the report is unchanged, so earlier records still replay.
        self.track_sweeps(d, above, below)
        self.assertNotIn("track_disagreement", fragility.report(self.root))

    def test_rounding_keeps_one_baseline_everywhere(self):
        from gates import fragility
        from gates.tests.test_v3_fragility import fixture
        d = fixture()["declaration"]
        rule = d["rule"]
        rule["branches"][0]["when"][0]["threshold"] = 95
        rule["inputs"]["rate"]["ratio_of"] = ["n", "total"]
        rule["inputs"].update(n=dict(unit="count", pointer="/n"), total=dict(unit="count", pointer="/total"))
        d["ranges"] += [dict(id=k, kind="input", unit="count", lower_change=-5, upper_change=5, step=1, constraints=[],
                             basis="Late corrections", source_ref="Dictionary") for k in ("n", "total")]
        self.put("stage3/plausible_ranges.json", d)
        self.put("stage3/stage3_design.md", "Rule")
        self.put("stage3/lock.json", dict(locked_at_epoch_ns=1, artifacts=[dict(path="stage3/plausible_ranges.json")]))
        self.put("stage4/lock.json", {})
        # The exact share is 94.96%, below the bar. The saved 95% meets it.
        a, b = self.track_sweeps(d, dict(rate=95, n=9496, total=10000, action="expand"))
        report = fragility.report(self.root)
        self.assertEqual((report["baseline_action"], report["reason"]), ("expand", "rounding_changes_baseline"))
        self.assertEqual(a, b)
        self.assertEqual(a, dict(baseline_action=report["baseline_action"], reason=report["reason"],
                                 nearest_change_actions=[None]*3, nearest_changes=[None]*3))
        fragility.check_independence(self.root)
        fragility.write_current(self.root / "stage5/fragility.json", report)
        fragility.check_finish(self.root, "Operational Action: expand", dict(decision_action="expand"))
        with self.assertRaisesRegex(ValueError, "locked action"):
            fragility.check_finish(self.root, "Operational Action: hold steady", dict(decision_action="hold_steady"))
        # A null baseline contradicts the report.
        path = self.root / "stage5/fragility_track_a.json"
        record = read(path)
        record["results"]["baseline_action"] = None
        self.put("stage5/fragility_track_a.json", record)
        with self.assertRaisesRegex(ValueError, "fragility_track_a"):
            fragility.check_independence(self.root)

    def test_mode_fallback_overrides_the_measured_rule(self):
        from unittest.mock import patch
        from gates import fragility
        from gates.tests.test_v3_fragility import fixture
        data = fixture()
        d = data["declaration"]
        d["rule"]["branches"][0]["when"][0]["threshold"] = 95
        action = "keep current policy and watch"
        self.put("stage3/plausible_ranges.json", d)
        self.put("stage3/stage3_design.md", "Rule")
        self.put("stage3/lock.json", dict(locked_at_epoch_ns=1, artifacts=[dict(path="stage3/plausible_ranges.json")]))
        for t in "ab":
            self.put(f"stage4/track_{t}_result.json", dict(rate=95.1, action="expand"))
        self.put("stage4/lock.json", {})
        fallback = dict(state="unexplained", reasons=["within_chance"], decision_action=action)
        body = "Operational Action: " + action + "\nwithin_chance"

        def finish(body, **submission):
            fragility.check_finish(self.root, body, submission)

        with patch.object(modes, "fallback", return_value=fallback):
            report = fragility.report(self.root)
            fragility.write_current(self.root / "stage5/fragility.json", report)
            self.assertEqual(report["baseline_action"], "expand")
            self.assertEqual(report["overall"], "flip_found")
            self.assertIn("measured rule only", report["mode_fallback"]["scope"])
            finish(body, decision_action=action)
            with self.assertRaisesRegex(ValueError, "verified mode fallback"):
                finish(body, decision_action="expand")
            with patch.object(fragility, "report", return_value=dict(report, overall="no_flip_in_range")), \
                    self.assertRaisesRegex(ValueError, "RECORD_STALE\nFRAG_UNSUPPORTED_CLAIM .*measured rule"):
                finish(body + "\nThe decision is robust in the tested range.", decision_action=action)
            fragility.check_claims("The measured rule is robust in the tested range.", "no_flip_in_range",
                                   measured_only=True)
        # The same evidence without a verified fallback must follow the measured rule.
        report = fragility.report(self.root)
        self.assertNotIn("mode_fallback", report)
        fragility.write_current(self.root / "stage5/fragility.json", report)
        finish("Operational Action: expand", decision_action="expand")
        with self.assertRaisesRegex(ValueError, "locked action"):
            finish(body, decision_action=action)

    def test_which_outcomes_are_fallbacks(self):
        from unittest.mock import patch
        def verdict(active, state):
            state = dict(dict(action="wait"), **state)
            with patch.object(modes, "declaration", return_value=dict(active_modes=active, root_cause=dict(
                    mode="decompose") if active == ["root_cause"] else {})), patch.object(modes, "outcome", return_value=state):
                return modes.fallback(self.root)
        fell = dict(state="fallback", reasons=["no_lift"])
        for reason in ("within_chance", "plan_locked_late", "attribution_disagreement"):
            row = dict(mode="root_cause", state="unexplained", reasons=[reason])
            self.assertEqual(verdict(["root_cause"], row), dict(state="unexplained", reasons=[reason], decision_action="wait"))
        self.assertIsNone(verdict(["root_cause"], dict(state="mobile", reasons=[])))
        for name in ("model", "experiment", "tradeoffs"):
            self.assertTrue(verdict([name], dict(state="fallback", **{name: fell})))
        self.assertIsNone(verdict(["model"], dict(state="verified", model=dict(state="verified", reasons=[]))))
        self.assertIsNone(verdict(["experiment"], dict(state="loss", experiment=dict(state="loss", reasons=[]))))
        # Mode B is supplementary, so its own doubts never release the ordinary rule.
        weak = dict(state="supplementary", reasons=["no_lift"])
        self.assertIsNone(verdict(["model"], dict(state="supplementary", model=weak)))
        self.assertIsNone(verdict(["model", "tradeoffs"], dict(
            state="expand", model=weak, tradeoffs=dict(state="expand", reasons=[]))))
        self.assertTrue(verdict(["experiment", "tradeoffs"], dict(
            state="loss", experiment=dict(state="loss", reasons=[]),
            tradeoffs=dict(state="loss", reasons=["experiment_not_won"]))))
        self.assertIsNone(modes.fallback(self.root))
        # A valuation reports only that its model or trial failed, so the straddle underneath is named.
        split = dict(state="fallback", reasons=[modes.STRADDLE])
        self.assertEqual(verdict(["model"], dict(state="fallback", model=split))["reasons"], [modes.STRADDLE])
        for name, reason in (("model", "model_fallback"), ("experiment", "experiment_not_won")):
            for part, extra in ((split, [modes.STRADDLE]), (fell, [])):
                self.assertEqual(verdict([name, "tradeoffs"], {
                    "state": "fallback", name: part, "tradeoffs": dict(state="fallback", reasons=[reason])})["reasons"],
                                 [reason, *extra])

    def test_brief_explains_every_root_cause_code(self):
        from unittest.mock import patch
        from gates import root_cause as rc
        source = Path(rc.__file__).read_text()
        source = source[source.index("def evaluate("):source.index("def timing(")]
        codes = set(re.findall(r'"([a-z]+(?:_[a-z]+)+)"', source)) & {
            *re.findall(r'append\("(\w+)"\)', source), "no_candidate_supported", "no_contributor"}
        self.assertIn("within_chance", codes)
        self.put("stage3/root_cause_plan.json", dict(explanations=[]))
        state = dict(state="unexplained", leading=None, action=rc.WATCH, flags=[],
                     reasons=sorted(codes | {"attribution_disagreement"}))
        with patch.object(modes, "declaration", return_value=dict(active_modes=["root_cause"], root_cause=dict(
                mode="decompose"))), patch.object(modes, "outcome", return_value=state):
            action, text = modes.brief(self.root)
        self.assertEqual(action, rc.WATCH)
        self.assertIn("ordinary variation", text)

    def test_critique_templates_name_every_subject(self):
        from gates import review_identity
        for name in ("stage5_conclusion.md", "stage5_submission.json", "fragility.json", "holds.json",
                     "post_hoc_ranges.json", "holds_declaration.json", "fragility_track_a.json", "fragility_track_a.sql",
                     "fragility_track_b.json", "fragility_track_b.R"):
            self.put("stage5/" + name, "x")
        docs = Path(__file__).parents[2] / "docs"
        template = (docs / "orchestration_templates.md").read_text().split("## Template 2")[1].split("## Template 3")[0]
        listed = (docs / "hardened_harness.md").read_text()
        listed = listed[listed.index("Stage 5 covers"):].split("\n")[0]
        for path in review_identity.subjects(self.root, 5):
            self.assertIn(f"\n{path.name}: <sha256", template)
            self.assertIn(path.name, listed)

    def test_root_cause_template(self):
        from gates import root_cause as rc
        docs = (Path(__file__).parents[2] / "docs/harness_modes.md").read_text()
        body = re.search(r"`{3}text\n(Root cause mobile:.*?)\n`{3}", docs, re.S)[1]
        decision, plan = map(json.loads, re.findall(r"`{3}json\n(.*?)\n`{3}", docs, re.S)[:2])
        rc.chance_design(body, rc.validate_plan(decision, plan), decision["decision_rule"])
        self.put("stage1/stage1_decision.md", "Consider waiting. Required field: id\n" + body)
        self.cli("mode-check")
        self.stakeholder(1)
        self.gate(1)

    def test_sensitivity_follows_its_inputs(self):
        docs = (Path(__file__).parents[2] / "docs/harness_modes.md").read_text()
        example = docs.split("## Worked example")[1].split("### Stage 4")[0]
        run = example.index('harness sensitivity "$run"')
        names = ("plausible_ranges.json", "fixtures.json", "adversarial.json")
        for name in names:
            self.assertLess(example.index("stage3/" + name), run, name)
        self.assertLess(run, example.index("harness identity"))
        from gates.tests.test_v3_fragility import fixture
        d = fixture()["declaration"]
        d["rule"]["branches"][0]["when"][0]["threshold"] = 95
        for name, data, missing in zip(names, (d, dict(edge=dict(rate=95, action="expand")), dict(
                schema_version=1, status="not_applicable", reason="No comparison.")), ("ADV_MISSING", "ADV_MISSING", None)):
            self.put("stage3/" + name, data)
            report = self.cli("sensitivity", code=2 if missing else 0)
            if missing:
                self.assertIn(missing, report)

    def test_ranges_required(self):
        from gates import fragility
        from gates.tests.test_v3_fragility import fixture
        d = fixture()["declaration"]
        d["rule"]["branches"][0]["when"][0]["threshold"] = 95
        d["rule"]["inputs"]["other"] = dict(pointer="/other", unit="count")
        for bad, message in ((fragility.DEFAULT, "declared"), (d, "other")):
            self.put("stage3/plausible_ranges.json", bad)
            with self.assertRaisesRegex(ValueError, message):
                fragility.declaration(self.root)

    def test_scanner_parity_and_history(self):
        from gates.harness.files import latest, next_path
        self.stakeholder(1)
        for i, phrase in enumerate(("rc24.1 FM-15 S2-6 H1 G2F v3.1.0", "42 rows", "0.374")):
            p = self.put(next_path(self.root / "stage1/notes.md"), phrase)
            if i:
                with self.assertRaisesRegex(ValueError, "statistic"):
                    catalog.validate(self.root, 1)
                self.assertIn("statistic", str(self.gate(1, 1)))
            else:
                catalog.validate(self.root, 1)
                self.gate(1)
            self.cli("supersede", "--stage", 1, "--file", p.name, "--reason", "Stale wording")
        self.assertEqual(p.name, "notes_v3.md")
        from gates.harness import evidence
        evidence.history(self.root)
        self.put("stage1/notes_v4.md", "Current")
        self.assertEqual(latest(self.root / "stage1", "notes.md").read_text(), "Current")
        with self.assertRaisesRegex(ValueError, "statistic"):
            catalog.validate(self.root, 1)


class Populations(Current, unittest.TestCase):
    """Three sources with fields that are blank by design, taken through the Stage 2 lock.

    Stations share no key with flights, so they reach them only through the weather readings."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.root = self.home / "run"
        self.note = self.put(self.home / "brief", "Consider waiting.")

    def build(self, *, wind=lambda report: 5):
        flights, hourly = [], []
        for day in ("2026-06-01", "2026-06-02", "2026-06-03", "2026-06-04"):
            for seq in range(10):
                home = seq < 4  # Two departures share each hour. Other airports have no local hour.
                cancelled = seq in (0, 5)
                late = None if cancelled else int(seq in (1, 6, 7))
                flights.append((f"{day}-{seq}", day, "ORD" if home else "LGA", 9 + seq // 2 if home else None,
                                int(cancelled), "A" if cancelled else None, late, 20 if late else None))
            # Most reports have no weather to describe, so their sky code is blank by design.
            hourly.extend(("KORD", "ORD", day, hour, report, wind(report), "RA" if (hour, report) == (9, "a") else None)
                          for hour in (9, 10) for report in "abc")
        sources = []
        for name, table, rows, view in (
                ("flights", "flights(flight_id, day, origin, hour_key, cancelled, cancel_code, late, delay_min)", flights,
                 "CREATE VIEW departures AS SELECT * FROM flights WHERE origin = 'ORD'"),
                ("weather", "hourly(station, airport, day, hour, report, wind, sky)", hourly, ""),
                ("stations", "stations(station, elevation)", [("KORD", 672), ("KLGA", 21)], "")):
            path = self.home / (name + ".sqlite")
            with closing(sqlite3.connect(path)) as db, db:
                db.execute("CREATE TABLE " + table)
                db.executemany(f"INSERT INTO {table.split('(')[0]} VALUES ({','.join('?' * len(rows[0]))})", rows)
                db.execute(view)
            sources.extend(["--source", f"{name}={path}"])
        self.cli("init", "--case-id", "blanks", "--brief", self.note, *sources)

        def close(stage):
            self.stakeholder(stage)
            self.cli("identity", "--stage", stage, "--builder-tool", "builder", "--builder-model", "example")
            self.cli("gate", stage)
            self.cli("lock", stage, "--by", "stakeholder", "--approval", "Approved")

        self.put("stage1/stage1_decision.md",
                 "Consider waiting. Required fields: departures.hour_key, hourly.wind, stations.elevation" + SIDE)
        close(1)
        self.cli("catalog")
        self.put("stage2/stage2_question.md", """Which departures run late?
- Across all rows: `flight_id`, `day`, `origin`, `cancelled`, `station`, `airport`, `hour`, `report`, `wind`, `sky`, `elevation`
- Across rows where `cancelled` = 1: `cancel_code`
- Across rows where `cancelled` = 0: `late`
- Across rows where `cancelled` = 0 and `late` = 1: `delay_min`""" + SIDE)
        record = ["station", "day", "hour", "report"]
        nodes = [("cancelled", "flights", "flights", "cancelled", "indicator"),
                 ("cancel_code", "flights", "flights", "cancel_code", "code"),
                 ("late", "flights", "flights", "late", "indicator"),
                 ("delay", "flights", "flights", "delay_min", "minutes"),
                 ("origin", "flights", "departures", "origin", "airport code"),
                 ("local_hour", "flights", "departures", "hour_key", "clock hour"),
                 ("airport", "weather", "hourly", "airport", "airport code"),
                 ("reporter", "weather", "hourly", "station", "station code"),
                 ("wind", "weather", "hourly", "wind", "knots"),
                 ("sky", "weather", "hourly", "sky", "code"),
                 ("station", "stations", "stations", "station", "station code"),
                 ("elevation", "stations", "stations", "elevation", "feet")]
        edges = [("cancel_code", "cancelled", ["flight_id"], "1:1"), ("delay", "late", ["flight_id"], "1:1"),
                 ("local_hour", "origin", ["flight_id"], "1:1"), ("wind", "reporter", record, "1:1"),
                 ("sky", "reporter", record, "1:1"),
                 ("airport", "reporter", record, "1:1"), ("elevation", "station", ["station"], "1:1"),
                 ("airport", "origin", dict(airport="origin", day="day", hour="hour_key"), "n:n"),
                 ("reporter", "station", ["station"], "n:1")]
        self.put(lineage.FAMILY, dict(
            sources=[dict(source_id=name, schema_ref="stage2_catalog.json", dictionary_ref="dictionary",
                          declared_keys=keys, **clock) for name, keys, clock in (
                ("flights", ["flight_id"], dict(time_basis="day")), ("weather", record, dict(time_basis="day")),
                ("stations", ["station"], {}))],
            nodes=[dict(node_id=n, source_id=s, table=t, field=f, unit=u, meaning="Documented field",
                        **(dict(blank_means="No weather to describe", reported_with="wind") if n == "sky" else {}))
                   for n, s, t, f, u in nodes],
            edges=[{"from": a, "to": b, "join_keys": keys, "cardinality": card, "effective_time": {},
                    "transformation": "Match stored keys", "documented_basis": "dictionary"} for a, b, keys, card in edges],
            terms=[dict(term_id=name, node_refs=refs, proxy_status="direct") for name, refs in (
                ("cancellation", ["cancelled", "cancel_code"]), ("delay", ["late", "delay"]),
                ("weather_match", ["wind", "sky", "airport", "origin", "local_hour"]), ("station_height", ["elevation", "origin"]))]))
        self.cli("lineage")
        close(2)

    def test_structural_blanks_pass_and_replay(self):
        from unittest.mock import patch
        from gates.harness import evidence
        self.build()
        graph = read(self.root / lineage.FAMILY)
        self.assertEqual([s["source_id"] for s in graph["sources"]], ["flights", "weather", "stations"])
        # One term needs only stations and flights, and no edge joins those two. Its path must run through weather.
        owner = {n["node_id"]: n["source_id"] for n in graph["nodes"]}
        ends = {"flights", "stations"}
        self.assertIn(ends, [{owner[n] for n in term["node_refs"]} for term in graph["terms"]])
        self.assertNotIn(ends, [{owner[e["from"]], owner[e["to"]]} for e in graph["edges"]])
        report = json.loads(self.cli("lineage", "--post-lock"))
        self.assertEqual((report["ruling"], report["defects"], len(report["edges"])), ("yes", [], 9))
        self.assertEqual(self.cli("feasibility"), "[]\n")
        record = read(self.root / "gates/feasibility/stage2.json")
        self.assertEqual((record["result"], record["lineage"]), ("PASS", report))
        self.assertIn(dict(term="sky", feasible="yes", failure_type=None, blanks_reported_with=["wind"]), record["terms"])

        def contents():
            return {(p, p.stat().st_mode, p.stat().st_mtime_ns, p.is_file() and lineage.sha256_file(p))
                    for p in self.root.rglob("*")}
        before = contents()
        # An old run was gated by other runner files, and replay never saves a receipt or lock.
        with patch.object(evidence, "runner_files", side_effect=AssertionError), \
                patch.object(evidence, "save", side_effect=AssertionError), \
                patch.object(feasibility, "save", side_effect=AssertionError):
            shown = self.cli("replay")
        self.assertEqual(len(re.findall(r"(?m)^[12] .* PASS +-$", shown)), 8, shown)
        self.assertIn("Original run unchanged", shown)
        self.assertEqual(contents(), before)
        # Replay judges the copy against the lock, so a later draft cannot pass.
        self.put("stage2/lineage_v2.json", (self.root / lineage.FAMILY).read_text())
        self.assertRegex(self.cli("replay", code=1), r"2 +recorded lock +FAIL")

    def test_replay_needs_the_latest_receipt(self):
        from unittest.mock import patch
        from gates.harness import evidence
        self.build()
        with patch.object(evidence, "stage_checks", side_effect=ValueError("late failure")):
            self.cli("gate", 2, code=1)  # The inputs are unchanged, so only the receipt is new.
        shown = self.cli("replay", code=1)
        self.assertRegex(shown, r"(?m)^1 +recorded lock +PASS")
        self.assertIn("FAIL stage 2 recorded lock: stage 2 needs a current locked PASS", shown)

    def test_replay_checks_attempts_and_receipt_history(self):
        self.build()
        self.put("stage3/stage3_design.md", "Draft")
        self.cli("gate", 3, code=1)  # A failed later gate is part of an intact history.
        self.cli("replay")
        whole, name = self.root, read(self.root / "gates/stage2_gate.json")["attempt_id"] + ".json"

        def rewrite(path, **changes):
            path.chmod(0o644)
            self.put(path, dict(read(path), **changes)).chmod(0o444)

        def forge(**changes):
            """Change the Stage 2 receipt, then make its attempt, lock and registry agree with it."""
            receipt, lock = self.root / "gates/stage2_gate.json", self.root / "stage2/lock.json"
            rewrite(receipt, **changes)
            digest = lineage.sha256_file(receipt)
            rewrite(self.root / "gates/attempts" / name, receipt_sha256=digest)
            rewrite(lock, receipt=dict(read(lock)["receipt"], sha256=digest))
            rewrite(self.root / "gates/stage2_lock.json", sha256=lineage.sha256_file(lock))

        for i, (tamper, message) in enumerate((
                (lambda: (self.root / "gates/attempts" / name).unlink(), "No such file.*" + name),
                (lambda: rewrite(self.root / "gates/attempts" / name, result="FAIL"), "attempt mismatch"),
                (lambda: self.put("gates/attempts/stage2-extra.json", "{}"), "orphaned attempt"),
                (lambda: forge(supersedes=dict(path="gates/stage2_gate.json", sha256="0" * 64)), "broken chain"),
                (lambda: forge(runner_files=[]), "unverified runner"),  # Not the files recorded at the run's start.
                (lambda: self.put("stage3/stage3_design.md", "Edited"), "in-place overwrite: stage3/stage3_design.md"))):
            with self.subTest(message):
                self.root = Path(shutil.copytree(whole, self.home / f"tampered{i}"))
                tamper()
                self.assertRegex(self.cli("replay", code=1), "FAIL stage 2 recorded lock: .*" + message)

    def test_replay_copy_holds_no_links_or_sealed_names(self):
        from unittest.mock import patch
        from gates.harness import replay
        self.build()
        whole, outside = self.root, self.home / "outside"
        outside.mkdir()
        (outside / "file").touch()

        def link(name, target):
            path = self.root / name
            if path.exists():
                path.rename(self.home / f"moved_{self.root.name}")
            path.symlink_to(target)

        # Skip the first check of the original, as if each name appeared just after it.
        with patch.object(replay, "fingerprint", return_value="same"), \
                patch.object(replay, "evaluate", side_effect=AssertionError):
            for i, (plant, message) in enumerate((
                    (lambda: link("logs/note", outside / "file"), "symlink in run: logs/note"),
                    (lambda: link("logs/folder", outside), "symlink in run: logs/folder"),
                    (lambda: link("timings.log", outside / "file"), "symlink in run: timings.log"),
                    (lambda: link("stage3", outside), "symlink in run: stage3"),
                    (lambda: (self.root / "logs/SEALED_notes").mkdir(), "refuses any path"))):
                with self.subTest(message):
                    self.root = Path(shutil.copytree(whole, self.home / f"planted{i}"))
                    plant()
                    self.assertIn(message, self.cli("replay", code=2))

    def test_replay_refuses_sealed_paths(self):
        from unittest.mock import patch
        from gates.harness import replay
        (self.home / "Sealed/run").mkdir(parents=True)
        (self.home / "alias").symlink_to(self.home / "Sealed/run")
        (self.home / "inner/logs/SEALED_notes").mkdir(parents=True)
        with patch.object(replay, "sha256_file", side_effect=AssertionError):
            for path in ("Sealed/run", "missing_sealed", "alias", "inner"):
                self.root = self.home / path
                self.assertIn("refuses any path", self.cli("replay", code=2), path)
            # A path that names it as typed is refused before anything resolves it.
            with patch.object(Path, "resolve", side_effect=AssertionError), \
                    patch.object(replay.os.path, "realpath", side_effect=AssertionError):
                for path in ("Sealed/run", "missing_sealed"):
                    self.root = self.home / path
                    self.assertIn("refuses any path", self.cli("replay", code=2), path)

    def test_majority_missing_field_still_reopens(self):
        self.build(wind=lambda report: 5 if report == "a" else None)
        report = json.loads(self.cli("lineage", "--post-lock", code=1))
        lost = ["LINEAGE_MISSINGNESS", "field_majority_missing"]  # Both terms whose path includes the readings.
        self.assertEqual({row["term_id"]: row["defects"] for row in report["terms"]}, dict(
            cancellation=[], delay=[], weather_match=lost, station_height=lost))
        reopen = json.loads(self.cli("feasibility", code=1))
        for term in ("hourly.wind", "sky"):  # A lost wind reading no longer vouches for a blank sky code.
            self.assertIn(dict(term=term, failure_type="field_majority_missing"), reopen)
        self.assertEqual(read(self.root / "gates/feasibility/stage2.json")["result"], "REOPEN")
        self.assertRegex(self.cli("replay", code=1), r"2 +feasibility +REOPEN +LINEAGE_MISSINGNESS, field_majority_missing")


class Policy(unittest.TestCase):
    def test_chance_and_size(self):
        from gates import root_cause as rc
        from gates.tests.test_v3_root_cause import plan
        body = ("Chance test: interval excludes zero\nMinimum meaningful change: contribution threshold\n"
                "Root cause unexplained: keep current policy and watch")
        p = dict(plan(), chance_test="bucket_jackknife_95", minimum_meaningful_change=.02)
        decision = dict(fallback=rc.WATCH, branches=dict(unexplained=rc.WATCH))
        rc.chance_design(body, p, decision)
        for key in ("chance_test", "minimum_meaningful_change"):
            with self.assertRaises(ValueError):
                rc.chance_design(body, {k: v for k, v in p.items() if k != key}, decision)
        for line in body.splitlines():
            with self.assertRaises(ValueError):
                rc.chance_design(body.replace(line, ""), p, decision)
        base = dict(n=100, d=100, minimum=10, unknown=0, volume=10, variance=0)
        for n, variance, reason in [(99, 0, "change_not_confirmed"), (90, .1, "within_chance"),
                                    (90, None, "within_chance"), (98, 0, "no_contributor")]:
            state = rc.evaluate(p, dict(baseline=base, comparison=dict(base, n=n, variance=variance)), {}, True, False)
            self.assertIn(reason, state["reasons"])
            self.assertEqual(decision["branches"][state["state"]], rc.WATCH)
        self.assertFalse(ml._beats(1, 1, True, 0))
        self.assertTrue(ml._beats(.7, .6, True, .1))
        self.assertFalse(ml._beats(.69, .6, True, .1))

    def test_scanner_table(self):
        for phrase, allowed, leak, numeric in (
                *((key, set(), False, False) for key in ("rc24.1", "FM-15", "G2F", "S2-6", "H1", "v3.1.0",
                                                           "Yes, lock it.", "which mode a rider prefers",
                                                           "Their preferred mode\nA rider may switch")),
                # A longer number behind the same letters can carry a reading.
                *((key, set(), True, False) for key in ("rc38.412", "rc172112", "h374", "G374", "v384.12.0")),
                ("FM-374", set(), True, True), ("S38-4", set(), True, True),
                ("2026-01-01", {"2026-01-01"}, False, True), ("10%", {"10%"}, False, True),
                ("0.10", {"10%"}, False, True), ("two rows", set(), True, True),
                ("42 rows", {"42"}, True, True), ("0.374", set(), True, True)):
            with self.subTest(phrase=phrase):
                checks.business_rule(phrase)
                self.assertEqual(bool(advisor.numbers(phrase)), numeric)
                try:
                    catalog.check_statistics(phrase, allowed, "", "", "practice", workflow=True)
                except ValueError:
                    self.assertTrue(leak)
                else:
                    self.assertFalse(leak)

    def test_majority(self):
        with closing(sqlite3.connect(":memory:")) as db:
            db.executescript("CREATE TABLE t(period,x); INSERT INTO t VALUES ('a',1),('a',2),('b',3),('b',NULL)")
            def defect():
                return feasibility.assess(db, dict(tables=dict(t=["period", "x"])), "Required field: x",
                                          "", majority=True)[0]["failure_type"]
            self.assertEqual(defect(), "field_incomplete")
            db.execute("INSERT INTO t VALUES ('b',NULL)")
            self.assertEqual(defect(), "field_majority_missing")
            db.execute("UPDATE t SET period='a', x=NULL")
            self.assertEqual(defect(), "field_majority_missing")

    def test_reading_times_are_not_periods(self):
        def defect(column, rows):
            with closing(sqlite3.connect(":memory:")) as db:
                db.execute(f"CREATE TABLE t({column}, x)")
                db.executemany("INSERT INTO t VALUES (?, ?)", rows)
                found, = feasibility.assess(db, dict(tables=dict(t=[column, "x"])), "Required field: x", "", majority=True)
                self.assertEqual(feasibility.majority_missing(db, "t", "x", column), found["failure_type"] == MAJORITY)
                return found["failure_type"]
        MAJORITY = "field_majority_missing"
        sparse = [(f"2026-06-{day:02}T09:00:00", None if day == 9 else 1) for day in range(1, 31)]
        for column in ("timestamp", "observed_at", "reading_time", "flight_date", "period"):
            self.assertIsNone(defect(column, sparse), column)
        # A row without a period must not become a period of its own.
        months = [(month, 1) for month in ("jan", "feb") for _ in range(20)]
        self.assertIsNone(defect("month", months + [(None, None), ("NA", None), (" ", None)]))
        gap = [("mar", None), ("mar", None), ("mar", 1)]
        for column in ("month", "season", "quarter", "bucket", "fiscal_period"):
            self.assertEqual(defect(column, months + gap), MAJORITY, column)

    def test_declared_time_basis(self):
        """A lineage clock is a period only when its values repeat."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "input").mkdir()
            db = root / "input/data.sqlite"
            with closing(sqlite3.connect(db)) as conn, conn:
                conn.executescript("CREATE TABLE unique_times(observed_at, x); CREATE TABLE panel(observed_at, x)")
                conn.executemany("INSERT INTO unique_times VALUES (?, ?)",
                                 [(f"2026-06-{d:02}", None if d == 9 else 1) for d in range(1, 31)])
                conn.executemany("INSERT INTO panel VALUES (?, ?)",
                                 [(f"2026-06-{d:02}", None if d == 9 else 1) for d in range(1, 31) for _ in range(3)])
            start = dict(inputs={"data.sqlite": lineage.sha256_file(db)}, workflow_version="v3.1.0")
            (root / "run_start.json").write_text(json.dumps(start))
            for table, majority in (("unique_times", False), ("panel", True)):
                data = dict(sources=[dict(source_id="data", time_basis="observed_at")], edges=[],
                            nodes=[dict(node_id="x", source_id="data", table=table, field="x", unit="minutes")],
                            terms=[dict(term_id="x", node_refs=["x"])])
                report = lineage._assess(root, data, lineage.approved_snapshots(root), catalog.catalog(root))
                self.assertEqual("field_majority_missing" in report["defects"], majority, table)


class Archive(unittest.TestCase):
    setUp, put, cli, practice = Practice.setUp, Practice.put, Practice.cli, Practice.practice

    def supersede(self, stage, name, code=0):
        return self.cli("supersede", "--stage", stage, "--file", name, "--reason", "Stale wording", code=code)

    def scan(self, stage):
        """Gates scan through the parameter-aware view. Drafting tools scan the plain root."""
        for root in (self.root, checks.catalog_root(self.root, stage)):
            catalog.validate(root, stage)

    def test_archived_decision_keeps_its_stated_values(self):
        self.put("stage1/stage1_decision.md", "Stop above 10%.\nPARAM limit 10%")
        self.put("logs/stakeholder/stage1.md", "[STAKEHOLDER] Use 10 percent.")
        self.put("logs/stakeholder/stage1_v2.md", "[STAKEHOLDER] Make it stricter.\nPARAM limit 5%")
        self.put("stage1/stage1_decision_v2.md", "Required field: duration\nPARAM limit 5%")
        self.supersede(1, "stage1_decision.md")
        self.scan(2)
        # An archived value never authorizes current text.
        notes = self.put("stage1/notes.md", "Stop above 10%.")
        with self.assertRaisesRegex(ValueError, "notes.md: possible live statistic"):
            self.scan(1)
        notes.unlink()

    def test_archived_values_need_a_record(self):
        self.put("logs/stakeholder/stage1.md", "[STAKEHOLDER] Use 38 days and 12%.")
        self.put("stage1/notes_v2.md", "Current")
        # Never stated, stated in another unit, or named as a result.
        for line in ("PARAM limit 38.4%", "PARAM limit 38%", "PARAM observed_rate 12%"):
            with self.subTest(line), tempfile.TemporaryDirectory() as tmp:
                original = self.root
                self.root = Path(shutil.copytree(original, Path(tmp) / "run"))
                self.put("stage1/notes.md", line)
                self.supersede(1, "notes.md")
                with self.assertRaisesRegex(ValueError, "notes.md: possible live statistic"):
                    catalog.validate(self.root, 1)
                self.root = original

    def test_archived_ranges_scan_text_only(self):
        from gates.tests.test_v3_fragility import fixture
        (self.root / "stage3").mkdir()
        brief = self.root / "input/brief.md"
        brief.write_text("Consider waiting. Require 80%.")
        d = fixture()["declaration"]
        body = json.dumps(d)
        self.put("stage3/adversarial.json", dict(schema_version=1, status="not_applicable", reason="No comparison."))
        self.put("stage3/fixtures.json", {"case": dict(rate=81.25)})
        self.put("stage3/fixtures_v2.json", {"case": dict(rate=80.5)})
        self.put("stage3/check.py", "limit = 81.25")
        self.put("stage3/check_v2.py", "limit = 80")
        self.put("stage3/track.sql", "SELECT 81.25")
        self.put("stage3/track_v2.sql", "SELECT 80")
        self.put("stage3/stage3_design.md", "Rule\nTOLERANCE rate 0.25 rounding")
        self.put("stage3/stage3_design_v2.md", "Rule")
        inputs = dict(d["rule"]["inputs"], count=dict(unit="count", pointer="/rows/0/count"))
        invalid = json.dumps(dict(d, rule=dict(d["rule"], inputs=inputs), ranges=[dict(d["ranges"][0], kind="unknown")]))
        for n, text in enumerate((body, body[:body.index("source_ref")], invalid, body), 1):
            self.put("stage3/plausible_ranges.json" if n == 1 else f"stage3/plausible_ranges_v{n}.json", text)
        for name in ("plausible_ranges.json", "plausible_ranges_v2.json", "plausible_ranges_v3.json", "fixtures.json",
                     "check.py", "track.sql", "stage3_design.md"):
            self.supersede(3, name)
        self.scan(3)
        # Prose and unknown readings inside a retired declaration still count as leaks.
        for leak in (dict(d, notes="Observed 54.3%"), dict(d, observed=54.3),
                     dict(d, ranges=[dict(d["ranges"][0], basis="Observed 54.3%")]),
                     '{"schema_version": 1, "basis": "Observed 54.3%'):
            with self.subTest(leak=leak), tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "plausible_ranges.json"
                path.write_text(leak if isinstance(leak, str) else json.dumps(leak))
                text = "\n".join(catalog.retired(path, 3, ""))
                self.assertIn("54.3", text)
                self.assertNotIn("0.1", text)

    def test_successor_before_archive(self):
        from gates.harness.files import latest
        self.put("stage2/stage2_question_v2.md", "Check duration again")
        self.assertIn("revive version 1", self.supersede(2, "stage2_question_v2.md", code=2))
        self.assertTrue((self.root / "stage2/stage2_question_v2.md").exists())
        self.assertFalse((self.root / "stage2/history").exists())
        # A decision and a framing file form one family for every reader.
        self.put("stage1/stage1_framing_v2.md", "Required field: duration")
        self.assertIn("revive version 1", self.supersede(1, "stage1_framing_v2.md", code=2))
        self.put("stage2/stage2_question_v3.md", "Check duration once")
        for name in ("stage2_question_v2.md", "stage2_question.md"):
            self.supersede(2, name)
            self.assertEqual(latest(self.root / "stage2", "stage2_question.md").name, "stage2_question_v3.md")
        self.supersede(2, "stage2_question_v3.md")  # Nothing older remains to revive.

    def test_archive_marked_lineage(self):
        self.put("stage2/lineage_v2.json", dict(self.data, terms=[]))
        self.put("stage2/lineage_v3.json", self.data)
        self.cli("lineage", "--supersede", "lineage_v2.json", "--reason", "Missing terms")
        for name in ("lineage_v2.json", "lineage.json"):
            self.supersede(2, name)
            self.assertTrue((self.root / "stage2/history" / name).is_file())
            self.assertFalse((self.root / "stage2" / name).exists())
            self.assertEqual(lineage.validate_prelock(self.root), self.data)
            catalog.validate(self.root, 2)
        self.assertFalse((self.root / "stage2/lineage_superseded_v2.json").exists())

    def test_archive_malformed_lineage(self):
        from gates.harness.files import next_path
        p = self.put("stage2/lineage_v2.json", '{"terms":')
        digest = lineage.sha256_file(p)
        self.assertIn("lineage_v3.json first", self.cli("supersede", "--stage", 2, "--file", p.name,
                                                       "--reason", "Incomplete JSON", code=2))
        self.assertTrue(p.exists())
        self.assertFalse((self.root / lineage.SUPERSEDED).exists())
        self.put(next_path(self.root / lineage.FAMILY), self.data)
        self.cli("supersede", "--stage", 2, "--file", p.name, "--reason", "Incomplete JSON")
        self.assertFalse(p.exists())
        entry, = read(p.parent / "history/index.json")
        self.assertEqual((entry["filename"], entry["sha256"]), (p.name, digest))
        self.assertEqual(lineage.validate_prelock(self.root), self.data)
        catalog.validate(self.root)
        self.put("stage2/lineage_v4.json", dict(notes="42 rows"))
        self.put("stage2/lineage_v5.json", self.data)
        self.cli("supersede", "--stage", 2, "--file", "lineage_v4.json", "--reason", "Wrong shape")
        with self.assertRaisesRegex(ValueError, "statistic"):
            catalog.validate(self.root)

    def test_lineage_gate_parity(self):
        self.put("run_start.json", dict(read(self.root / "run_start.json"), workflow_version="v3.1.0"))
        self.put("stage1/stage1_decision.md", "Consider waiting. Required field: duration" + SIDE)
        self.put("stage2/stage2_question.md", "Check duration" + SIDE)
        self.put("logs/stakeholder/stage1.md", SyntheticRun.advisor(self, "Consider waiting."))
        self.put("logs/stakeholder/stage2.md", "Agreed")
        for label in ("rc24.1", "FM-15", "S2-6", "H1", "42 rows", "0.374"):
            self.data["nodes"][0]["meaning"] = "Duration " + label
            self.put(lineage.FAMILY, self.data)
            for check in (lambda: checks.stage_checks(self.root, 2, 1),
                          lambda: catalog.validate(self.root, 2), lambda: lineage.validate_prelock(self.root)):
                with self.subTest(label=label):
                    if label in ("42 rows", "0.374"):
                        with self.assertRaisesRegex(ValueError, "statistic"):
                            check()
                    else:
                        check()

    def test_inline_b_and_stale_recap(self):
        from gates.harness.files import latest
        (self.root / "stage3").mkdir()
        self.put("logs/stakeholder/stage1_v2.md", "[STAKEHOLDER] Predict duration.\nPARAM limit 10%")
        self.put("logs/stakeholder/stage1_v3.md", "[STAKEHOLDER] Predict duration.\nPARAM limit 20%")
        self.assertIn("20%", latest(self.root / "logs/stakeholder", "stage1.md").read_text())
        record = dict(mode="B", minimum=.2, minimum_param="limit", statement="[STAKEHOLDER] Predict duration.")
        self.put("stage3/modes.json", dict(active_modes=["model"], ml_mode="B", status="ready", why="Forecast",
                                          rejected="No trend", ml_design={}, model_decision=record))
        self.assertEqual(modes.declaration(self.root)["model_decision"], record)
        with self.assertRaisesRegex(ValueError, "Threshold"):
            modes.validate_model(self.root, dict(record, minimum=.1), record["statement"])
