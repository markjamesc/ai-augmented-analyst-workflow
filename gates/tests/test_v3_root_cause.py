"""Synthetic project checks, independent tidyverse and SQLite builds."""
from contextlib import closing
from copy import deepcopy
import csv
from datetime import date, timedelta
from pathlib import Path
import shutil
import sqlite3
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from gates import experiment as E, lock_mode, ml_branch as ML, project_provenance as PP
from gates import root_cause as RC, stage_gates as SG, techlock
from gates.common import Gate, ref_of
from gates.tests import fixture_project as F, test_ml_branch as T
from gates.tests.test_v3_experiment import lock
from gates.tests.test_v3_ml_verification import checked

PLAN = "artifacts/stage3/root_cause_plan.json"
HEADER = ["id", "bucket", "device", "channel", "converted"]
RESULT = ["dimension", "value"] + RC.BASES + RC.EFFECTS + ["status"]
COVERAGE = ["period", "bucket", "records", "unknown", "numerator", "denominator"]
CREATE = "CREATE TABLE sessions(id INTEGER PRIMARY KEY, bucket TEXT, device TEXT, channel TEXT, converted INT)"


def plan():
    return dict(metric=dict(id="conversion", definition="Converted sessions over known sessions by UTC date",
                            kind="ratio", direction="decrease"),
                periods=dict(grain="day", baseline=dict(start="2026-01-15", end="2026-01-28", basis="Prior fortnight"),
                             comparison=dict(start="2026-01-29", end="2026-02-11", basis="Launch fortnight"),
                             check=dict(start="2026-01-01", end="2026-01-14", basis="Earlier fortnight")),
                dimensions=[dict(id=k, definition="Recorded session "+k) for k in ("device", "channel")],
                explanations=[
                    dict(id="E1", statement="Mobile checkout friction", branch="mobile",
                         predicts=[dict(dimension="device", value="mobile", component="rate")]),
                    dict(id="E2", statement="Paid traffic mix", branch="paid",
                         predicts=[dict(dimension="channel", value="paid", component="mix")]),
                    dict(id="E3", statement="Competitor promotion", untestable_reason="No market observations")],
                method="midpoint_mix_rate", min_contribution=dict(threshold="BAR", value=.02),
                data_checks=dict(min_records=1, max_unknown_share=.05, max_volume_shift=.2, on_volume_shift="fallback"),
                causal_claim=dict(supported=False, reason="Observational sessions"))


def sessions(missing):
    for day in range(38 if missing else 42):
        bucket = (date(2026, 1, 1) + timedelta(days=day)).isoformat()
        for i in range(100):
            device = "mobile" if i < 50 else "desktop"
            converted = i % 50 < (2 if day >= 28 and device == "mobile" else 5)
            yield day*100+i, bucket, device, "paid" if (i+day) % 2 else "organic", int(converted)


