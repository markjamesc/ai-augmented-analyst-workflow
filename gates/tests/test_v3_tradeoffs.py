"""Two synthetic projects through G5P, plus defects on copies and exact boundary cases."""
from contextlib import closing
from copy import deepcopy
import csv
from pathlib import Path
import shutil
import sqlite3
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from gates import experiment as E, lock_mode, ml_branch as ML, project_provenance as PP, receipt
from gates import root_cause as RC, stage_gates as SG, stakeholder as SH, techlock, tradeoffs as TR
from gates.common import Gate, ref_of
from gates.tests import fixture_project as F, test_ml_branch as T, test_v3_experiment as X
from gates.tests.test_v3_ml_verification import checked

PLAN = "artifacts/stage3/tradeoff_plan.json"
REVIEW = dict(verdict="accepted", reason="Checked units, horizon, figures and independent derivations")
FIELDS = ["benefit", "added_cost", "net_benefit"]
BOUNDS = ["benefit_lower", "benefit_upper", "net_benefit_lower", "net_benefit_upper"]


def plan(trial):
    unit, reach = ("purchase", "customer") if trial else ("order", "store")
    rows, ranges = [], []

    def add(key, role, amount, units, step=0, option=None):
        row = dict(id=key, role=role, amount=amount, unit=units, statement="ST5")
        if option:
            row.update(option=option)
        rows.append(row)
        if step:
            ranges.append(dict(id=key, lower_change=-10*step, upper_change=10*step, step=step,
                               basis="Test ten increments on either side", source_ref="ST5"))

    add("value", "value", 30 if trial else 25, "USD per "+unit, 1)
    add("reach", "reach", 10000 if trial else 50, reach+" per 12 months", 500 if trial else 5)
    if trial:
        add("setup", "cost", 2000, "USD per 12 months", 100, "expand")
        add("offer_cost", "cost", .1, "USD per customer", .01, "expand")
    else:
        add("offer_cost", "cost", 6000, "USD per 12 months", 500, "expand")
    add("hold_cost", "cost", 0, "USD per 12 months", option="hold")
    effect = dict(output="gain", row=dict(segment="all"), estimate="estimate")
    if trial:
        effect.update(output=E.RESULT, row=dict(segment="all", measure="purchase"), lower="lower", upper="upper")
    p = dict(figures=dict(currency="USD", benefit_unit=unit, reach_unit=reach, horizon="12 months", figures=rows),
             formula=TR.FORMULA, reference="hold", direction="increase", effect_unit=unit+" per "+reach,
             horizon_basis="One exposure per unit this year", ranges=ranges,
             options=[dict(option="expand", branch="win", label="Wider offer", effect=effect)],
             bar=dict(threshold="ZERO", value=0, use="lower" if trial else "estimate"))
    if not trial:
        p["no_interval_reason"] = "Complete count at a single store against zero prior orders"
    return p


