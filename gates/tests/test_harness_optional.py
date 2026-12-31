"""Executable mode contracts. Each real gate runs both entries in isolation."""
import csv
import io
import json
import os
import shutil
import sqlite3
import subprocess
import time
import unittest
from contextlib import closing, redirect_stderr
from unittest.mock import patch
from copy import deepcopy
from pathlib import Path

from gates import experiment as exp, lineage, ml_branch as ml, tradeoffs as tr, review_identity
from gates.common import sha256_file
from gates.harness import execution, modes, models, outcomes, tracks
from gates.harness.files import read, ref, runner_files
from gates.tests import test_ml_branch as training, test_v3_experiment as trial, test_v3_tradeoffs as money
from gates.tests.test_hardened_harness import SyntheticRun
from gates.tests.test_v311_audit import Audited

STATEMENT = "[STAKEHOLDER] Use triage, expand or hold. Agree to randomization. Value 25 reach 50 cost 6000 or 0. Also 30 10000 2000 0.1."
BRIEF = "Require 95% in June 2026. One unit. Limits 0 1 5 25 50 6000 0.01 30 10000 2000 0.1 12 0.25."
SQL = """SELECT *, CASE WHEN time_value <= '2024-02-06' THEN 'train'
 WHEN time_value <= '2024-02-18' THEN 'validation' ELSE 'test' END partition FROM units ORDER BY row_id"""
REVIEW = dict(verdict="accepted", reason="Verified inputs and decision")


def base():
    return dict(active_modes=[], ml_mode="None", status="ready", why="Use the locked rule", rejected="No alternative",
                decision_thresholds=[dict(id="ZERO", value=0)], decision_rule=dict(fallback="hold"),
                allowed_claim_types=["finding", "recommendation", "predictive"], judgment_rules=[],
                reconciliation=dict(outputs=[]), fixtures=[])


def table(d, name, fid, keys, **kwargs):
    d["reconciliation"]["outputs"].append(dict(name=name, keys=keys, **kwargs))
    d["fixtures"].append(dict(id=fid, keys=keys, **kwargs))


def model_design(mode):
    d = base()
    md = d["ml_design"] = training.make_design(mode)
    md["model_decision"].update(justification="Prioritize units", no_model_alternative="A constant rule")
    md["prediction_unit"] = "customer"
    md["features"]["allowed"] = ["x1"]
    md["rounding_digits"] = 8
    md["split"].update(source_table="units", train_end="2024-02-06", validation_end="2024-02-18")
    md["identification"]["assumptions"][0]["id"] = "scale"
    md["tuning"]["method"] = "none"
    md["engines"] = dict(track_b="qr")
    d.update(ml_mode=mode, active_modes=["model"])
    table(d, "gain", "gain", ["segment"])
    fixtures = [dict(id="gain", inputs=[dict(gain=2)], expected=dict(rows=[dict(segment="all", estimate=2)]))]
    record = dict(mode=mode, statement=STATEMENT, minimum=0, minimum_param="MIN")
    if mode == "A":
        md["engines"].update(track_a="covariance")
        md["fallback_when_no_lift"] = "hold"
        md["fixtures"]["known_prediction_cases"] = md["model_only"]["fixtures"] = ["probe"]
        table(d, "scores", "probe", ["row_id"], tolerance=dict(fields=[".pred"], absolute_tolerance=1e-8,
              rounding_reason="Independent solvers"))
        fixtures.append(dict(id="probe", inputs=[dict(x1=i, y=i*2) for i in range(3)],
                             expected=dict(rows=[{"row_id": "probe", ".pred": 8}])))
        record.update(threshold="CUT", value=5, above="expand", below="hold", fallback="hold", action="triage")
    else:
        fixtures[0].update(inputs=[dict(gain=i) for i in (0, 0, 1)],
                           expected=dict(rows=[dict(segment="all", estimate=.33333333)]))
        md.update(builder="rb", decision_output=dict(path="stage4/track_a_result.json", reconciliation_output="gain"))
    return d, fixtures, dict(model_decision=record)


def model_script(track, mode):
    folder = Path(__file__).parent / "r/harness_modes"
    bootstrap = (folder.parent / "ml_e2e/model.R").read_text().split("## Model")[1].split("## Deliver")[0]
    return (f'source("stage4/track_{track}/ml_usage_log.R")\n'
            f'engine <- "{"qr" if track == "b" else "covariance"}"\nprimary <- {str(mode == "A").upper()}\n'
            + (folder / "config.R").read_text() + (folder / f"track_{track}.R").read_text()
            + "## Model" + bootstrap + (folder / "deliver.R").read_text())