def design(root, missing):
    F.add_stage3(root)
    snap = root/"data/snapshot.sqlite"
    with closing(sqlite3.connect(snap)) as db:
        db.execute(CREATE)
        db.executemany("INSERT INTO sessions VALUES (?,?,?,?,?)", sessions(missing))
        db.commit()
    manifest = F.rj(root, E.MANIFEST)
    manifest["database"]["snapshot"].update(sha256=F.sha(snap))
    F.wj(root, E.MANIFEST, manifest)
    F.review(root, "artifacts/stage3/reviews/risk_reviewer_source_gates.json", "risk_reviewer",
             [E.MANIFEST] + [x["sql"]["path"] for x in manifest["gates"]])
    d = F.rj(root, ML.DESIGN_REL)
    d["root_cause"] = dict(mode="decompose", rule="J2", design=F.wj(root, PLAN, plan()))
    d["review_subjects"].append(PLAN)
    d["decision_rule"]["branches"].update(mobile="expand", paid="hold", unexplained="hold")
    d["decision_thresholds"].append(dict(id="BAR", value=.02, statement="Minimum conversion contribution"))
    example = []
    for day, desktop, mobile in [("2026-01-15", 50, 5), ("2026-01-29", 25, 3)]:
        for i in range(100):
            success = i < desktop//5 or desktop <= i < desktop+mobile
            example.append((len(example), day, "desktop" if i < desktop else "mobile", "paid", int(success)))
    T._wcsv(root, "fixtures/example.csv", HEADER + ["amount"], [(*row, 1) for row in example])
    T._wcsv(root, "fixtures/gap.csv", HEADER + ["amount"], [(1, "2026-01-01", "mobile", "paid", 1, 1)])
    T._wcsv(root, "fixtures/example_result.csv", RESULT, [
        ("device", "desktop", 10, 50, 5, 25, -.02125, 0, -.02125, "locked"),
        ("device", "mobile", 5, 50, 3, 75, -.01125, -.0375, -.04875, "locked"),
        ("all", "all", 15, 100, 8, 100, 0, -.07, -.07, "locked")])
    T._wcsv(root, "fixtures/gap_result.csv", COVERAGE, [
        ("check", "2026-01-01", 1, 0, 1, 1), ("check", "2026-01-02", 0, 0, 0, 0)])
    for name, fid, file, header, fields in [(RC.RESULT, "F-RC-R", "example", RESULT, RC.BASES+RC.EFFECTS),
                                            (RC.COVERAGE, "F-RC-D", "gap", COVERAGE, RC.COUNTS)]:
        opts = dict(keys=header[:2], tolerance=dict(fields=fields, absolute_tolerance=1e-9, relative_tolerance=0,
                                                    rounding_reason="Floating point decomposition"))
        d["reconciliation"]["outputs"].append(dict(name=name, **opts))
        d["fixtures"].append(dict(id=fid, input=ref_of(root, "fixtures/"+file+".csv"),
                                  worked_answer=ref_of(root, "fixtures/"+file+"_result.csv"),
                                  applies_when_fails=file == "gap", **opts))
    rule = deepcopy(d["judgment_rules"][0])
    rule.update(id="J2", kind="contribution", rule="Compare centered effects with the contribution threshold.",
                applies_when=[dict(condition="Complete windows and stable definitions", output=k)
                              for k in (RC.COVERAGE, RC.RESULT)], fixtures=["F-RC-R", "F-RC-D"])
    d["judgment_rules"].append(rule)
    F.wj(root, ML.DESIGN_REL, d)
    for path, role in ((E.COMPARE, "second_designer"), (techlock.REVIEWS["3"][1], "risk_reviewer")):
        F.review(root, path, role, d["review_subjects"])
    T._edit_json(root, E.COMPARE, lambda r: r.update(root_cause_review=dict(
        mode="decompose", verdict="accepted", reason="Independent choice of launch and prior windows")))


def census(end):
    return f"""WITH RECURSIVE days(bucket) AS (
      SELECT '2026-01-01' UNION ALL SELECT date(bucket,'+1 day') FROM days WHERE bucket < '{end}')
    SELECT CASE WHEN bucket < '2026-01-15' THEN 'check' WHEN bucket < '2026-01-29' THEN 'baseline'
      ELSE 'comparison' END, bucket, count(id), count(id)-count(converted), coalesce(sum(converted),0),
      count(converted) FROM days LEFT JOIN sessions USING(bucket) GROUP BY bucket"""


def breakdown(groups):
    cells = " UNION ALL ".join(f"SELECT '{key}' dimension, {key} value, * FROM sessions" for key in groups)
    return f"""WITH cells AS ({cells} UNION ALL SELECT 'all','all',* FROM sessions),
    counts AS (SELECT dimension, value,
      sum(CASE WHEN bucket < '2026-01-29' THEN converted END) a,
      count(CASE WHEN bucket < '2026-01-29' THEN converted END) b,
      sum(CASE WHEN bucket >= '2026-01-29' THEN converted END) c,
      count(CASE WHEN bucket >= '2026-01-29' THEN converted END) d
      FROM cells WHERE bucket >= '2026-01-15' GROUP BY dimension,value),
    effects AS (SELECT s.*, (1.0*s.d/t.d-1.0*s.b/t.b)*
      (1.0*s.a/s.b+1.0*s.c/s.d-1.0*t.a/t.b-1.0*t.c/t.d)/2 mix,
      (1.0*s.b/t.b+1.0*s.d/t.d)*(1.0*s.c/s.d-1.0*s.a/s.b)/2 rate
      FROM counts s JOIN counts t ON t.dimension='all')
    SELECT *,mix+rate,'locked' FROM effects"""