def design(root, trial, veto=False):
    (X.design if trial else F.add_stage3)(root)
    d = F.rj(root, ML.DESIGN_REL)
    p = plan(trial)
    if veto:
        p["bar"].update(threshold="MARGIN", value=100)
        d["decision_thresholds"].append(dict(id="MARGIN", value=100, statement="Require at least 100 in net benefit"))
    ref = F.wj(root, PLAN, p)
    d["review_subjects"].append(PLAN)
    d["tradeoffs"] = dict(mode="net_benefit", design=ref, rule="J3")
    if trial:
        protocol = F.rj(root, X.PLAN)
        protocol.update(tradeoff_plan=ref)
        d["experiment"]["design"] = F.wj(root, X.PLAN, protocol)
    else:
        d["decision_rule"].update(branches=dict(win="expand", fallback="hold"))
        d["decision_thresholds"].append(dict(id="ZERO", value=0, statement="Require positive net benefit"))
        d["fixtures"].append(dict(id="F-GAIN", keys=["segment"], input=ref_of(root, "fixtures/F1_input.csv"),
                                  worked_answer=F.wt(root, "fixtures/gain.csv", "segment,estimate\nall,4\n")))
        d["reconciliation"]["outputs"].append(dict(name="gain", keys=["segment"]))
    fields = FIELDS + (BOUNDS if trial else [])
    tol = dict(fields=fields, absolute_tolerance=.00001, relative_tolerance=0, rounding_reason="Independent margin arithmetic")
    d["reconciliation"]["outputs"].append(dict(name=TR.RESULT, keys=["option"], tolerance=tol))
    example = "option,amount,estimate,lower,upper\nexpand,30,0.005,-0.001,0.011\n" if trial else "option,amount,estimate\nexpand,25,2\n"
    expected = ("option,"+",".join(fields)+"\nhold"+",0"*len(fields)+"\n" +
                ("expand,50,3000,-1500,-10,110,-3300,300\n" if trial else "expand,100,6000,-3500\n"))
    d["fixtures"].append(dict(id="F-TR-R", input=F.wt(root, "fixtures/tr.csv", example),
                              worked_answer=F.wt(root, "fixtures/net.csv", expected), keys=["option"], tolerance=tol))
    rule = deepcopy(d["judgment_rules"][0])
    rule.pop("assumptions_none_reason")
    rule.update(id="J3", rule="Compare incremental value with added cost.", fixtures=["F-TR-R"],
                assumptions=[dict(text="Stable effect per unit", if_wrong="Do not extrapolate")],
                applies_when=[dict(condition="Matched horizon", output=k) for k in (TR.RESULT, E.RESULT if trial else "gain")])
    d["judgment_rules"].append(rule)
    F.wj(root, ML.DESIGN_REL, d)
    for path in techlock.REVIEWS["3"][:2]:
        review = F.rj(root, path)
        review.update(subjects=[ref_of(root, f) for f in d["review_subjects"]], tradeoff_review=dict(REVIEW, mode="net_benefit"))
        F.wj(root, path, review)


def build(root, trial):
    (X.build if trial else F.add_stage4_outputs)(root)
    out = F.rj(root, PP.OUTPUTS)
    manifests = out.setdefault("provenance", dict(execution_id="execution", manifests={}))["manifests"]
    for impl in PP.IMPLEMENTATIONS:
        live, fx = out["outputs"][impl], out["fixtures"][impl]
        folder = "outputs/"+impl+"/trade"
        work = root/folder
        work.mkdir()
        if trial and impl == "sql":
            continue
        if impl == "sql":
            query = "SELECT 'all', COUNT(*) FROM orders"
            F.wt(work, "gain.sql", query)
            with closing(sqlite3.connect((root/"data/snapshot.sqlite").as_uri()+"?mode=ro", uri=True)) as db:
                T._wcsv(work, "measured.csv", ["segment", "estimate"], db.execute(query))
            trace, files = "Read-only order count", ["gain.sql"]
        else:
            files = [impl+".R", "config.R", "plan.json", "example.csv"]
            for name in files[:2]:
                shutil.copyfile(Path(F.HERE)/"r/tradeoffs_e2e"/name, work/name)
            shutil.copyfile(root/PLAN, work/"plan.json")
            shutil.copyfile(root/"fixtures/tr.csv", work/"example.csv")
            if not trial:
                shutil.copyfile(root/"data/orders.csv", work/"orders.csv")
                files.append("orders.csv")
            run = subprocess.run([F.rscript(), impl+".R"], cwd=work, capture_output=True, text=True)
            if run.returncode:
                raise AssertionError(run.stderr)
            trace = run.stderr+" exit 0"
            live[TR.RESULT] = ref_of(root, folder+"/net.csv")
            fx["F-TR-R"] = ref_of(root, folder+"/worked.csv")
        if not trial:
            fx["F-GAIN"] = live["gain"] = ref_of(root, folder+"/measured.csv")
        old = F.rj(root, manifests[impl]["path"]) if trial else {}
        if old:
            trace = (root/old["trace"]["path"]).read_text()+trace
        F.wt(work, "trace.txt", trace)
        manifest = T.manifest(root, impl, [folder+"/"+s for s in files], folder+"/trace.txt")
        manifest["sources"].extend(old.get("sources", []))
        manifest.update(outputs=live, fixtures=fx, mode=lock_mode.mode(root))
        manifests[impl] = F.wj(root, folder+"/manifest.json", manifest)
    F.wj(root, PP.OUTPUTS, out)


