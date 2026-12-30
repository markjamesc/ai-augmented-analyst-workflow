"""Synthetic two-lock experiment. Stop at the claims precheck."""
from contextlib import closing
from copy import deepcopy
import csv
from datetime import datetime, timezone, timedelta
from pathlib import Path
import shutil
import sqlite3
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from gates import experiment as E, lock_mode, ml_branch as ML, project_provenance as PP, stage_gates as SG, techlock
from gates.common import Gate, ref_of
from gates.tests import fixture_project as F, test_ml_branch as T
from gates.tests.test_v3_ml_verification import checked

PLAN = "artifacts/stage3/experiment_design.json"
RESULT_KEYS = ["measure", "segment"]
SUMMARY_KEYS = ["arm", "segment", "measure"]
TOL = dict(fields=E.FIELDS, absolute_tolerance=1e-9, relative_tolerance=0, rounding_reason="Interval arithmetic")
SUM_TOL = dict(fields=["total", "sum_squares"], absolute_tolerance=1e-9, relative_tolerance=1e-12,
               rounding_reason="Independent floating-point summation")
SUMMARY_HEADER = SUMMARY_KEYS + ["units_assigned", "units_excluded", "units_known", "total", "sum_squares"]
METHOD = "wald_unpooled"
ACTIONS = dict(win="expand", loss="hold", fallback="hold")


def now():
    return datetime.now(timezone.utc)


def plan():
    return dict(timing="planned", assignment=dict(unit="customer", method="independent fair coin", table="assignments",
                unit_column="id", arm_column="arm", assigned_at_column="assigned_at"),
                arms=[dict(id=a, value=a, share=.5) for a in E.ARMS],
                primary_metric=dict(id="purchase", kind="binary", higher_is_better=True,
                                    definition="Customer purchases above the order threshold", missing_outcome="unresolved"),
                guardrails=[dict(id="refund", label="Refunds", kind="binary", higher_is_better=False,
                                 max_harm=.01, on_breach="fallback")], segments=[],
                sample_size=dict(baseline=dict(value=.1, source="prior cohort"), mde=.03, power=.8,
                                 minimum_per_arm=dict.fromkeys(E.ARMS, 1700)),
                stopping=dict(kind="fixed_sample", planned_start=(now()-timedelta(days=1)).isoformat(),
                              planned_end=(now()+timedelta(days=1)).isoformat()),
                analysis=dict(method=METHOD, interval_level=.95), balance=dict(covariates=[dict(id="prior", kind="continuous")],
                              max_smd=.1, alpha=.001), exclusions=dict(policy="itt"),
                decision_bar=dict(win=dict(lower_above="ZERO"), loss=dict(upper_below="ZERO")),
                thresholds=dict(ZERO=0), actions=ACTIONS)