def build(root):
    F.add_stage4_outputs(root)
    out = F.rj(root, PP.OUTPUTS)
    manifests = {}
    snap = root/"data/snapshot.sqlite"
    before = F.sha(snap)
    for impl in PP.IMPLEMENTATIONS:
        folder = "outputs/"+impl
        work = root/folder
        sources = ["example.csv", "gap.csv"]
        for name in sources:
            shutil.copyfile(root/"fixtures"/name, work/name)
        with closing(sqlite3.connect(snap.as_uri()+"?mode=ro", uri=True)) as db:
            if impl == "sql":
                for name, query, header in [("coverage", census("2026-02-11"), COVERAGE),
                                             ("result", breakdown(["device", "channel"]), RESULT),
                                             ("example_result", breakdown(["device"]), RESULT),
                                             ("gap_result", census("2026-01-02"), COVERAGE)]:
                    sources.append(name+".sql")
                    F.wt(work, name+".sql", query)
                    if name.endswith("_result"):
                        with closing(sqlite3.connect(":memory:")) as fx, open(work/name.replace("_result", ".csv")) as fh:
                            fx.execute(CREATE)
                            fx.executemany("INSERT INTO sessions VALUES (:id,:bucket,:device,:channel,:converted)",
                                           csv.DictReader(fh))
                            T._wcsv(work, name+".csv", header, fx.execute(query))
                    else:
                        T._wcsv(work, name+".csv", header, db.execute(query))
                trace = "Read-only census and conditional aggregation"
            else:
                sources.extend(["sessions.csv", "config.R", impl+".R"])
                for name in sources[-2:]:
                    shutil.copyfile(Path(F.HERE)/"r/root_cause_e2e"/name, work/name)
                T._wcsv(work, "sessions.csv", HEADER, db.execute("SELECT * FROM sessions"))
                run = subprocess.run([F.rscript(), impl+".R"], cwd=work, capture_output=True, text=True)
                if run.returncode:
                    raise AssertionError(run.stderr)
                trace = run.stderr+" exit 0"
        live, fixtures = out["outputs"][impl], out["fixtures"][impl]
        for refs, key, file in [(live, RC.COVERAGE, "coverage"), (live, RC.RESULT, "result"),
                                (fixtures, "F-RC-D", "gap_result"), (fixtures, "F-RC-R", "example_result")]:
            refs[key] = ref_of(root, folder+"/"+file+".csv")
        F.wt(work, "trace.txt", before+" "+trace)
        assert F.sha(snap) == before
        m = T.manifest(root, impl, [folder+"/"+s for s in sources], folder+"/trace.txt")
        m.update(outputs=live, fixtures=fixtures, mode=lock_mode.mode(root))
        manifests[impl] = F.wj(root, folder+"/manifest.json", m)
    out["provenance"] = dict(execution_id="execution", manifests=manifests)
    F.wj(root, PP.OUTPUTS, out)


def ledger(root, fallback=False):
    for path, body in F.DELIVERABLES.items():
        F.wt(root, path, body)
    F.claims_ledger(root)
    claims = F.rj(root, SG.CLAIMS)["claims"]
    ev = ref_of(root, "outputs/ra/result.csv")
    quote = "Mobile rate was a likely contributor at -0.03."
    lines = "Explanation E1: supported\nExplanation E2: weakened\nExplanation E3: undetermined\nThese are not proven causes."
    if fallback:
        quote = "Coverage is incomplete."
        lines = "Result: unexplained\nmissing_data\n"+"\n".join(f"Explanation E{i}: undetermined" for i in range(1, 4))
    F.wt(root, "stage5-evidence.md", quote+"\n"+lines+"\n")
    claims[0].update(rule="J2", quote=quote, result_rows=[dict(dimension="device", value="mobile")],
                     ground=dict(type="record", ref=ev["path"]), evidence=[ev])
    action = "hold" if fallback else "expand"
    claims[1].update(quote="Decision: "+action+".", evidence=[ev])
    claims[1]["trace"].update(applied_branch="unexplained" if fallback else "mobile", action=action,
                              condition=dict(statement=quote, status="met", evidence=[ev]))
    if fallback:
        claims[1]["trace"].update(alternative="expand", alternative_why="The mobile branch would expand.")
    F.wt(root, "stage5-decision.md", claims[1]["quote"]+" TH1 10. BAR 0.02.\n")
    F.claims_ledger(root, claims)
    return claims