class Optional(SyntheticRun, unittest.TestCase):
    def begin(self, records, name="modes", snapshot=None, source=None):
        self.root = self.home / name
        self.note.write_text(BRIEF)
        args = []
        if source:
            args = ["--source", f"trial={shutil.copyfile(source, self.home / 'trial.sqlite')}"]
        self.cli("init", "--brief", self.note, "--db", snapshot or self.home / "db", "--case-id", "optional", *args)
        if source:
            self.put(lineage.FAMILY, Audited.graph(dict(trial={}), [("arm", "trial", "assignments", "arm", "label")]))
        self.put("stage1/stage1_decision.md", "Consider waiting. Required field: id\nMode win: expand\n"
                 "Mode loss: hold\nMode fallback: hold")
        self.note.write_text(STATEMENT)
        self.put("stage2/mode_records.json", records)
        self.stakeholder_note = self.note.read_text()
        self.note.write_text(BRIEF)
        return self.design()

    def stakeholder(self, stage):
        if stage == 2:
            self.note.write_text(self.stakeholder_note)
        super().stakeholder(stage)

    def lock_plan(self, subjects, d, fixtures, review, entries):
        subjects[0].write_text("Threshold stage4/track_a.sql " + " ".join(entries))
        subjects[1].write_text(json.dumps(fixtures))
        subjects.append(self.put("stage3/modes.json", d))
        self.cli("mode-check")
        if d["ml_mode"] == "B":
            self.cli("sensitivity")
            subjects.append(self.root / "stage3/sensitivity.json")
        body = "VERDICT: PASS\nMODE_REVIEW " + json.dumps(review) + "\n" + "\n".join(map(sha256_file, subjects))
        time.sleep(.005)
        self.cli("review", "--stage", 3, "--tool", "claude", "--prompt", self.note,
                 "--model", "fake", "--effort", "high", "--", self.home / "claude", body)
        self.put("stage3/stage3_claude_review.md", body)
        self.close(3)

    def run_builds(self, entries, review, origin="input/data.sqlite"):
        specs = {}
        for t, entry in zip("ab", entries):
            runner = "Rscript" if entry.endswith(".R") else "python3"
            cmd = [runner, entry]
            specs["track_"+t] = dict(cmd=cmd, results="result.json")
            # Generate saved results on a separate synthetic copy, never expose the run to a builder.
            tmp = self.home / t
            (tmp / "input").mkdir(parents=True)
            shutil.copyfile(self.root / origin, tmp / "input/data.sqlite")
            shutil.copytree(self.root / "stage4", tmp / "stage4")
            path = self.root / f"stage4/track_{t}_result.json"
            proc = subprocess.run(cmd, cwd=tmp, env=dict(os.environ, HARNESS_LIVE_OUT=str(path)),
                                  capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, proc.stderr)
        self.put("stage4/runners.json", specs)
        time.sleep(.01)
        for name, tool, message in (("track_b_codex", "codex", "VERDICT: PASS"),
                                    ("track_b_mode_review", "claude", "VERDICT: PASS\nMODE_REVIEW " + json.dumps(review)
                                     + "\n" + "\n".join(map(sha256_file, review_identity.subjects(self.root, 4))))):
            self.cli("tool-run", "--name", name, "--tool", tool, "--prompt", self.note, "--model", "fake",
                     "--effort", "high", "--strace", "--", self.home / tool, message)
        if set(review) == {"experiment_review"}:
            with patch.object(outcomes, "assignments", side_effect=sqlite3.OperationalError("no such column")):
                failure = self.gate(4, code=1)
                self.assertEqual(failure["verdict"], "FAIL")
                self.assertEqual(len(failure["stage4"]["provenance"]["manifests"]), 2)
                self.assertIn("no such column", failure["stage4"]["parity"]["detail"])
        self.close(4)
        return modes.outcome(self.root)

    def finish(self, state, lines, findings, **extra):
        action = state["action"]
        rec = dict(id="action", type="recommendation", quote="Operational Action: "+action,
                   trace=dict(action=action, applied_branch=state["state"], findings=[f["id"] for f in findings],
                              condition=dict(status="held")))
        claims = findings+[rec]
        lines = lines + ["Limitation: Evidence covers the reviewed population only."]
        body = "\n".join(list(dict.fromkeys(lines+[c["quote"] for c in claims])))
        data = dict(decision_action=action, mode_claims=claims, **extra)
        with self.assertRaises(ValueError):
            modes.finish(self.root, body, dict(data, decision_action="wrong"))
        with self.assertRaises(ValueError):
            modes.finish(self.root, body.replace(lines[0], ""), data)
        self.cli("fragility")
        self.cli("holds")
        self.put("stage5/stage5_conclusion.md", body)
        self.put("stage5/stage5_submission.json", data)
        self.review(review_identity.subjects(self.root, 5), stage=5)
        self.close(5)
        self.assertIn(action, self.cli("exec-brief", "--stage", 5))

    def model(self, mode):
        with closing(sqlite3.connect(self.home / "db")) as db:
            db.execute("CREATE TABLE units(row_id TEXT,time_value TEXT,group_id TEXT,x1 REAL,y REAL,gain INT)")
            db.executemany("INSERT INTO units VALUES(:row_id,:time_value,:group_id,:x1,:y,:gain)",
                           [dict(r, gain=int(mode == "A" or i % 3 == 0)) for i, r in enumerate(training.make_rows())])
            db.commit()
        d, fixtures, records = model_design(mode)
        subjects = self.begin(records)
        entries = ["stage4/track_a.R" if mode == "A" else "stage4/track_a.py", "stage4/track_b.R"]
        helpers = [f"stage4/{t}/ml_usage_log.R" for t in d["ml_design"]["engines"]]
        if mode == "B":
            ranges = tr.declaration(dict(id="gain", lower_change=-.1, upper_change=.1, step=.01, basis="Variation",
                                         source_ref="gain"), [dict(action="expand", when=[
                                             dict(input="gain", operator=">", threshold=.25)])])
            ranges["rule"]["inputs"]["gain"]["pointer"] = "/mode_outputs/gain/0/estimate"
            ranges["rule"]["otherwise"] = "hold"
            subjects[-1].write_text(json.dumps(ranges))
        self.lock_plan(subjects, d, fixtures, dict(model_review=dict(REVIEW, mode=mode)), entries+helpers)
        for helper in helpers:
            (self.root / helper).parent.mkdir()
            shutil.copyfile(ml.HELPER_PATH, self.root / helper)
        self.put("stage4/track_a.sql", SQL if mode == "A" else "SELECT avg(gain) FROM units")
        self.put(entries[0], model_script("a", mode) if mode == "A" else MEASURED)
        self.put(entries[1], model_script("b", mode))
        rv = dict(model_review=dict(reviewer=dict(tool="claude", model="fake"), validity=REVIEW,
                                    assumptions=[dict(REVIEW, id="scale")]))
        state = self.run_builds(entries, rv)
        self.assertEqual(state["action"], "triage" if mode == "A" else "expand")
        if mode == "B":
            self.assertEqual(tracks.live(self.root / "stage4", "track_a")["mode_outputs"]["gain"][0]["estimate"],
                             .33333333)
        extra = dict(unit_actions=state["model"]["unit_actions"]) if mode == "A" else {}
        self.finish(state, ["Model: "+state["state"]], [dict(id="chosen", type="finding",
                    quote="The rule was evaluated.", evidence=["scores" if mode == "A" else "gain"])], **extra)
        saved = {t: tracks.live(self.root / "stage4", t) for t in ("track_a", "track_b")}
        with self.fork_run():
            self.model_tradeoff(deepcopy(d), fixtures, deepcopy(saved), deepcopy(rv))
        if mode == "A":
            self.check_review_extract(state)
            self.large_model(d, deepcopy(saved), rv, records["model_decision"])
        self.model_defects(d, saved, rv, records["model_decision"])

    def check_review_extract(self, state):
        template = (Path(__file__).parents[2] / "docs/orchestration_templates.md").read_text()
        script = template.split("stage5_stage4_extract.json\" <<'EOF'\n")[1].split("\nEOF")[0]
        packet = json.loads(subprocess.check_output(["python3", "-B", "-", str(self.root)], input=script, text=True))
        result = packet["verified_modes"]["model"]
        summary = result["unit_summary"]
        self.assertNotIn("unit_actions", result)
        self.assertNotIn("modeling_frame", json.dumps(packet))
        self.assertEqual(sum(summary["by_action"].values()), len(state["model"]["unit_actions"]))
        self.assertEqual(len(summary["nearest"]), 10)
        self.assertEqual(packet["submission_for_critique"]["unit_actions"]["matches_verified_sha256"], summary["sha256"])

    def large_model(self, d, saved, rv, record):
        # Scale the two real fits by repeating every observation with a unique ID.
        # Equal replication preserves the fits, group bootstrap and holdout metrics.
        copies = 1000
        for item in saved.values():
            ev = item["model_evidence"]
            for key in ("modeling_frame", "predictions", "usage_log", "split_manifest"):
                rows = csv.reader(io.StringIO(ev[key]))
                header = next(rows)
                index = header.index("row_id")
                output = io.StringIO()
                writer = csv.writer(output)
                writer.writerow(header)
                for row in rows:
                    writer.writerows(row[:index] + [f"{row[index]}_{i:04}"] + row[index+1:] for i in range(copies))
                ev[key] = output.getvalue()
            ev["metrics"]["n"] *= copies
            tables = item["mode_outputs"]
            tables["scores"] = [dict(r, row_id=f"{r['row_id']}_{i:04}") for r in tables["scores"] for i in range(copies)]
        result = models.evaluate(self.root, d, saved, saved, rv, record, False)
        self.assertEqual(result["state"], "verified")
        self.assertEqual(len(read(self.put(self.home / "large.json", result))["unit_actions"]), 12000)

    def test_model_a(self):
        self.model("A")

    def test_model_b(self):
        self.model("B")


    def model_tradeoff(self, d, fixtures, pair, rv):
        # Reuse the actual independently fitted evidence. Test the composed design and gate decision.
        p = add_tradeoff(d, fixtures)
        self.put("stage3/tradeoff_plan.json", p)
        self.put("stage3/fixtures.json", fixtures)
        self.put("stage3/plausible_ranges.json", dict(schema_version=1, status="not_assessable", reason="Valuation"))
        self.put("stage2/mode_records_v2.json", dict(modes.governing(self.root), tradeoff_figures=p["figures"]))
        self.put("stage3/modes.json", d)
        modes.design(self.root, tracks.expected(self.root / "stage3/fixtures.json"))
        rv["tradeoff_review"] = REVIEW
        for item in pair.values():
            # Use a separate sales total for the valuation scenario.
            item["mode_outputs"]["gain"][0]["estimate"] = 60
            n = item["mode_outputs"]["gain"][0]["estimate"]
            item["mode_outputs"][tr.RESULT] = [dict(option="expand", added_cost=6000, benefit=n*50,
                                                   net_benefit=n*1250-6000),
                                               dict(option="hold", added_cost=0, benefit=0, net_benefit=0)]
        self.assertEqual(modes.decide(self.root, d, pair, pair, rv, False)["action"], "expand")
        rv["model_review"].update(validity=dict(verdict="uncertain", reason="Drift"), disclosure="Drift")
        blocked = modes.decide(self.root, d, pair, pair, rv, False)
        if d["ml_mode"] == "A":
            self.assertEqual(blocked["action"], "hold")
            self.assertIn("model_fallback", blocked["tradeoffs"]["reasons"])
        else:
            self.assertEqual(blocked["action"], "expand")
            p["options"][0]["effect"]["output"] = "scores"
            self.put("stage3/tradeoff_plan_v2.json", p)
            with self.assertRaisesRegex(ValueError, "Mode B"):
                modes.design(self.root, tracks.expected(self.root / "stage3/fixtures.json"))

    def model_defects(self, d, saved, rv, record):
        def verify(pair, delayed=False, design=d):
            return models.evaluate(self.root, design, pair, pair, rv, record, delayed)

        for key, old, new in (("split_manifest", "train", "test"), ("usage_log", "model_fit", "tuning")):
            altered = deepcopy(saved)
            evidence = altered["track_b"]["model_evidence"]
            evidence[key] = evidence[key].replace(old, new, 1)
            with self.assertRaises(ValueError):
                verify(altered)
        altered = deepcopy(saved)
        ev = altered["track_b"]["model_evidence"]
        lines = ev["modeling_frame"].splitlines()
        ev["modeling_frame"] = "\n".join([lines[0]] + [",".join(r.split(",")[:-2]+[r.split(",")[-1]]*2)
                                                       for r in lines[1:]])
        with self.assertRaisesRegex(ValueError, "identical to the target"):
            verify(altered)
        if d["ml_mode"] == "B":
            altered = deepcopy(saved)
            altered["track_a"]["model_evidence"] = {}
            with self.assertRaises(ValueError):
                verify(altered)
            changed = deepcopy(saved)
            changed["track_b"]["model_evidence"].update(claims_beats_baseline=False, lift_supported=False,
                                                          disclosure="Required improvement missed")
            stricter = deepcopy(d)
            stricter["ml_design"]["metrics"]["min_improvement_over_baseline"] = 100
            diagnostic = verify(changed, design=stricter)
            self.assertIn("no_lift", diagnostic["reasons"])
            self.assertEqual(diagnostic["action"], "expand")
            rv["model_review"].update(validity=dict(verdict="uncertain", reason="Drift"), disclosure="Drift")
            self.assertEqual(verify(saved)["action"], "expand")
            return
        self.assertEqual(verify(saved, True)["action"], "hold")
        md = d["ml_design"]
        with closing(sqlite3.connect(self.home / "db")) as db:
            with self.assertRaisesRegex(ValueError, "shares outside"):
                models.check_shares(db, dict(md["split"], train_end="2024-01-05"))
        with self.assertRaisesRegex(ValueError, "recomputable"):
            models.design(self.root, dict(d, ml_design=dict(md, baseline=dict(kind="prior_period", description="Prior"))), record)
        with self.assertRaisesRegex(ValueError, "rounding_digits"):
            models.design(self.root, dict(d, ml_design=dict(md, rounding_digits=-1)), record)
        with self.assertRaisesRegex(ValueError, "Distinguish"):
            models.design(self.root, d, dict(record, above="hold"))
        bad = deepcopy(saved)
        bad["track_b"]["mode_outputs"]["scores"][0][".pred"] += 1
        with self.assertRaisesRegex(ValueError, "Unverified"):
            verify(bad)
        renamed = deepcopy(d)
        renamed["reconciliation"]["outputs"][1]["keys"] = ["customer_id"]
        for value in bad.values():
            for row in value["mode_outputs"]["scores"]:
                row["customer_id"] = row.pop("row_id")
        with self.assertRaisesRegex(ValueError, "Unverified"):
            verify(bad, design=renamed)
        for value in bad.values():
            value["mode_outputs"]["scores"][0]["customer_id"] = "current"
        with self.assertRaisesRegex(ValueError, "unchecked_scores"):
            verify(bad, design=renamed)
        rv["model_review"]["unchecked_scores"] = dict.fromkeys(bad, REVIEW)
        bad["track_b"]["mode_outputs"]["scores"] = bad["track_a"]["mode_outputs"]["scores"]
        partial = verify(bad, design=renamed)
        self.assertEqual(partial["reports"]["track_b"]["scores_checked"], 11)
        self.assertIn("11 of 12 scores checked", partial["disclosures"][0])
        high = deepcopy(d)
        high["ml_design"]["metrics"]["min_improvement_over_baseline"] = 100
        rejected = deepcopy(saved)
        for value in rejected.values():
            value["model_evidence"].update(claims_beats_baseline=False, fallback_applied=True, lift_supported=False,
                                           disclosure="Below minimum")
        failed = verify(rejected, design=high)
        self.assertEqual({x["action"] for x in failed["unit_actions"]}, {"hold"})
        self.assertEqual(failed["reasons"], ["no_lift"])

    def test_tradeoffs(self):
        with closing(sqlite3.connect(self.home / "db")) as db:
            db.executescript("CREATE TABLE sales(id INTEGER); INSERT INTO sales VALUES (1),(2),(3),(4),(5);")
        d = base()
        table(d, "gain", "gain", ["segment"])
        fixtures = [dict(id="gain", inputs=[dict(id=1)], expected=dict(rows=[dict(segment="all", estimate=1)]))]
        p = add_tradeoff(d, fixtures)
        subjects = self.begin(dict(tradeoff_figures=p["figures"]))
        subjects.append(self.put("stage3/tradeoff_plan.json", p))
        entries = ["stage4/track_a.py", "stage4/track_b.py"]
        self.lock_plan(subjects, d, fixtures, dict(tradeoff_review=dict(REVIEW, mode="net_benefit")), entries)
        self.put("stage4/track_a.sql", "SELECT count(*) FROM sales")
        for i, entry in enumerate(entries):
            self.put(entry, trade_script(i))
        result = self.run_builds(entries, dict(tradeoff_review=REVIEW))
        self.assertEqual(result["action"], "expand")
        self.finish(result, trade_lines(result["tradeoffs"]), [trade_finding()])
        pair = {t: tracks.live(self.root / "stage4", t) for t in ("track_a", "track_b")}
        uncertain = modes.decide(self.root, d, pair, pair, dict(tradeoff_review=dict(REVIEW, condition="uncertain")), False)
        self.assertEqual(uncertain["action"], "hold")
        self.assertIn("condition_uncertain", uncertain["tradeoffs"]["reasons"])
        self.put("stage3/tradeoff_plan_v2.json", dict(p, horizon_basis="Updated"))
        late = modes.decide(self.root, d, pair, pair, dict(tradeoff_review=REVIEW), modes.late(self.root))
        self.assertIn("plan_locked_late", late["tradeoffs"]["reasons"])
        with self.assertRaisesRegex(ValueError, "amount"):
            p["figures"]["figures"][0]["amount"] = 99
            tr.validate_figures(p["figures"], lambda line, msg: line)

    def test_wording_and_review_history(self):
        claim = dict(id="act", type="recommendation", quote="Operational Action: contact drivers")
        state = dict(action="contact drivers", model=dict(disclosures=["Shared because required"]))
        with redirect_stderr(io.StringIO()) as warnings:
            modes.wording(claim["quote"] + "\nShared because required\nSales rose due to weather", [claim], state, False)
        self.assertIn("due to", warnings.getvalue())
        self.assertNotIn("because", warnings.getvalue())
        with self.assertRaisesRegex(ValueError, "caused"):
            modes.wording("", [dict(claim, quote="Launch caused the increase")], state, False)
        self.put("logs/track_b_mode_review.json", {})
        self.put("logs/track_b_mode_review.stdout", "VERDICT: FAIL")
        self.put("logs/track_b_mode_review_v2.json", {})
        self.assertTrue(modes.prior_reviews(self.root, "track_b_mode_review"))
        self.assertIn("allocation counts", modes.reason_sentence("srm"))

    def test_model_policy_includes_thread_settings(self):
        self.assertIn("gates/design_inputs.py", {p["path"] for p in runner_files()})
        with patch.object(execution.isolation, "runtime", side_effect=lambda *args: ({}, [], {}, "fixed")):
            normal, _ = execution.runtime_identity(self.root, ["Rscript"], {})
            fitted, env = execution.runtime_identity(self.root, ["Rscript"], {}, model=True)
        self.assertEqual(env["OPENBLAS_NUM_THREADS"], "1")
        self.assertNotEqual(normal["isolation_policy_sha256"], fitted["isolation_policy_sha256"])

    def test_distinct_entries_and_declined_mode(self):
        self.put("stage3/modes.json", dict(base(), active_modes=["normal"]))
        manifest = ref(self.root, self.put("stage4/example.json", dict(entry=dict(sha256="same"))))
        modes.builds(self.root, [manifest, manifest])
        with patch.object(modes, "declaration", return_value=dict(active_modes=["experiment"])):
            with self.assertRaisesRegex(ValueError, "independent track entries"):
                modes.builds(self.root, [manifest, manifest])

    def test_experiment(self):
        self.experiment(False)

    def test_experiment_tradeoffs(self):
        self.experiment(True)

    def experiment(self, combined):
        d = base()
        p = trial.plan()
        p.update(guardrails=[], none_reason="No other outcomes")
        d.update(active_modes=["experiment"], experiment=dict(mode="randomized", effect_rule="contrast", r_only=exp.R_ONLY),
                 interval_methods=[dict(id="primary_effect", estimate="purchase", method=trial.METHOD)],
                 judgment_rules=[dict(id="contrast", claim_types=["causal"], causal_design=dict(kind="randomized",
                 basis="Random allocation"), applies_when=[dict(output=k) for k in (exp.SUMMARY, exp.RESULT)])])
        d["decision_rule"].update(branches=trial.ACTIONS, inputs=exp.FIELDS)
        table(d, exp.SUMMARY, "F-EXP-S", trial.SUMMARY_KEYS, tolerance=trial.SUM_TOL,
              applies_when_fails=True)
        table(d, exp.RESULT, "F-EXP-R", trial.RESULT_KEYS, tolerance=trial.TOL)
        fixtures = experiment_fixtures()
        records = dict(experiment_agreement=dict(agreed=True, statement=STATEMENT))
        rv = dict(experiment_review=dict(REVIEW, mode="randomized"))
        if combined:
            trade = money.plan(True)
            for row in trade["figures"]["figures"]:
                row["statement"] = STATEMENT
            for r in trade["ranges"]:
                r.update(basis="Check local changes", source_ref=r["id"])
            records.update(tradeoff_figures=trade["figures"])
            rv.update(tradeoff_review=dict(REVIEW, mode="net_benefit"))
            d["active_modes"].append("tradeoffs")
            d.update(tradeoffs=dict(mode="net_benefit", rule="margin"))
            d["judgment_rules"].append(dict(id="margin", claim_types=["finding"], fixtures=["F-TR-R"],
                assumptions=[dict(if_wrong="Revisit reach")], applies_when=[dict(output=k) for k in (tr.RESULT, exp.RESULT)]))
            table(d, tr.RESULT, "F-TR-R", ["option"], tolerance=dict(fields=money.FIELDS+money.BOUNDS,
                                                                   absolute_tolerance=1e-5))
            fixtures.append(dict(id="F-TR-R", inputs=[dict(option="expand", estimate=.005, lower=-.001, upper=.011)],
                expected=dict(rows=[dict(option="expand", added_cost=3000, benefit=50, benefit_lower=-10,
                    benefit_upper=110, net_benefit=-1500, net_benefit_lower=-3300, net_benefit_upper=300),
                    dict(option="hold", **dict.fromkeys(money.FIELDS+money.BOUNDS, 0))])))
        subjects = self.begin(records)
        if not combined:
            with self.fork_run():
                self.put("stage3/modes.json", d)
                self.put("stage3/experiment_design.json", dict(p, actions=dict(p["actions"], loss="expand")))
                with self.assertRaisesRegex(ValueError, "loss cannot"):
                    modes.design(self.root, {r["id"]: r["expected"] for r in fixtures})
        if combined:
            path = self.put("stage3/tradeoff_plan.json", trade)
            subjects.append(path)
            p["tradeoff_plan"] = ref(self.root, path)
        subjects.append(self.put("stage3/experiment_design.json", p))
        entries = ["stage4/track_a.py", "stage4/track_b.py"]
        self.lock_plan(subjects, d, fixtures, rv, entries)
        db = self.home / "trial"
        with closing(sqlite3.connect(db)) as conn:
            conn.execute("CREATE TABLE assignments(id INTEGER PRIMARY KEY,arm TEXT,assigned_at TEXT,purchase INT,prior INT)")
            at = trial.now().isoformat()
            conn.executemany("INSERT INTO assignments VALUES(?,?,?,?,?)", [
                (i+2000*j, arm, at, int(i < 200+j*200), i%2) for j, arm in enumerate(exp.ARMS) for i in range(2000)])
            conn.commit()
        looks = self.put(self.home / "looks", [dict(at=trial.now().isoformat(), by="analyst", purpose="effect")])
        args = ("outcomes", "--db", db, "--looks", looks)
        initial = sha256_file(self.root / "input/data.sqlite")
        with self.fork_run():
            self.put("stage4/track_b_result.json", {"seen": True})
            with self.assertRaisesRegex(ValueError, "before any live"):
                outcomes.collect(self.root, db, looks, None)
        if not combined:
            with self.fork_run():
                self.gate(4, 1)
                with self.assertRaisesRegex(ValueError, "before any live"):
                    outcomes.collect(self.root, db, looks, None)
        self.cli(*args)
        path, receipt = outcomes.history(self.root)
        self.assertEqual(initial, sha256_file(self.root / "input/data.sqlite"))
        self.put("stage4/track_a.sql", "SELECT arm,count(*),sum(purchase),sum(prior) FROM assignments GROUP BY arm")
        for i, entry in enumerate(entries):
            self.put(entry, experiment_script(i)+(VALUATION if combined else ""))
        result = self.run_builds(entries, rv, path.relative_to(self.root))
        self.assertEqual(result["state"], "win")
        lines = ["Operational Action: expand"]
        findings = [dict(id="primary", type="finding",
                    quote="Purchase rates differed.", result_row=dict(measure="purchase", segment="all"),
                    rule="contrast", evidence=[exp.RESULT])]
        if combined:
            findings.append(trade_finding())
            state = result["tradeoffs"]
            row = state["options"]["expand"]
            lines = trade_lines(state)
            lines[1] = "Net benefit Wider offer: {net_benefit} ({net_benefit_lower} to {net_benefit_upper})".format(**row)
            lines[2] = "Break-even Wider offer: "+str(row["break_even"])
        self.finish(result, lines, findings)
        tables = [tracks.live(self.root / "stage4", "track_"+t)["mode_outputs"] for t in "ab"]
        self.assertIn("design_locked_late", outcomes.evaluate(self.root, d, tables, True)["reasons"])
        if not combined:
            self.check_guardrail(d, p, tables)
            self.check_relative(d, tables[0])
        if combined:
            pair = {"track_"+t: dict(mode_outputs=v) for t, v in zip("ab", tables)}
            with self.fork_run():
                trade["bar"]["value"] = 100000
                self.put("stage3/tradeoff_plan_v2.json", trade)
                self.assertEqual(modes.decide(self.root, d, pair, pair, rv, False)["action"], "hold")
            with self.fork_run():
                p["tradeoff_plan"]["sha256"] = "a"*64
                self.put("stage3/experiment_design_v2.json", p)
                with self.assertRaisesRegex(ValueError, "bind the tradeoff plan"):
                    modes.design(self.root, tracks.expected(self.root / "stage3/fixtures.json"))
        self.cli(*args, code=2)
        self.cli(*args, "--reason", "Corrected export")
        self.assertIn("peeked", outcomes.evaluate(self.root, d, tables, False)["reasons"])
        if combined:
            blocked = modes.decide(self.root, d, pair, pair, rv, False)
            self.assertEqual(blocked["action"], "hold")
            self.assertIn("experiment_not_won", blocked["tradeoffs"]["reasons"])
        with closing(sqlite3.connect(db)) as conn:
            conn.execute("UPDATE assignments SET assigned_at=?", (p["stopping"]["planned_start"],))
            conn.commit()
        old = self.put(self.home / "previous", outcomes.history(self.root)[1]["looks"])
        self.cli("outcomes", "--db", db, "--looks", old, "--reason", "Earlier assignments")
        self.assertIn("design_locked_late", outcomes.evaluate(self.root, d, tables, False)["reasons"])
        path.chmod(0o644)
        path.write_bytes(b"changed")
        path.chmod(0o444)
        with self.assertRaisesRegex(ValueError, "Changed outcome"):
            outcomes.snapshot(self.root, d)
        if not combined:
            # A historical study starts with the completed export already in its own init snapshot,
            # either as the only database or as a source beside the primary one.
            p["timing"] = "already_run"
            d["experiment"]["looks"] = read(looks)
            for name, snapshot, source in (("historical", db, None), ("beside", None, db)):
                subjects = self.begin(records, name, snapshot, source)
                subjects[1].write_text(json.dumps(fixtures))
                self.put("stage3/modes.json", d)
                path = self.put("stage3/experiment_design.json", p)
                self.assertEqual("Checked assignments in input/sources/trial.sqlite" in self.cli("mode-check"), bool(source))
                state = outcomes.evaluate(self.root, d, tables, False)
                self.assertEqual(state["state"], "fallback")
                self.assertIn("design_locked_late", state["reasons"])
                for field in ("table", "unit_column"):
                    path.write_text(json.dumps(dict(p, assignment=dict(p["assignment"], **{field: "absent"}))))
                    self.assertRegex(self.cli("mode-check", code=2), "table|column")

    def check_relative(self, d, tables):
        a = dict(mode_outputs=deepcopy(tables))
        b = deepcopy(a)
        a["mode_outputs"][exp.SUMMARY][0]["total"] = 1e9
        row = b["mode_outputs"][exp.SUMMARY][0]
        row["total"] = 1e9 + .0005
        modes.parity(d, a, b, {}, "live", False, tracks.compare)
        row["total"] += .01
        with self.assertRaisesRegex(ValueError, "numeric mismatch"):
            modes.parity(d, a, b, {}, "live", False, tracks.compare)

    def check_guardrail(self, d, p, tables):
        with patch.object(outcomes, "plan", return_value=dict(p, guardrails=trial.plan()["guardrails"])):
            harm = deepcopy(tables)
            for item in harm:
                item[exp.SUMMARY].extend([dict(r, measure="refund") for r in item[exp.SUMMARY] if r["measure"] == "purchase"])
                item[exp.RESULT].append(dict(item[exp.RESULT][0], measure="refund", bar_result="not_applicable"))
            state = outcomes.evaluate(self.root, d, harm, False)
            self.assertEqual(state, dict(state="fallback", reasons=["guardrail:refund"], breaches=["refund"]))
            harm[0][exp.SUMMARY][0]["units_assigned"] = 2000.0
            with self.assertRaisesRegex(ValueError, "integer counts"):
                outcomes.evaluate(self.root, d, harm, False)