def design(root):
    F.add_stage3(root)
    d = F.rj(root, ML.DESIGN_REL)
    protocol = plan()
    d["experiment"] = dict(mode="randomized", design=F.wj(root, PLAN, protocol), effect_rule="J2", r_only=E.R_ONLY)
    d["review_subjects"].append(PLAN)
    d["plausible_ranges"] = dict(
        schema_version=1, status="declared", rule_id="exp", combination_policy="one_at_a_time",
        rule=dict(inputs={k: dict(pointer="/"+k, unit="number") for k in E.FIELDS}, otherwise="fallback",
                  branches=[dict(action="win", when=[dict(input="lower", operator=">", threshold=0)]),
                            dict(action="loss", when=[dict(input="upper", operator="<", threshold=0)])]),
        ranges=[dict(id="lower", kind="input", unit="number", basis="Interval sensitivity",
                     source_ref="primary_effect", constraints=[], lower_change=-.02, upper_change=.02, step=.001)])
    d["interval_methods"] = [dict(id="primary_effect", estimate="purchase", method=METHOD)]
    d["decision_rule"].update(branches=ACTIONS, inputs=E.FIELDS)
    d["decision_thresholds"].append(dict(id="ZERO", value=0, statement="Require a positive lower bound"))
    d["reconciliation"]["outputs"].extend([dict(name=E.SUMMARY, keys=SUMMARY_KEYS, tolerance=SUM_TOL),
                                           dict(name=E.RESULT, keys=RESULT_KEYS, tolerance=TOL)])
    example = "arm,measure,segment,total,units_known,amount\ncontrol,purchase,all,10,100,10\ntreatment,purchase,all,20,100,20\n"
    expected = ("measure,segment,estimate,lower,upper,method,interval_level,status,bar_result\n"
                "purchase,all,0.1,0.002001800773,0.197998199227,wald_unpooled,0.95,locked,win\n")
    unequal = ",".join(SUMMARY_HEADER)+"\ncontrol,all,purchase,100,0,100,10,10\ntreatment,all,purchase,20,0,20,4,4\n"
    T._wcsv(root, "fixtures/unequal.csv", ["arm", "amount"],
            [(arm, int(i < events)) for arm, n, events in [("control", 100, 10), ("treatment", 20, 4)] for i in range(n)])
    d["fixtures"].extend([
        dict(id="F-EXP-R", keys=RESULT_KEYS, tolerance=TOL, input=F.wt(root, "fixtures/example.csv", example),
             worked_answer=F.wt(root, "fixtures/effect.csv", expected)),
        dict(id="F-EXP-S", keys=SUMMARY_KEYS, tolerance=SUM_TOL, applies_when_fails=True,
             input=ref_of(root, "fixtures/unequal.csv"),
             worked_answer=F.wt(root, "fixtures/counts.csv", unequal))])
    rule = deepcopy(d["judgment_rules"][0])
    rule.update(id="J2", kind="causal", claim_types=["causal", "descriptive"], rule="Compare assigned groups.",
                causal_design=dict(kind="randomized", basis="Coin allocation precedes outcomes"),
                assumptions=[dict(text="Independent allocation", if_wrong="Report observed differences only")],
                conditions=[dict(id="random", condition="Assignment independent", check=dict(kind="premise", id="P1"),
                                 if_fails=dict(conclusion="Describe groups", claim_type="descriptive"))],
                applies_when=[dict(condition="Allocation verified", output=k) for k in (E.SUMMARY, E.RESULT)],
                fixtures=["F-EXP-R", "F-EXP-S"])
    rule.pop("assumptions_none_reason")
    d["judgment_rules"].append(rule)
    F.wj(root, ML.DESIGN_REL, d)
    for path, role in ((E.COMPARE, "second_designer"), ("artifacts/stage3/reviews/risk_reviewer_red_team.json", "risk_reviewer")):
        F.review(root, path, role, d["review_subjects"])
    T._edit_json(root, E.COMPARE, lambda r: r.update(experiment_review=dict(
        mode="randomized", verdict="accepted", reason="The expansion decision needs a randomized comparison")))


def freeze(root, treatment_n):
    snap = root / "data/snapshot.sqlite"
    at = now().isoformat()
    with closing(sqlite3.connect(snap)) as db:
        db.execute("CREATE TABLE assignments(id INTEGER PRIMARY KEY, arm TEXT, assigned_at TEXT, prior REAL)")
        db.execute("CREATE TABLE outcomes(id INTEGER PRIMARY KEY, purchase INT, refund INT)")
        for i, arm in enumerate(E.ARMS):
            n = treatment_n if i else 2000
            db.executemany("INSERT INTO assignments VALUES (?,?,?,?)",
                           [(j+2000*i, arm, at, (j % 2) * 100.00001) for j in range(n)])
            db.executemany("INSERT INTO outcomes VALUES (?,?,?)",
                           [(j+2000*i, j < round(n * (.13 if i else .10)), j < 40+4*i) for j in range(n)])
        db.commit()
    manifest = F.rj(root, E.MANIFEST)
    manifest["database"]["snapshot"].update(sha256=F.sha(snap))
    F.wj(root, E.MANIFEST, manifest)
    F.review(root, "artifacts/stage3/reviews/risk_reviewer_source_gates.json", "risk_reviewer",
             [E.MANIFEST] + [x["sql"]["path"] for x in manifest["gates"]])