def ledger(root, trial):
    if trial:
        X.ledger(root)
    else:
        for path, body in F.DELIVERABLES.items():
            F.wt(root, path, body)
        F.claims_ledger(root)
    claims = F.rj(root, SG.CLAIMS)["claims"]
    ev = ref_of(root, "outputs/ra/trade/net.csv")
    quote = "Net benefit Wider offer: "+("6,000 (74.71 to 11,925.29)" if trial else "-1000")
    finding = dict(id="C4", type="descriptive", rule="J3", evidence=[ev], deliverable="stage5-evidence.md",
                   ground=dict(type="record", ref=ev["path"]), quote=quote.split(" (")[0])
    rec = claims[1]
    if trial:
        claims.append(finding)
        rec["trace"]["findings"].append("C4")
    else:
        claims[0] = finding
        rec.update(quote="Decision: hold.", evidence=[ev])
        rec["trace"].update(action="hold", alternative="expand", applied_branch="fallback", findings=["C4"],
                            alternative_why="The win branch needs positive net benefit.",
                            condition=dict(statement="Net benefit is negative.", status="met", evidence=[ev]))
    body = TR.SOURCE+"\n"+quote+"\nBreak-even Wider offer: "
    body += ("29.27\nSensitivity value: flips at 29\nSensitivity reach: flips at 9500\nSensitivity setup: flips at 2100\n"
             "Sensitivity offer_cost: flips at 0.11\n" if trial else
             "30\nbelow_bar\nSensitivity value: flips at 31\nSensitivity reach: flips at 65\nSensitivity offer_cost: flips at 4500\n")
    F.wt(root, "stage5-evidence.md", (claims[0]["quote"]+"\n" if trial else "")+body)
    F.wt(root, "stage5-decision.md", rec["quote"]+" TH1 10. ZERO 0.\n"+body)
    F.claims_ledger(root, claims)


def prepare(root, trial, veto=False):
    extras = X.experiment_extras() if trial else deepcopy(F.EXTRAS)
    framing = extras["stage2_framing.json"]
    framing["tradeoff_figures"] = plan(trial)["figures"]
    framing["sources"].append(dict(statement="ST5", use="clarification"))
    F.build_r_project(str(root), last=3, extras=extras)
    reply = ("I agree to randomize the offer. Value each purchase at 30 USD for 10000 customers over 12 months. "
             "Expansion costs 2000 USD plus 0.10 USD per customer. Holding is free." if trial else
             "Each order is worth 25 USD. Reach 50 stores in 12 months. Expansion costs 6000 USD. Holding is free.")
    chat = F.CHAT2[:1]+[("costs", "stakeholder", "2026-11-09T10:02:00-06:00", reply)]+F.CHAT2[1:]
    statements = F.STATEMENTS2+[("ST5", "costs", "clarification", reply, None)]
    capture = F.add_conversation

    def simulated(project, stage, messages, sources, cid, quote):
        rows = [(*r[:3], lock_mode.SIM_LOCK if r[0] == cid else r[3]) for r in messages]
        capture(project, stage, rows, sources, cid, lock_mode.SIM_LOCK)

    if trial:
        statements.append(("ST4", "costs", "clarification", "I agree to randomize the offer.", None))
    else:
        F.wj(root, "run_start.json", dict(simulation_mode=True))
    with patch.multiple(F, CHAT2=chat, STATEMENTS2=statements, add_conversation=capture if trial else simulated):
        F.add_stage2(str(root), str(root.parent/"pin"))
    F.add_feasibility(str(root))
    design(root, trial, veto)
    for gid in ("G1", "G2", "G2F", "G3S", "G3K"):
        checked(root, gid)
    X.lock(root, "3")
    checked(root, "G3")
    if trial:
        X.freeze(root, 2000)
        techlock.supersede(str(root), "3", "Freeze outcomes under the same commitments")
        for gid in ("G2F", "G3S", "G3K"):
            checked(root, gid)
        X.lock(root, "3")
        checked(root, "G3")
    build(root, trial)
    checked(root, "G4a")
    checked(root, "G4b")
    F.build_r_project(str(root), last=4, extras=extras, first=4)
    F.add_g4c_review(root, decision_fit=dict(rule_ids=["TH1", "ZERO"] + (["MARGIN"] if veto else [])))
    review = F.rj(root, ML.REVIEW_REL)
    review["subjects"].append(ref_of(root, PP.OUTPUTS))
    review["tradeoff_review"] = REVIEW
    if trial:
        review["experiment_review"] = REVIEW
    F.wj(root, ML.REVIEW_REL, review)
    checked(root, "G4c")
    checked(root, "G4d")
    X.lock(root, "4")
    ledger(root, trial)
    if not veto:
        checked(root, "G5P")