MEASURED = """
import json, os, sqlite3
from pathlib import Path
query = Path("stage4/track_a.sql").read_text()
if "HARNESS_FIXTURES" in os.environ:
    rows = json.load(open(os.environ["HARNESS_FIXTURES"]))["fixtures"][0]["inputs"]
    result = dict(gain=dict(rows=[dict(segment="all", estimate=round(sum(r["gain"] for r in rows)/len(rows), 8))]))
    out = Path(os.environ["HARNESS_FIXTURE_OUT"]) / "result.json"
else:
    db = sqlite3.connect("file:input/data.sqlite?immutable=1", uri=True)
    result = dict(mode_outputs=dict(gain=[dict(segment="all", estimate=round(db.execute(query).fetchone()[0], 8))]))
    out = Path(os.environ["HARNESS_LIVE_OUT"])
out.write_text(json.dumps(result))
"""


def add_tradeoff(d, fixtures):
    p = money.plan(False)
    for row in p["figures"]["figures"]:
        row["statement"] = STATEMENT
    p.update(horizon_basis="Annual commitment", no_interval_reason="Full census")
    for r in p["ranges"]:
        r.update(basis="Check local changes", source_ref=r["id"])
    d["active_modes"].append("tradeoffs")
    d.update(tradeoffs=dict(mode="net_benefit", rule="margin"))
    d["decision_rule"].update(branches=dict(win="expand", fallback="hold"))
    d["judgment_rules"].append(dict(id="margin", claim_types=["finding"], fixtures=["F-TR-R"],
        assumptions=[dict(if_wrong="Revisit reach")], applies_when=[dict(output=k) for k in (tr.RESULT, "gain")]))
    table(d, tr.RESULT, "F-TR-R", ["option"])
    fixtures.append(dict(id="F-TR-R", inputs=[dict(option="expand", estimate=2)], expected=dict(rows=[
        dict(option="expand", benefit=100, added_cost=6000, net_benefit=-3500),
        dict(option="hold", benefit=0, added_cost=0, net_benefit=0)])))
    return p