def prepare(root, extras, missing=False):
    brief = F.BRIEF + "Report conversion contributions of at least 0.02.\n"
    numbers = ("Numbers: Above 10", "Numbers: Above 10 and contribution at least 0.02")
    chat = [(*row[:3], row[3].replace(*numbers)) for row in F.CHAT1]
    with patch.multiple(F, BRIEF=brief, CHAT1=chat, ADVISOR_ROUND=F.ADVISOR_ROUND.replace(*numbers)):
        F.add_stage2(str(root), str(root.parent/"pin"))
    F.add_feasibility(str(root))
    design(root, missing)
    for gid in ("G1", "G2", "G2F", "G3S", "G3K"):
        checked(root, gid)
    lock(root, "3")
    checked(root, "G3")
    build(root)
    checked(root, "G4a")
    checked(root, "G4b")
    F.build_r_project(str(root), last=4, extras=extras, first=4)
    F.add_g4c_review(root, decision_fit=dict(rule_ids=["TH1", "BAR"]))
    review = F.rj(root, ML.REVIEW_REL)
    review["subjects"].append(ref_of(root, PP.OUTPUTS))
    review["root_cause_review"] = dict(verdict="accepted", reason="Stable coding and windows", definitions_stable=True)
    F.wj(root, ML.REVIEW_REL, review)
    checked(root, "G4c")
    checked(root, "G4d")
    lock(root, "4")