def build(root):
    F.add_stage4_outputs(root)
    out = F.rj(root, PP.OUTPUTS)
    manifests = {}
    out.update(experiment_looks=[dict(at=now().isoformat(), purpose="effect", by="analyst")],
               interval_methods={}, decision_inputs={})
    snap = root / "data/snapshot.sqlite"
    before = F.sha(snap)
    for impl in PP.IMPLEMENTATIONS:
        folder = "outputs/"+impl
        work = root / folder
        live, fx = out["outputs"][impl], out["fixtures"][impl]
        shutil.copyfile(root/"fixtures/unequal.csv", work/"unequal.csv")
        with closing(sqlite3.connect(snap.as_uri()+"?mode=ro", uri=True)) as db:
            if impl == "sql":
                sql = " UNION ALL ".join(
                    f"SELECT arm, 'all', '{m}', count(*), 0, count({m}), sum({m}), sum({m}*{m}) "
                    "FROM assignments LEFT JOIN outcomes USING(id) GROUP BY arm" for m in ("purchase", "prior", "refund"))
                F.wt(work, "summary.sql", sql)
                sources = ["summary.sql", "fixture.sql", "unequal.csv"]
                T._wcsv(work, "experiment.csv", SUMMARY_HEADER, db.execute(sql))
                query = ("SELECT arm, 'all', 'purchase', count(*), 0, count(amount), sum(amount), sum(amount*amount) "
                         "FROM unequal GROUP BY arm")
                F.wt(work, "fixture.sql", query)
                with closing(sqlite3.connect(":memory:")) as fx_db, open(work/"unequal.csv") as fh:
                    fx_db.execute("CREATE TABLE unequal(arm TEXT, amount INT)")
                    fx_db.executemany("INSERT INTO unequal VALUES (:arm,:amount)", csv.DictReader(fh))
                    T._wcsv(work, "srm.csv", SUMMARY_HEADER, fx_db.execute(query))
                trace = "Read-only grouped counts"
            else:
                sources = [impl+".R", "config.R", "units.csv", "example.csv", "unequal.csv"]
                for name in sources[:2]:
                    shutil.copyfile(Path(F.HERE)/"r/experiment_e2e"/name, work/name)
                shutil.copyfile(root/"fixtures/example.csv", work/"example.csv")
                data = db.execute("SELECT id, arm, purchase, refund, prior FROM assignments LEFT JOIN outcomes USING(id)")
                T._wcsv(work, "units.csv", [c[0] for c in data.description], data)
                run = subprocess.run([F.rscript(), impl+".R"], cwd=work, capture_output=True, text=True)
                if run.returncode:
                    raise AssertionError(run.stderr)
                trace = run.stderr + " exit 0"
                fx["F-EXP-R"] = ref_of(root, folder+"/example_result.csv")
                live[E.RESULT] = ref_of(root, folder+"/result.csv")
                out["interval_methods"][impl] = dict(primary_effect=METHOD)
                with open(work/"result.csv") as stream:
                    row = next(r for r in csv.DictReader(stream) if r["measure"] == "purchase")
                out["decision_inputs"][impl] = {k: float(row[k]) for k in E.FIELDS}
        live[E.SUMMARY] = ref_of(root, folder+"/experiment.csv")
        fx["F-EXP-S"] = ref_of(root, folder+"/srm.csv")
        F.wt(work, "trace.txt", before+" "+trace)
        assert F.sha(snap) == before
        m = T.manifest(root, impl, [folder+"/"+s for s in sources], folder+"/trace.txt")
        m.update(outputs=live, fixtures=fx, mode=lock_mode.mode(root))
        manifests[impl] = F.wj(root, folder+"/manifest.json", m)
    out["provenance"] = dict(execution_id="execution", manifests=manifests)
    F.wj(root, PP.OUTPUTS, out)


def ledger(root):
    for path, body in F.DELIVERABLES.items():
        F.wt(root, path, body)
    F.claims_ledger(root)
    claims = F.rj(root, SG.CLAIMS)["claims"]
    ev = ref_of(root, "outputs/ra/result.csv")
    quote = "Assignment increased purchase probability by 0.03."
    F.wt(root, "stage5-evidence.md", quote+"\n")
    claims[0].update(type="causal", rule="J2", quote=quote, result_row=dict(measure="purchase", segment="all"),
                     ground=dict(type="locked-rule", ref="J2", applies_when_checked=[E.RESULT, E.SUMMARY]), evidence=[ev])
    claims[1].update(quote="Decision: expand the offer.", evidence=[ev])
    claims[1]["trace"].update(applied_branch="win", condition=dict(statement="The lower bound is positive.",
                                                                  status="met", evidence=[ev]))
    F.wt(root, "stage5-decision.md", "Decision: expand the offer. TH1 10. ZERO 0.\n")
    F.claims_ledger(root, claims)