def trade_lines(state):
    lines = [tr.SOURCE, "Net benefit Wider offer: 250", "Break-even Wider offer: 24"]
    for item in state["sensitivity"]:
        flip = item.get("nearest_flip")
        value = "flips at "+str(flip["value"]) if flip else item["result"].replace("_", " ")
        lines.append("Sensitivity "+item["variable_id"]+": "+value)
    return lines


def trade_finding():
    return dict(id="net", type="finding", quote="Net benefit is positive.", rule="margin", evidence=[tr.RESULT])


def trade_script(i):
    load = ('n = len(list(db.execute("SELECT id FROM sales")))' if i else 'n = db.execute(query).fetchone()[0]')
    return start(i)+"""
def net(n):
    return [dict(option="expand", benefit=50*n, added_cost=6000, net_benefit=1250*n-6000),
            dict(option="hold", benefit=0, added_cost=0, net_benefit=0)]
if packet:
    result = {"gain": dict(rows=[dict(segment="all", estimate=len(packet["gain"]))]),
              "F-TR-R": dict(rows=net(packet["F-TR-R"][0]["estimate"]))}
else:
    """+load+"""
    result = dict(mode_outputs=dict(gain=[dict(segment="all", estimate=n)], tradeoff_result=net(n)))
out.write_text(json.dumps(result))
"""