class RootCause(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.root = Path(tmp.name)/"change"
        cls.extras = deepcopy(F.EXTRAS)
        decision = cls.extras["stage1_decision.json"]
        decision["limits"] = ["Snapshot window only"]
        decision["agreed_question"] += " Which contributions of at least 0.02 explain a conversion decline?"
        cls.extras["stage2_framing.json"]["analytical_question"] = decision["agreed_question"]
        F.build_r_project(str(cls.root), last=3, extras=cls.extras)
        cls.sim = shutil.copytree(cls.root, cls.root.parent/"simulation")
        prepare(cls.root, cls.extras)
        ledger(cls.root)
        checked(cls.root, "G5P")

    def test_planted(self):
        state = F.rj(self.root, "artifacts/gates/G4c.json")["root_cause"]
        self.assertEqual(state, dict(state="mobile", leading="E1", reasons=[], flags=[], total_change=-.03,
            contributors=[dict(dimension="device", value="mobile", component="rate", effect=-.03)],
            explanations=dict(E1="supported", E2="weakened", E3="undetermined")))
        for stage in ("3", "4"):
            self.assertTrue(all(ok for _, ok, _ in techlock.validate(str(self.root), stage)))
        with open(self.root/"outputs/ra/result.csv") as fh:
            self.assertEqual([float(r["rate_effect"]) for r in csv.DictReader(fh)
                              if r["dimension"] == "channel"], [-.015, -.015])

    def copy(self):
        return shutil.copytree(self.root, self.root.parent/self._testMethodName)

    def test_missing_dates_simulated(self):
        root = self.sim
        F.wj(root, "run_start.json", dict(simulation_mode=True))
        capture = F.add_conversation

        def simulated(project, stage, chat, statements, cid, quote):
            messages = [(*r[:3], lock_mode.SIM_LOCK if r[0] == cid else r[3]) for r in chat]
            capture(project, stage, messages, statements, cid, lock_mode.SIM_LOCK)

        with patch.object(F, "add_conversation", simulated):
            prepare(root, self.extras, True)
        rec = F.rj(root, "artifacts/gates/G4c.json")
        self.assertEqual(rec["mode"], "SIMULATED")
        state = rec["root_cause"]
        self.assertEqual((state["state"], state["reasons"], state["contributors"]), ("unexplained", ["missing_data"], []))
        ledger(root)
        errors = T.failing(SG.g5p(str(root)))
        self.assertIn(RC.FINISH+"recommendation follows the root-cause state", errors)
        self.assertIn(RC.FINISH+"contributors labeled and supported", errors)
        ledger(root, True)
        checked(root, "G5P")

    def alter(self, key, mutate):
        root = self.copy()
        out = F.rj(root, PP.OUTPUTS)
        for impl, refs in out["outputs"].items():
            path = refs[key]["path"]
            with open(root/path) as fh:
                rows = list(csv.DictReader(fh))
            mutate(rows)
            T._wcsv(root, path, list(rows[0]), [list(r.values()) for r in rows])
            refs[key] = ref_of(root, path)
            m = out["provenance"]["manifests"][impl]
            T._edit_json(root, m["path"], lambda x: x.update(outputs=refs))
            m.update(ref_of(root, m["path"]))
        F.wj(root, PP.OUTPUTS, out)
        checked(root, "G4a")
        checked(root, "G4b")
        review = F.rj(root, ML.REVIEW_REL)
        review["subjects"] = [ref_of(root, r["path"]) for r in review["subjects"]]
        F.wj(root, ML.REVIEW_REL, review)
        return SG.g4c(str(root))

    def test_wrong_sum(self):
        rec = self.alter(RC.RESULT, lambda rows: next(r for r in rows if r["value"] == "mobile").update(contribution=0))
        self.assertIn(RC.RUN+"contributions reconcile to the total change", T.failing(rec))

    def test_wrong_method(self):
        rec = self.alter(RC.RESULT, lambda rows: next(r for r in rows if r["value"] == "mobile").update(
            mix_effect=.01, rate_effect=-.04))
        self.assertEqual(T.failing(rec), {RC.RUN+"contributions follow the locked method", RC.RUN+"locked inputs"})

    def test_locked_addition(self):
        rec = self.alter(RC.RESULT, lambda rows: rows.extend([dict(r, dimension="new") for r in rows
                                                              if r["dimension"] == "device"]))
        self.assertIn(RC.RUN+"locked dimensions only", T.failing(rec))

    def test_exploratory(self):
        rec = self.alter(RC.RESULT, lambda rows: rows.extend([dict(r, dimension="new", status="exploratory")
                                                              for r in rows if r["dimension"] == "device"]))
        self.assertEqual(T.failing(rec), set())
        self.assertEqual(rec["root_cause"], F.rj(self.root, "artifacts/gates/G4c.json")["root_cause"])

    def test_cherry_picked(self):
        def shift(rows):
            for r in rows:
                if r["period"] == "baseline":
                    r["bucket"] = (date.fromisoformat(r["bucket"])-timedelta(days=7)).isoformat()
        rec = self.alter(RC.COVERAGE, shift)
        self.assertIn(RC.RUN+"locked periods covered", T.failing(rec))

    def test_no_provenance(self):
        root = self.copy()
        T._edit_json(root, PP.OUTPUTS, lambda o: o.pop("provenance"))
        self.assertIn(RC.RUN+"execution provenance verified", T.failing(SG.g4c(str(root))))

    def test_late_relock_and_restore(self):
        root = self.copy()
        techlock.supersede(str(root), "4", "Review new dimension")
        p = plan()
        p["dimensions"].append(dict(id="region", definition="Session region"))
        for ref, expected in [(F.wj(root, PLAN.replace(".json", "_v2.json"), p), True), (ref_of(root, PLAN), False)]:
            techlock.supersede(str(root), "3", "Change selected plan")
            d = F.rj(root, ML.DESIGN_REL)
            d["review_subjects"].remove(d["root_cause"]["design"]["path"])
            d["root_cause"]["design"] = ref
            d["review_subjects"].append(ref["path"])
            F.wj(root, ML.DESIGN_REL, d)
            for path in techlock.REVIEWS["3"][:2]:
                review = F.rj(root, path)
                review["subjects"] = [ref_of(root, f) for f in d["review_subjects"]]
                F.wj(root, path, review)
            checked(root, "G3K")
            lock(root, "3")
            checked(root, "G3")
            self.assertEqual(RC.timing(Gate("G4c", root), ref)["late"], expected)

    def test_causal_overclaim(self):
        root = self.copy()
        for kind in ("descriptive", "causal"):
            claims = ledger(root)
            quote = "Mobile checkout caused the drop."
            claims[0].update(type=kind, quote=quote)
            F.wt(root, "stage5-evidence.md", quote+"\n"+(root/"stage5-evidence.md").read_text())
            F.claims_ledger(root, claims)
            self.assertIn(RC.FINISH+"no causal overclaim", T.failing(SG.g5p(str(root))))

    def test_threshold_keys(self):
        d = F.rj(self.root, ML.DESIGN_REL)
        bar = next(row for row in d["decision_thresholds"] if row["id"] == "BAR")
        value = bar.pop("value")
        for key in ("value", "number"):
            bar[key] = value
            self.assertEqual(RC.checklist(Gate("G3", self.root), d, d["root_cause"]["design"]), plan())
            del bar[key]
        bar["number"] = .03
        with self.assertRaisesRegex(ValueError, "positive decision threshold"):
            RC.checklist(Gate("G3", self.root), d, d["root_cause"]["design"])

    def test_design_checks(self):
        root = self.copy()
        d = F.rj(root, ML.DESIGN_REL)

        def failures(mode="None"):
            g = Gate("G3", root)
            RC.project_design(g, d, mode, SG._valid_causal_design)
            return T.failing(g.result())

        for mode in ("A", "B"):
            self.assertIn("Root cause: runs alone", failures(mode))
        d["experiment"] = dict(mode="randomized")
        self.assertIn("Root cause: runs alone", failures())
        del d["experiment"]
        key = "Root cause: checklist complete"
        d["root_cause"].pop("design")
        self.assertIn(key, failures())
        for field in plan():
            p = plan()
            del p[field]
            d["root_cause"]["design"] = F.wj(root, PLAN, p)
            self.assertIn(key, failures(), field)
        for edit in [dict(basis=" "), dict(end="2026-01-29")]:
            p = plan()
            p["periods"]["baseline"].update(edit)
            d["root_cause"]["design"] = F.wj(root, PLAN, p)
            self.assertIn(key, failures())
        d["root_cause"]["design"] = F.wj(root, PLAN, plan())
        label = "Second Designer compare root-cause choice"
        for mode in ("decompose", "none"):
            if mode == "none":
                d["root_cause"] = dict(mode="none", reason="No change question")
            for review in [{}, dict(root_cause_review=dict(mode="wrong", reason="Checked", verdict="accepted"))]:
                F.wj(root, E.COMPARE, review)
                self.assertIn(label, failures())
            F.wj(root, E.COMPARE, dict(root_cause_review=dict(mode=mode, reason="Checked", verdict="accepted")))
            self.assertEqual(failures(), set())


class Arithmetic(unittest.TestCase):
    def test_off(self):
        g = Gate("G3", ".")
        RC.project_design(g, {}, None, None)
        RC.project_execution(g, {}, None, None)
        RC.finish_checks(g, {}, None, None)
        self.assertEqual((g.checks, g.inputs, g.extra), ([], [], {}))

    def test_known_cases(self):
        for kind, rows in [
            ("ratio", [[10, 100, 10, 100, 0, 0, 0], [10, 100, 10, 50, -.025, .075, .05],
                       [0, 0, 0, 50, -.05, 0, -.05]]),
            ("total", [[60, 3, 40, 2, 0, 0, 0], [30, 3, 10, 2, 0, -5, -5], [30, 3, 30, 2, 0, 5, 5]])]:
            table = dict(zip([RC.ALL, ("group", "a"), ("group", "b")], rows))
            self.assertTrue(RC.reconcile(table, kind))
            self.assertTrue(RC.method(table))

    def test_language(self):
        for quote in ("This does not prove the release caused the drop.", "Root-cause analysis of conversion.",
                      "These are not proven causes.", "Mobile was not the main driver.",
                      "Mobile was not responsible for the drop.", "It didn't drive conversion.",
                      "There is no evidence that the release caused the drop.",
                      "There is no evidence that price and promotion caused the drop.",
                      "Ride-hailing drivers reported delays.",
                      "The fallback applies because coverage is incomplete.",
                      "The fallback was used because coverage is incomplete.",
                      "The fallback is applied because coverage is incomplete.",
                      "Because coverage is incomplete, the fallback applies.",
                      "Hold because coverage is incomplete.",
                      "Use the locked fallback because the check failed.",
                      "The root cause review does not establish why conversion fell."):
            self.assertFalse(RC.asserted(RC.CAUSE, quote))
        for word in ("due to", "because of", "drove", "driven by", "led to", "resulted in", "root cause"):
            self.assertTrue(RC.asserted(RC.CAUSE, "No evidence of release effects. Traffic "+word+" the change."))

        self.assertTrue(RC.asserted(RC.CAUSE, "It does not matter, the release caused the drop."))
        for quote in ("Conversion fell because mobile checkout broke.", "Mobile drives conversion.",
                      "Mobile was not the sole cause of the drop.",
                      "The fallback applies because conversion fell because mobile broke.",
                      "Because prices rose, traffic fell.",
                      "Sales hold because prices fell.",
                      "Because mobile caused the drop, the fallback applies.",
                      "Mobile is the main driver.", "Mobile was responsible for the decline.",
                      "There is no evidence of seasonality and the release caused the drop."):
            self.assertTrue(RC.asserted(RC.CAUSE, quote), quote)

    def test_claim_and_condition_diagnostics(self):
        procedure = "The fallback applies because coverage is incomplete."
        for field in ("quote", "condition"):
            claim = dict(id="C7", type="recommendation", quote=procedure,
                         trace=dict(condition=dict(statement=procedure)))
            self.assertTrue(RC.causal([claim], {}, {}, set()))
            overclaim = "Traffic fell because prices rose."
            if field == "quote":
                claim["quote"] = overclaim
            else:
                claim["trace"]["condition"]["statement"] = overclaim
            with self.assertRaisesRegex(ValueError, "C7.*because"):
                RC.causal([claim], {}, {}, set())

    def test_contributor_labels(self):
        mobile = ("device", "mobile")
        table = {mobile: "locked", ("device", "desktop"): "locked"}

        def check(quote, contributors, value="mobile"):
            claim = dict(type="descriptive", quote=quote, evidence=["result"],
                         result_rows=[dict(dimension="device", value=value)])
            return RC.findings([claim], set(), table, contributors, ["result"])

        for quote in ("Project contributors reviewed the table.", "Mobile is not a likely contributor.", "Mobile was not the main contributor.",
                      "No contributors met the bar.", "There is no evidence mobile was a contributor."):
            self.assertTrue(check(quote, set()))
        for quote in ("Mobile was the main contributor at -0.03.", "Mobile was a contributor.",
                      "Mobile is a likely contributor and desktop is the main contributor."):
            for contributors in (set(), {mobile}):
                with self.assertRaisesRegex(ValueError, "likely contributor"):
                    check(quote, contributors)
        self.assertTrue(check("Mobile is a likely contributor.", {mobile}))
        with self.assertRaisesRegex(ValueError, "verified contributors"):
            check("Desktop is a likely contributor.", {mobile}, "desktop")

    def test_bar_applies_to_each_effect(self):
        p = plan()
        p["min_contribution"]["value"] = .04
        summary = {k: dict(minimum=100, volume=100, unknown=0, n=n, d=100)
                   for k, n in (("baseline", 15), ("comparison", 8))}
        table = {RC.ALL: [15, 100, 8, 100], ("device", "mobile"): [5, 50, 3, 75],
                 ("device", "desktop"): [10, 50, 5, 25]}
        mix, rate, contribution = RC.effects(table["device", "mobile"], table[RC.ALL])
        self.assertAlmostEqual(rate, -.0375)
        self.assertAlmostEqual(mix, -.01125)
        self.assertLess(contribution, -.04)
        self.assertEqual(RC.evaluate(p, summary, table, True, False)["reasons"], ["no_contributor"])

    def test_causal_ground(self):
        p = plan()
        p["causal_claim"] = dict(supported=True, rule="J2")
        rule = dict(id="J2", claim_types=["causal"], causal_design=dict(kind="intervention", basis="Assigned rollout"),
                    applies_when=[dict(output=k) for k in (RC.COVERAGE, RC.RESULT, "balance")])
        d = dict(root_cause=dict(rule="J2"), judgment_rules=[rule])
        self.assertTrue(RC.rules(d, p, SG._valid_causal_design))
        ground = dict(type="locked-rule", ref="J2", applies_when_checked=[RC.COVERAGE, RC.RESULT, "balance"])
        claim = dict(type="causal", rule="J2", ground=ground, result_rows=[dict(dimension="device", value="mobile")])
        cells = {("device", "mobile")}
        self.assertTrue(RC.causal([claim], p, d, cells))
        with self.assertRaises(ValueError):
            RC.causal([claim], p, d, set())
        ground["applies_when_checked"].pop()
        with self.assertRaises(ValueError):
            RC.causal([claim], p, d, cells)
        del rule["causal_design"]
        with self.assertRaises(ValueError):
            RC.rules(d, p, SG._valid_causal_design)

    def test_closed_and_empty_buckets(self):
        p = plan()
        p["closed"] = dict(weekdays=[7], dates=["2026-01-01"], reason="Closed holidays and Sundays")
        p["metric"]["kind"] = "total"
        rows = [dict(period=k, bucket=day, records=int(opened), unknown=0, numerator=int(opened),
                     denominator=int(opened)) for (k, day), opened in RC.calendar(p).items()]
        summary = RC.coverage(p, rows)
        self.assertEqual([summary[k]["d"] for k in ("check", "baseline", "comparison")], [11, 12, 12])
        with self.assertRaises(ValueError):
            RC.coverage(p, rows[1:])
        self.assertEqual(RC.effects([1, 1, 0, 0], [1, 1, 0, 0]), [0, 0, 0])

    def test_missing_days_alone_create_decline(self):
        p = plan()
        p["metric"].update(kind="total", definition="Converted sessions per open day")
        p["data_checks"]["on_volume_shift"] = "report"
        rows = []
        for period, bucket in RC.calendar(p):
            # Every observed day is identical. Only the final week is absent.
            present = bucket < "2026-02-05"
            rows.append(dict(period=period, bucket=bucket, records=100*present, unknown=0,
                             numerator=10*present, denominator=1))
        total = [140, 14, 70, 14, 0, -5, -5]
        table = {RC.ALL: total, ("device", "mobile"): total, ("channel", "paid"): total}
        self.assertTrue(RC.method(table) and RC.reconcile(table, "total"))
        state = RC.evaluate(p, RC.coverage(p, rows), table, True, False)
        self.assertEqual(state["total_change"], -5)
        self.assertEqual(state["reasons"], ["missing_data"])
        self.assertEqual(state["state"], "unexplained")
        self.assertFalse(state["contributors"])

    def test_states_and_flags(self):
        p = plan()
        summary = {k: dict(minimum=100, volume=100, unknown=0, n=7 if k == "comparison" else 10, d=100)
                   for k in ("baseline", "comparison", "check")}
        table = {RC.ALL: [10, 100, 7, 100], ("device", "mobile"): [5, 50, 2, 50], ("channel", "paid"): [5, 50, 3.5, 50]}

        def result(stable=True, late=False):
            return RC.evaluate(p, summary, table, stable, late)

        self.assertEqual(result(late=True)["reasons"], ["plan_locked_late"])
        self.assertEqual(result(False)["reasons"], ["definition_changed"])
        comp = summary["comparison"]
        comp.update(unknown=.2)
        self.assertEqual(result()["reasons"], ["unknown_values"])
        comp.update(unknown=0, volume=200)
        self.assertEqual(result()["reasons"], ["volume_shift"])
        p["data_checks"]["on_volume_shift"] = "report"
        self.assertEqual(result()["flags"], ["volume_shift"])
        comp.update(volume=100, n=10)
        self.assertEqual(result()["reasons"], ["change_not_confirmed"])
        comp.update(n=7)
        summary["check"].update(n=7)
        self.assertEqual(result()["flags"], ["baseline_sensitive"])
        report = "Explanation E1: supported\nExplanation E2: weakened\nExplanation E3: undetermined\nnot proven causes"
        self.assertFalse(RC.disclosures(result(), dict(report=report), []))
        self.assertTrue(RC.disclosures(result(), dict(report=report+"\nbaseline_sensitive"), []))
        table["device", "other"] = table.pop(("device", "mobile"))
        self.assertEqual(result()["reasons"], ["no_candidate_supported"])
        self.assertIn("predicted_value_absent", result()["flags"])
        del table["device", "other"]
        self.assertEqual(result()["reasons"], ["no_contributor"])