class Tradeoffs(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.root, cls.sim = Path(temp.name)/"experiment", Path(temp.name)/"ordinary"
        prepare(cls.root, True)
        prepare(cls.sim, False)

    def test_results(self):
        for root, mode, branch, expected in [(self.root, "REAL", "win", [300, 3000, 6000, 3000 / 102.4904703]),
                                             (self.sim, "SIMULATED", "fallback", [200, 6000, -1000, 30])]:
            rec = F.rj(root, "artifacts/gates/G4c.json")
            state = rec["tradeoffs"]
            self.assertEqual((rec["mode"], state["state"]), (mode, branch))
            row = state["options"]["expand"]
            flips = {r["variable_id"]: float(r["nearest_flip"]["value"]) for r in state["sensitivity"]}
            self.assertEqual(flips, dict(value=29, reach=9500, setup=2100, offer_cost=.11) if root == self.root
                             else dict(value=31, reach=65, offer_cost=4500))
            self.assertEqual([row[k] for k in FIELDS+["break_even"]], expected)
            if root == self.root:
                for key, x in zip(BOUNDS, [102.4904703, 497.5095297, 74.714109, 11925.285891]):
                    self.assertAlmostEqual(row[key], x, places=5)
            for stage in ("3", "4"):
                self.assertTrue(all(ok for _, ok, _ in techlock.validate(str(root), stage)))

    def copy(self, trial=False):
        source = self.root if trial else self.sim
        return shutil.copytree(source, source.parent/self._testMethodName)

    def test_stage_one_figures(self):
        root = self.root.parent/self._testMethodName
        extras = deepcopy(F.EXTRAS)
        decision = extras["stage1_decision.json"]
        decision["tradeoff_figures"] = plan(False)["figures"]
        decision["sources"].append(dict(statement="ST5", use="preference"))
        reply = "Each order is worth 25 USD. Reach 50 stores in 12 months. Expansion costs 6000 USD. Holding is free."
        chat = F.CHAT1[:3]+[("costs", "stakeholder", "2026-11-09T09:03:15-06:00", reply)]+F.CHAT1[3:]
        statements = F.STATEMENTS1+[("ST5", "costs", "preference", reply, None)]
        F.build_r_project(str(root), last=2, extras=extras)
        with patch.multiple(F, CHAT1=chat, STATEMENTS1=statements):
            F.add_stage2(str(root), str(root.parent/"pin"))
        checked(root, "G1")
        self.assertTrue(TR.locked(Gate("G3", root), plan(False)))

    def test_source_and_units(self):
        root = self.copy()
        doc = F.rj(root, SH.SUBJECT["2"])
        record = F.rj(root, SH.record_rel("2"))
        label = "Tradeoffs: Stakeholder figures and units"
        for defect in ("owner", "lead", "uncited", "amount", "monthly", "benefit", "horizon", "extra", "row_extra"):
            with self.subTest(defect=defect):
                chat, framing = deepcopy(record), deepcopy(doc)
                figures = framing["tradeoff_figures"]
                rows = figures["figures"]
                if defect in ("owner", "lead"):
                    next(c for c in chat["captures"] if c["id"] == "costs")["speaker"] = defect
                elif defect == "extra":
                    figures["decision"] = "expand"
                elif defect == "row_extra":
                    rows[0]["decision"] = "expand"
                elif defect == "uncited":
                    framing["sources"].pop()
                elif defect == "amount":
                    rows[0]["amount"] = 42
                elif defect == "monthly":
                    rows[2]["unit"] = "USD per month"
                elif defect == "benefit":
                    rows[0]["unit"] = "USD per purchase"
                else:
                    figures["horizon"] = "6 months"
                F.wj(root, SH.record_rel("2"), chat)
                F.wj(root, SH.SUBJECT["2"], framing)
                self.assertIn(label, T.failing(dict(checks=receipt.precheck(str(root), "2"))))
                self.assertIn(label, T.failing(SG.g2(str(root))))
                gate = Gate("G3", root)
                TR.project_design(gate, F.rj(root, ML.DESIGN_REL), "None")
                self.assertIn("Tradeoffs: figures match the Stakeholder lock", T.failing(gate.result()))

    def test_stale_framing_after_reconciliation(self):
        root = self.copy()
        T._edit_json(root, SH.SUBJECT["2"], lambda d: d["tradeoff_figures"]["figures"][0].update(amount=40))
        self.assertIn(TR.RUN+"net benefit recomputed", T.failing(SG.g4c(str(root))))
        self.assertIn(TR.FINISH+"verified inputs", T.failing(SG.g5p(str(root))))

    def test_locked_amount(self):
        root = self.copy()
        T._edit_json(root, PLAN, lambda p: p["figures"]["figures"][0].update(amount=40))
        self.assertFalse(all(ok for _, ok, _ in techlock.validate(str(root), "3")))

    def test_missing_provenance(self):
        root = self.copy()
        T._edit_json(root, PP.OUTPUTS, lambda o: o.pop("provenance"))
        self.assertIn(TR.RUN+"execution provenance verified", T.failing(SG.g4c(str(root))))

    def test_both_builds_wrong(self):
        for defect in ("value", "variable", "bounds"):
            with self.subTest(defect=defect):
                root = shutil.copytree(self.root, self.root.parent/defect)
                self.check_wrong_result(root, defect)

    def check_wrong_result(self, root, defect):
        out = F.rj(root, PP.OUTPUTS)
        for impl in ML.BUILDERS:
            refs = out["outputs"][impl]
            path = refs[TR.RESULT]["path"]
            with open(root/path) as fh:
                rows = list(csv.DictReader(fh))
            row = next(r for r in rows if r["option"] == "expand")
            if defect == "bounds":
                row["net_benefit_lower"], row["net_benefit_upper"] = row["net_benefit_upper"], row["net_benefit_lower"]
            else:
                value, cost = (40, 3000) if defect == "value" else (30, 2000)
                row["added_cost"] = cost
                for suffix in ("", "_lower", "_upper"):
                    row["net_benefit"+suffix] = value*float(row["benefit"+suffix])-cost
            T._wcsv(root, path, list(rows[0]), [list(r.values()) for r in rows])
            refs[TR.RESULT] = ref_of(root, path)
            m = out["provenance"]["manifests"][impl]
            T._edit_json(root, m["path"], lambda x: x.update(outputs=refs))
            m.update(ref_of(root, m["path"]))
        F.wj(root, PP.OUTPUTS, out)
        checked(root, "G4a")
        checked(root, "G4b")
        review = F.rj(root, ML.REVIEW_REL)
        review["subjects"] = [ref_of(root, r["path"]) for r in review["subjects"]]
        F.wj(root, ML.REVIEW_REL, review)
        self.assertIn(TR.RUN+"net benefit recomputed", T.failing(SG.g4c(str(root))))

    def test_disclosure_and_negative_decision(self):
        root = self.copy()
        claims = F.rj(root, SG.CLAIMS)["claims"]
        path = "stage5-decision.md"
        body = (root/path).read_text()
        for old, new in [(TR.SOURCE, ""), ("below_bar", ""), ("-1000", "1000"), ("Sensitivity reach:", ""),
                         ("flips at 31", "flips at 30"), ("below_bar", "below_bar. The recommendation cannot flip.")]:
            F.wt(root, path, body.replace(old, new))
            F.claims_ledger(root, claims)
            self.assertIn(TR.FINISH+"Stakeholder source and results disclosed", T.failing(SG.g5p(str(root))))
        F.wt(root, path, body)
        claims[1]["trace"].update(applied_branch="win", action="expand")
        F.claims_ledger(root, claims)
        self.assertIn(TR.FINISH+"recommendation follows the locked bar", T.failing(SG.g5p(str(root))))

    def test_choices_and_combinations(self):
        root = self.copy()
        d = F.rj(root, ML.DESIGN_REL)
        label = "Tradeoffs: supported combination"

        def failures(mode="None"):
            g = Gate("G3", root)
            TR.project_design(g, d, mode)
            return T.failing(g.result())

        for mode in ("None", "A", "B"):
            self.assertFalse(failures(mode))
        self.assertEqual(ML.impls_for(d, "outputs", TR.RESULT), ML.BUILDERS)
        self.assertEqual(ML.impls_for(d, "fixtures", "F-TR-R"), ML.BUILDERS)
        self.assertEqual(ML.impls_for(d, "outputs", "gain"), PP.IMPLEMENTATIONS)
        d["ml_design"] = dict(model_decision=dict(mode="A"), model_only=dict(outputs=["gain"]))
        self.assertEqual(ML.impls_for(d, "outputs", "gain"), ML.BUILDERS)
        self.assertFalse(failures("A"))
        self.assertIn(label, failures("B"))
        del d["ml_design"]
        d["root_cause"] = dict(mode="decompose")
        self.assertIn(label, failures())
        del d["root_cause"]
        for mode in ("net_benefit", "none"):
            if mode == "none":
                d["tradeoffs"] = dict(mode="none", reason="No deployment choice")
            for other in ("wrong", None, mode):
                review = dict(tradeoff_review=dict(REVIEW, mode=other)) if other else {}
                F.wj(root, E.COMPARE, review)
                self.assertEqual("Second Designer compare tradeoff choice" in failures(), other != mode)
        del d["tradeoffs"]
        self.assertIn("Tradeoffs: choice recorded", failures())
        root = self.root
        d = F.rj(root, ML.DESIGN_REL)
        self.assertIn(label, failures("A"))
        for change in ("segment", "measure", "second", "unit", "label"):
            p = plan(True)
            o = p["options"][0]
            if change == "second":
                p["options"].append(o)
            elif change == "unit":
                p["effect_unit"] = "purchase per month"
            elif change == "label":
                o["label"] = "Expand the offer"
            else:
                o["effect"]["row"][change] = "other"
            with self.assertRaises(ValueError):
                if change in ("unit", "label"):
                    TR.complete(Gate("G3", root), p)
                else:
                    TR.combination(Gate("G3", root), d, p, "None")

    def test_relock_and_restore(self):
        root = self.copy()
        techlock.supersede(str(root), "4", "Review horizon basis")
        p = plan(False)
        p["horizon_basis"] = "Revised assumption"
        for ref, expected in [(F.wj(root, PLAN.replace(".json", "_v2.json"), p), True), (ref_of(root, PLAN), False)]:
            techlock.supersede(str(root), "3", "Change plan selection")
            d = F.rj(root, ML.DESIGN_REL)
            d["review_subjects"].remove(d["tradeoffs"]["design"]["path"])
            d["tradeoffs"]["design"] = ref
            d["review_subjects"].append(ref["path"])
            F.wj(root, ML.DESIGN_REL, d)
            for path in techlock.REVIEWS["3"][:2]:
                review = F.rj(root, path)
                review["subjects"] = [ref_of(root, f) for f in d["review_subjects"]]
                F.wj(root, path, review)
            checked(root, "G3K")
            X.lock(root, "3")
            checked(root, "G3")
            self.assertEqual(RC.timing(Gate("G4c", root), ref, "tradeoff_plan")["late"], expected)

    def test_experiment_win_vetoed_at_finish(self):
        root = self.root.parent/self._testMethodName
        prepare(root, True, veto=True)
        record = F.rj(root, "artifacts/gates/G4c.json")
        self.assertEqual(record["experiment"]["state"], "win")
        self.assertEqual(record["tradeoffs"]["reasons"], ["below_bar"])
        failed = T.failing(SG.g5p(str(root)))
        self.assertIn(TR.FINISH+"recommendation follows the locked bar", failed)
        self.assertIn("Experiment finish: recommendation follows the experiment state", failed)

    def test_mode_a_receipt_fallback(self):
        root = self.copy()
        T._edit_json(root, ML.LOCKED_REL, lambda d: d.update(ml_mode="A"))
        for builder in ML.BUILDERS:
            F.wj(root, f"{ML.ML_DIR}/{builder}/{ML.RECEIPT_NAME}", dict(fallback_applied=builder == "rb"))
        _, state = TR.compute(Gate("G4c", root), F.rj(root, ML.DESIGN_REL), F.rj(root, PP.OUTPUTS), None)
        self.assertEqual((state["state"], state["reasons"]), ("fallback", ["model_fallback"]))


class Arithmetic(unittest.TestCase):
    def test_decrease_and_veto(self):
        p = plan(True)
        p["direction"] = "decrease"
        rows = p["figures"]["figures"]
        for r, v in zip(rows, [50, 1000, 500, 0, 0]):
            r["amount"] = v
        effects = dict(expand=TR.effect(dict(estimate="-.02", lower="-.03", upper="-.01"), p["options"][0]["effect"]))
        state = TR.evaluate(p, [effects]*2, experiment="win")
        self.assertEqual(state["reasons"], ["below_bar"])
        row = state["options"]["expand"]
        self.assertEqual(row["break_even"], 50)
        self.assertEqual([row[k] for k in ["net_benefit", *BOUNDS[2:]]], [500, 0, 1000])
        p = plan(True)
        p["figures"]["figures"][2]["amount"] = 5000
        effects = dict(expand=TR.effect(dict(estimate=".03", lower=".01024904703", upper=".04975095297"), p["options"][0]["effect"]))
        self.assertEqual(TR.evaluate(p, [effects]*2, experiment="win")["state"], "fallback")
        with self.assertRaises(ValueError):
            TR.recommendations(dict(experiment=dict(mode="randomized"), decision_rule=dict(branches=X.ACTIONS)),
                               [dict(type="recommendation", trace=dict(applied_branch="win", action="expand"))], "fallback", {"C4"})

    def test_total_without_reach_and_positive_bar(self):
        p = plan(False)
        p["figures"]["figures"].pop(1)
        p["ranges"].pop(1)
        p["effect_unit"] = "order per 12 months"
        p["bar"]["value"] = 25
        for x, branch in [(240, "fallback"), (241, "win")]:
            effects = dict(expand=dict(estimate=TR.exact(x)))
            state = TR.evaluate(p, [effects]*2)
            self.assertEqual(state["state"], branch)
            self.assertEqual(state["options"]["expand"]["break_even"], 6025/x)
        with self.assertRaisesRegex(ValueError, "interval"):
            TR.effect(dict(estimate="4", lower="1", upper="7"), dict(estimate="estimate"))

    def test_reference_and_tie(self):
        p = plan(False)
        rows = p["figures"]["figures"]
        for r, x in zip(rows, [10, 100, 1000, 400]):
            r["amount"] = x
        effects = dict(expand=dict(estimate=TR.exact(".5")))
        table = TR.calculate(p, effects, TR.amounts(p))
        self.assertEqual(table["expand"]["net_benefit"], -100)
        with self.assertRaisesRegex(ValueError, "Incorrect"):
            TR.verify(table, [dict(option="hold", **table["hold"]),
                              dict(option="expand", benefit=50, added_cost=1000, net_benefit=-500)])
        rows[2]["amount"], rows[3]["amount"] = 1500, 0
        rows.append(dict(rows[2], id="small", option="small", amount=300))
        p["options"].append(dict(option="small", branch="second"))
        effects = dict(expand=dict(estimate=TR.exact(2)), small=dict(estimate=TR.exact(1)))
        state = TR.evaluate(p, [effects]*2)
        self.assertEqual(state["state"], "second")
        self.assertEqual(state["sensitivity"][0]["nearest_flip"]["value"], "12")
        self.assertEqual(state["sensitivity"][0]["alternative_action"], "win")

    def test_fallbacks(self):
        p = plan(False)
        win = dict(expand=dict(estimate=TR.exact(5)))
        lose = dict(expand=dict(estimate=TR.exact(4)))
        for reason, other, flags in [("effect_missing", {}, {}), ("builds_straddle_bar", lose, {}),
                                     ("model_fallback", win, dict(model=True)), ("plan_locked_late", win, dict(late=True)),
                                     ("experiment_not_won", win, dict(experiment="loss")), ("figure_missing", win, {})]:
            if reason == "figure_missing":
                p["figures"]["figures"][0].update(amount=None, reason="Unknown price")
            state = TR.evaluate(p, [win, other], **flags)
            self.assertIn(reason, state["reasons"])
            self.assertEqual(state["state"], "loss" if flags.get("experiment") else "fallback")
            self.assertEqual(state["overall"], "not_assessable")