def start(i):
    return """
import json, os, sqlite3, math, statistics
from pathlib import Path
"""+('query = Path("stage4/track_a.sql").read_text()\n' if not i else '')+"""
packet = {}
if "HARNESS_FIXTURES" in os.environ:
    packet = {r["id"]:r["inputs"] for r in json.load(open(os.environ["HARNESS_FIXTURES"]))["fixtures"]}
    out = Path(os.environ["HARNESS_FIXTURE_OUT"]) / "result.json"
else:
    db = sqlite3.connect("file:input/data.sqlite?immutable=1", uri=True)
    out = Path(os.environ["HARNESS_LIVE_OUT"])
"""


def experiment_fixtures():
    data = [["control", 100, 10, 50], ["treatment", 100, 20, 50]]
    rows = [dict(arm=a, measure=k, segment="all", units_assigned=n, units_known=n, units_excluded=0,
                 total=v, sum_squares=v) for a, n, x, y in data for k, v in [("prior", y), ("purchase", x)]]
    effect = dict(measure="purchase", segment="all", method=trial.METHOD, interval_level=.95, status="locked",
                  estimate=.1, lower=.002001800773, upper=.197998199227, bar_result="win")
    return [dict(id="F-EXP-S", inputs=data, expected=dict(rows=rows)),
            dict(id="F-EXP-R", inputs=data, expected=dict(rows=[effect]))]