def lock(root, stage):
    receipt = (F.lock_design if stage == "3" else F.lock_stage4)(str(root))
    if not receipt:
        problems, rd = techlock.preconditions(str(root), stage)
        raise AssertionError(([p for p in problems if not p[1]], [c for c in rd["checks"] if c["result"] == "FAIL"]))
    return receipt


def experiment_extras():
    extras = deepcopy(F.EXTRAS)
    extras["analytical_target"] = dict(allowed_claim_types=["descriptive", "causal", "recommendation"],
                                       treatment="Offer", comparator="No offer", identification_argument="Random allocation")
    extras["premises"] = [dict(id="P1", kind="assumption", status="accepted_with_scope", testability="external",
                               statement="Assignment independent", basis="Assignment records",
                               consequence="Selection confounds the effect", response="Report association only")]
    extras["stage1_decision.json"]["limits"] = ["Snapshot window only"]
    extras["stage1_decision.json"]["agreed_question"] += " Does assigning the offer increase that share?"
    framing = extras["stage2_framing.json"]
    framing["analytical_question"] = "Does assigning the offer increase the share of active customers spending above 10?"
    framing["experiment_agreement"] = dict(agreed=True, statement="ST4")
    framing["sources"].append(dict(statement="ST4", use="clarification"))
    return extras


def prepare(root):
    extras = experiment_extras()
    F.build_r_project(str(root), last=3, extras=extras)
    shutil.copytree(root, root.parent/"simulation")
    shutil.copytree(root, root.parent/"srm")
    through_review(root, extras)
    checked(root, "G4d")
    lock(root, "4")
    ledger(root)
    checked(root, "G5P")


def select_plan(root, ref):
    d = F.rj(root, ML.DESIGN_REL)
    d["review_subjects"].remove(d["experiment"]["design"]["path"])
    d["review_subjects"].append(ref["path"])
    d["experiment"]["design"] = ref
    F.wj(root, ML.DESIGN_REL, d)
    for path in techlock.REVIEWS["3"][:2]:
        review = F.rj(root, path)
        review["subjects"] = [ref_of(root, f) for f in d["review_subjects"]]
        F.wj(root, path, review)
    checked(root, "G3K")
    lock(root, "3")
    checked(root, "G3")


def through_review(root, extras=None, treatment_n=2000):
    reply = "I agree to randomize the offer before we decide whether to expand."
    chat = F.CHAT2[:1] + [("ask", "lead", "2026-11-09T10:01:00-06:00", "May we randomize the offer?"),
                         ("yes", "stakeholder", "2026-11-09T10:02:00-06:00", reply)] + F.CHAT2[1:]
    with patch.multiple(F, CHAT2=chat, STATEMENTS2=F.STATEMENTS2+[("ST4", "yes", "clarification", reply, None)]):
        F.add_stage2(str(root), str(root.parent/"pin"))
    F.add_feasibility(str(root))
    design(root)
    for gid in ("G1", "G2", "G2F", "G3S", "G3K"):
        checked(root, gid)
    lock(root, "3")
    checked(root, "G3")
    if lock_mode.mode(root) == "SIMULATED":
        techlock.supersede(str(root), "3", "Raise the minimum before assignment")
        p = F.rj(root, PLAN)
        p["sample_size"]["minimum_per_arm"] = dict.fromkeys(E.ARMS, 2200)
        select_plan(root, F.wj(root, PLAN.replace(".json", "_v2.json"), p))
    freeze(root, treatment_n)
    techlock.supersede(str(root), "3", "Freeze outcomes under unchanged plan")
    for gid in ("G2F", "G3S", "G3K"):
        checked(root, gid)
    lock(root, "3")
    checked(root, "G3")
    build(root)
    checked(root, "G4a")
    checked(root, "G4b")
    if extras:
        F.build_r_project(str(root), last=4, extras=extras, first=4)
    F.add_g4c_review(root, decision_fit=dict(rule_ids=["ZERO", "TH1"]))
    review = F.rj(root, ML.REVIEW_REL)
    review["subjects"].append(ref_of(root, PP.OUTPUTS))
    review["experiment_review"] = dict(verdict="accepted", reason="Independent scripts, allocation and locked measures checked")
    F.wj(root, ML.REVIEW_REL, review)
    checked(root, "G4c")