def experiment_script(i):
    load = """data = list(db.execute(query))""" if not i else """
    data = []
    for arm in ("control", "treatment"):
        rows = list(db.execute("SELECT purchase,prior FROM assignments WHERE arm=?", (arm,)))
        data.append((arm,len(rows),sum(r[0] for r in rows),sum(r[1] for r in rows)))
"""
    return start(i)+"""
def summary(data):
    return [dict(arm=a, measure=k, segment="all", units_assigned=n, units_known=n, units_excluded=0,
                 total=v, sum_squares=v) for a,n,x,y in data for k,v in [("prior",y),("purchase",x)]]
def effect(data):
    c,t = [x/n for a,n,x,y in data]
    margin = statistics.NormalDist().inv_cdf(.975)*math.sqrt(c*(1-c)/data[0][1]+t*(1-t)/data[1][1])
    return [dict(measure="purchase", segment="all", method="wald_unpooled", interval_level=.95,
                 status="locked", estimate=t-c, lower=t-c-margin, upper=t-c+margin,
                 bar_result="win" if t-c>margin else "inconclusive")]
if packet:
    result = {"F-EXP-S":dict(rows=summary(packet["F-EXP-S"])), "F-EXP-R":dict(rows=effect(packet["F-EXP-R"]))}
else:
    """+load+"""
    result = dict(mode_outputs=dict(experiment_summary=summary(data),experiment_result=effect(data)))
out.write_text(json.dumps(result))
"""

VALUATION = """
def value(row):
    ref = dict(option="hold", added_cost=0)
    offer = dict(option="expand", added_cost=3000)
    for k in ("estimate","lower","upper"):
        suffix = "" if k == "estimate" else "_"+k
        benefit = row[k]*10000
        offer["benefit"+suffix] = benefit
        offer["net_benefit"+suffix] = 30*benefit-3000
        ref["benefit"+suffix] = ref["net_benefit"+suffix] = 0
    return [offer,ref]
if packet:
    result["F-TR-R"] = dict(rows=value(packet["F-TR-R"][0]))
else:
    result["mode_outputs"]["tradeoff_result"] = value(result["mode_outputs"]["experiment_result"][0])
out.write_text(json.dumps(result))
"""