class Experiment(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.root = Path(tmp.name)/"trial"
        prepare(cls.root)

    def test_win(self):
        review = F.rj(self.root, "artifacts/gates/G4c.json")
        state = review["experiment"]
        self.assertEqual(review["experiment_fragility"]["baseline_action"], "win")
        values = F.rj(self.root, PP.OUTPUTS)["decision_inputs"]
        for track in ("ra", "rb"):
            for key, expected in zip(E.FIELDS, (.03, .01024904703, .04975095297)):
                self.assertAlmostEqual(values[track][key], expected, places=10)
        self.assertEqual(state, dict(state="win", reasons=[], breaches=[]))
        with open(self.root/"outputs/sql/experiment.csv") as stream:
            prior = next(r for r in csv.DictReader(stream) if r["measure"] == "prior")
        self.assertAlmostEqual(float(prior["sum_squares"]), 1000 * 100.00001**2, delta=1e-5)
        for stage in ("3", "4"):
            self.assertTrue(all(ok for _, ok, _ in techlock.validate(str(self.root), stage)))

    def copy(self):
        return shutil.copytree(self.root, self.root.parent/self._testMethodName)

    def test_missing_agreement_and_silent_choice(self):
        root = self.copy()
        d = F.rj(root, ML.DESIGN_REL)
        silent = dict(d)
        del silent["experiment"]
        gate = Gate("G3", root)
        E.project_design(gate, silent, "None", SG._valid_causal_design)
        self.assertIn("Experiment: choice recorded", T.failing(gate.result()))
        T._edit_json(root, E.SH.SUBJECT["2"], lambda f: f.pop("experiment_agreement"))
        gate = Gate("G3", root)
        E.project_design(gate, d, "None", SG._valid_causal_design)
        self.assertIn("Experiment: Stakeholder agreement precedes a Stage 1 or 2 lock", T.failing(gate.result()))

    def test_refusal_wrong_speaker_and_late_agreement(self):
        doc = F.rj(self.root, E.SH.SUBJECT["2"])
        lock_doc = F.rj(self.root, E.SH.lock_rel("2"))
        conv = E.SH.Conversation(F.rj(self.root, E.SH.record_rel("2")), {}, "")
        self.assertTrue(E.agreement(doc, conv, lock_doc))
        for change in (dict(speaker="lead"), dict(timestamp=conv.captures["S2-M02"]["timestamp"])):
            with patch.dict(conv.captures["yes"], change):
                self.assertFalse(E.agreement(doc, conv, lock_doc))
        doc["experiment_agreement"]["agreed"] = False
        self.assertTrue(E.agreement(doc, conv, lock_doc))
        self.assertFalse(E.confirmed(Gate("G3", self.root), "2", doc))

    def test_review_and_design_boundaries(self):
        d = F.rj(self.root, ML.DESIGN_REL)
        p = F.rj(self.root, PLAN)
        self.assertTrue(E.contracts(d, d["experiment"], p))
        summary = next(x for x in d["reconciliation"]["outputs"] if x["name"] == E.SUMMARY)
        summary["tolerance"]["relative_tolerance"] = 1e-8
        with self.assertRaises(ValueError):
            E.contracts(d, d["experiment"], p)
        summary["tolerance"] = SUM_TOL
        d["experiment"]["r_only"]["outputs"].append(E.SUMMARY)
        with self.assertRaises(ValueError):
            E.contracts(d, d["experiment"], p)
        self.assertFalse(E.accepted(dict(experiment_review=dict(mode="none", reason="unneeded", verdict="accepted")),
                                    "randomized"))
        d["decision_thresholds"][-1]["value"] = -.1
        with self.assertRaises(ValueError):
            E.mapping(Gate("G3", self.root), d, p)
        with self.assertRaises(ValueError):
            E.complete(p, "A")

    def test_withdrawal_without_replacement(self):
        root = self.copy()
        g = Gate("G4c", root)
        p, o = F.rj(root, PLAN), F.rj(root, PP.OUTPUTS)
        data, rows = E.read_tables(g, p, o)
        counts = E.account(g, p, o, data)
        locks = E.design_locks(g, ref_of(root, PLAN))
        original, restored = sorted(locks)
        self.assertIsNotNone(original[3])
        # Space the receipt events apart to model a gap spanning assignment.
        start = counts[3]
        history = [(start-timedelta(minutes=2), *original[1:3], start-timedelta(minutes=1)),
                   (start+timedelta(minutes=1), *restored[1:])]
        state = E.evaluate(p, counts, rows, E.looks(o), history, o)
        self.assertEqual(state, dict(state="fallback", reasons=["design_locked_late"], breaches=[]))

    def test_only_launch_plan_can_restore_a_win(self):
        root = self.copy()
        techlock.supersede(str(root), "4", "Revisit primary definition")
        techlock.supersede(str(root), "3", "Change primary definition after results")
        p = F.rj(root, PLAN)
        p["primary_metric"]["definition"] = "Any purchase during the study"
        newer = PLAN.replace(".json", "_v2.json")
        ref = F.wj(root, newer, p)
        select_plan(root, ref)
        state = SG.g4c(str(root))["experiment"]
        self.assertEqual(state, dict(state="fallback", reasons=["design_locked_late"], breaches=[]))

        techlock.supersede(str(root), "3", "Restore the plan in force at first assignment")
        select_plan(root, ref_of(root, PLAN))
        self.assertEqual(SG.g4c(str(root))["experiment"]["state"], "win")

    def test_metric_change_breaks_lock(self):
        root = self.copy()
        T._edit_json(root, PLAN, lambda p: p["primary_metric"].update(id="another"))
        self.assertFalse(all(ok for _, ok, _ in techlock.validate(str(root), "3")))

    def test_all_tracks_drop_same_units(self):
        root = self.copy()
        o = F.rj(root, PP.OUTPUTS)
        for impl, refs in o["outputs"].items():
            path = refs[E.SUMMARY]["path"]
            F.wt(root, path, (root/path).read_text().replace("2000", "1990"))
            refs[E.SUMMARY] = ref_of(root, path)
            m = o["provenance"]["manifests"][impl]
            T._edit_json(root, m["path"], lambda x: x.update(outputs=refs))
            m.update(ref_of(root, m["path"]))
        F.wj(root, PP.OUTPUTS, o)
        checked(root, "G4a")
        checked(root, "G4b")
        self.assertIn("Experiment run: every assigned unit accounted for", T.failing(SG.g4c(str(root))))

    def test_unversioned_pin_still_needs_provenance(self):
        root = self.copy()
        self.assertNotIn("workflow_version", F.rj(root, PP.PIN))
        T._edit_json(root, PP.OUTPUTS, lambda o: o.pop("provenance"))
        self.assertIn("Experiment run: execution provenance verified", T.failing(SG.g4c(str(root))))

    def test_wrong_metric_or_cherry_picked_segment(self):
        g = Gate("G4c", self.root)
        o = F.rj(self.root, PP.OUTPUTS)
        p = F.rj(self.root, PLAN)
        summary, rows = [E.read_rows(g, o["outputs"]["ra"][key]) for key in (E.SUMMARY, E.RESULT)]
        primary = next(r for r in rows if r["measure"] == "purchase")
        with patch.dict(primary, measure="switched"):
            with self.assertRaises(ValueError):
                E.layout(p, summary, rows)
        extra = dict(primary, segment="selected")
        with self.assertRaises(ValueError):
            E.layout(p, summary, rows+[extra])
        extra.update(status="exploratory", bar_result="not_applicable")
        _, index = E.layout(p, summary, rows+[extra])
        claims = F.rj(self.root, SG.CLAIMS)["claims"]
        claims[0].update(type="descriptive", quote="Exploratory subgroup", result_row=dict(measure="purchase", segment="selected"))
        self.assertFalse(E.findings(claims, "J2", index, "purchase", dict(reasons=["inconclusive"]), o["outputs"]["ra"][E.RESULT]))

    def test_peeked_win_rejected_at_precheck(self):
        root = self.copy()
        o = F.rj(root, PP.OUTPUTS)
        o["experiment_looks"].append(dict(o["experiment_looks"][0], at=now().isoformat()))
        F.wj(root, PP.OUTPUTS, o)
        self.assertEqual(SG.g4c(str(root))["experiment"]["reasons"], ["peeked"])
        self.assertIn("Experiment finish: recommendation follows the experiment state", T.failing(SG.g5p(str(root))))

    def test_wrong_interval_and_unplanned_arm(self):
        g = Gate("G4c", self.root)
        p = F.rj(self.root, PLAN)
        o = F.rj(self.root, PP.OUTPUTS)
        data, rows = E.read_tables(g, p, o)
        counts = E.account(g, p, o, data)
        rows["purchase", "all"]["upper"] = 1
        with self.assertRaisesRegex(ValueError, "interval differs"):
            E.evaluate(p, counts, rows, E.looks(o), E.design_locks(g, ref_of(self.root, PLAN)), o)
        p["arms"][1]["value"] = "other"
        with self.assertRaisesRegex(ValueError, "Unknown arm"):
            E.assignments(g, p, o)

    def test_external_census_requires_review(self):
        root = self.copy()
        o = F.rj(root, PP.OUTPUTS)
        p = F.rj(root, PLAN)
        g = Gate("G4c", root)
        _, start, end, _ = E.assignments(g, p, o)
        T._edit_json(root, E.MANIFEST, lambda m: m["database"].update(engine="external"))
        rows = E.read_rows(g, o["outputs"]["sql"][E.SUMMARY])
        for row in rows:
            row.update(source_assigned=2000, source_distinct=4000, source_invalid=0,
                       first_assigned_at=start.isoformat(), last_assigned_at=end.isoformat())
        T._wcsv(root, "audit.csv", rows[0].keys(), [r.values() for r in rows])
        o["outputs"]["sql"][E.SUMMARY] = ref_of(root, "audit.csv")
        review = F.rj(root, ML.REVIEW_REL)
        for approved in (False, True):
            review["experiment_review"]["sql_assignment_confirmed"] = approved
            g = Gate("G4c", root)
            E.project_execution(g, F.rj(root, ML.DESIGN_REL), o, review)
            self.assertEqual("Experiment run: external census reviewed" in T.failing(g.result()), not approved)
            self.assertEqual(g.extra["experiment_assignment_source"], "reviewed_sql")

    def test_srm_rejects_causal_win(self):
        root = self.root.parent/"srm"
        through_review(root, treatment_n=1700)
        result = F.rj(root, "artifacts/gates/G4c.json")
        self.assertEqual(result["experiment"], dict(state="fallback", reasons=["srm"], breaches=[]))
        ledger(root)
        failed = T.failing(SG.g5p(str(root)))
        self.assertIn("Experiment finish: recommendation follows the experiment state", failed)
        self.assertIn("Experiment finish: findings use the locked primary result", failed)

    def test_simulated_withdrawn_plan_cannot_win_after_results(self):
        root = self.root.parent/"simulation"
        F.wj(root, "run_start.json", dict(simulation_mode=True))
        capture = F.add_conversation

        def simulated(project, stage, chat, statements, cid, quote):
            messages = [(*r[:3], lock_mode.SIM_LOCK if r[0] == cid else r[3]) for r in chat]
            capture(project, stage, messages, statements, cid, lock_mode.SIM_LOCK)

        with patch.object(F, "add_conversation", simulated):
            through_review(root)
        result = F.rj(root, "artifacts/gates/G4c.json")
        self.assertEqual(result["mode"], "SIMULATED")
        self.assertEqual(result["experiment"], dict(state="fallback", reasons=["underpowered"], breaches=[]))
        ledger(root)
        claims = F.rj(root, SG.CLAIMS)["claims"]
        d = F.rj(root, ML.DESIGN_REL)
        gate = Gate("G5P", root)
        E.finish_checks(gate, d, claims, {})
        self.assertIn("Experiment finish: recommendation follows the experiment state", T.failing(gate.result()))
        claims[1]["trace"].update(applied_branch="fallback", action="hold")
        gate = Gate("G5P", root)
        E.finish_checks(gate, d, claims, dict(report="The study was underpowered."))
        self.assertEqual(gate.result()["result"], "PASS", T.failing(gate.result()))

        techlock.supersede(str(root), "3", "Restore the withdrawn lower minimum after results")
        select_plan(root, ref_of(root, PLAN))
        state = SG.g4c(str(root))["experiment"]
        self.assertEqual(state, dict(state="fallback", reasons=["design_locked_late"], breaches=[]))


def scenario(p, sizes=(2000, 2000), events=(200, 260), refunds=(40, 44), prior=None,
             missing=0, looks=1, late=False):
    start = now()-timedelta(minutes=5)
    counts = dict(zip(E.ARMS, sizes))
    stats, rows = {}, {}
    level = p["analysis"]["interval_level"]
    if p["stopping"]["kind"] == "sequential":
        level = p["stopping"]["looks"][looks-1]["interval_level"]
    for key, totals in [("purchase", events), ("refund", refunds), ("prior", prior or [n//2 for n in sizes])]:
        for i, arm in enumerate(E.ARMS):
            n = sizes[i] - (missing if i == 1 and key == "purchase" else 0)
            x = totals[i]/n
            stats[key, "all", arm] = (n, x, x*(1-x))
        if key == "prior":
            continue
        values = E.interval([stats[key, "all", a] for a in E.ARMS], "binary", level)
        rows[key, "all"] = dict(values, method=METHOD, interval_level=level,
                                bar_result=E.bar(p, values) if key == "purchase" else "not_applicable")
    o = dict(decision_inputs=dict.fromkeys(("ra", "rb"), rows["purchase", "all"]))
    times = [start+timedelta(seconds=i) for i in range(looks)]
    return E.evaluate(p, (counts, counts, stats, start, start, [counts]*(looks-1)), rows, times,
                      [(now() if late else start-timedelta(days=1), 1, True)], o)


class Decisions(unittest.TestCase):
    def test_planted_fallbacks(self):
        for reason, change in [
                ("srm", dict(sizes=(2000, 1700), events=(200, 221))),
                ("underpowered", dict(sizes=(600, 600), events=(60, 96))),
                ("balance", dict(prior=(500, 1300))), ("outcomes_incomplete", dict(missing=5)),
                ("peeked", dict(looks=2)), ("design_locked_late", dict(late=True)),
                ("inconclusive", dict(events=(200, 210)))]:
            with self.subTest(reason=reason):
                self.assertEqual(scenario(plan(), **change), dict(state="fallback", reasons=[reason], breaches=[]))
        self.assertEqual(scenario(dict(plan(), timing="already_run"))["state"], "fallback")

    def test_assignment_outside_window_is_not_peeking(self):
        p = plan()
        p["stopping"]["planned_start"] = now().isoformat()
        self.assertEqual(scenario(p)["reasons"], ["assignment_outside_window"])

    def test_guardrails_and_disclosure(self):
        p = plan()
        result = scenario(p, refunds=(40, 70))
        self.assertEqual(result, dict(state="fallback", reasons=["guardrail:refund"], breaches=["refund"]))
        p["guardrails"][0]["on_breach"] = "report"
        result = scenario(p, refunds=(40, 70))
        self.assertEqual(result["state"], "win")
        self.assertFalse(E.disclosures(p, result, dict(report="Win")))
        self.assertFalse(E.disclosures(p, result, dict(report="No breach in Refunds")))
        self.assertTrue(E.disclosures(p, result, dict(report="Breach: Refunds")))
        self.assertTrue(E.disclosures(p, result, dict(report="- **Breach:** Refunds.")))
        self.assertFalse(scenario(p, refunds=(240, 260))["breaches"])

    def test_loss_direction_and_small_imbalance(self):
        p = plan()
        self.assertEqual(scenario(p, events=(200, 140))["state"], "loss")
        p["primary_metric"]["higher_is_better"] = False
        self.assertEqual(scenario(p, events=(200, 140))["state"], "win")
        self.assertFalse(E.imbalance([(20, .4, .24), (20, .5, .25)], p["balance"]))

    def test_power_and_stopping(self):
        p = plan()
        self.assertTrue(E.power(p))
        p["thresholds"]["ZERO"] = .02
        with self.assertRaises(ValueError):
            E.power(p)
        p = plan()
        p["stopping"].update(kind="sequential", looks=[dict(min_units=1000, interval_level=.975),
                                                        dict(min_units=2000, interval_level=.975)])
        self.assertTrue(E.stopping(p))
        self.assertEqual(scenario(p, looks=2)["state"], "win")
        p["stopping"]["looks"][0]["interval_level"] = .95
        self.assertFalse(E.stopping(p))
        self.assertEqual(len(E.looks(dict(experiment_looks=[dict(purpose=k, at=now().isoformat(), by="reviewer")
                                                            for k in ("safety", "effect")]))), 1)

    def test_welch(self):
        self.assertAlmostEqual(E.t_critical(.95, 10000000), 1.959964222, places=8)
        values = E.interval([(5, 3, 2.5), (5, 5, 2.5)], "continuous", .95)
        self.assertAlmostEqual(values["estimate"], 2)
        self.assertAlmostEqual(values["lower"], -.306004135, places=8)
        self.assertAlmostEqual(values["upper"], 4.306004135, places=8)
