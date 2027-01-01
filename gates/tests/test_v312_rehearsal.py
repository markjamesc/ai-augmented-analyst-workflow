"""Two current-version simulated decisions through the harness CLI."""
import json
import os
import sqlite3
import subprocess
import sys
import unittest
from contextlib import closing
from unittest.mock import patch

from gates import fragility, lineage, lock_mode, review_identity, root_cause as rc
from gates.common import ToolError, sha256_file
from gates.harness import isolation, modes
from gates.harness.files import latest, read, ref
from gates.tests import rehearsal_runtime, test_harness_modes as case
from gates.tests.test_hardened_harness import SyntheticRun
from gates.tests import test_v311_audit as audit
from gates.tests.test_v3_fragility import fixture

RULE = """Consider waiting. Required fields: sessions.converted, sites.region
Chance test: interval excludes zero
Minimum meaningful change: contribution threshold
Root cause mobile: repair
Root cause paid: hold
Root cause unexplained: keep current policy and watch
SIDE_METRIC traffic
## Holds
- Preserve staffing floors."""

WATCH = fragility.normalized(rc.WATCH)


class Rehearsal(SyntheticRun, unittest.TestCase):
    fixture_version = None

    def setUp(self):
        self.workspace()
        subprocess.run(["python3", "-B", "-m", "gates.version_check"], check=True, capture_output=True)
        try:
            isolation.canary(self.home)
        except ToolError as exc:
            if os.environ.get("GATES_REQUIRE_SANDBOX") == "1":
                raise
            print(f"Rehearsing with a test double. This host cannot run Stage 4 of a real run: {exc}", file=sys.stderr)
            tools = {name: dict(path=rehearsal_runtime.__file__, sha256=sha256_file(rehearsal_runtime.__file__),
                                version="test double")
                     for name in ("strace", "bwrap")}
            override = patch.multiple(isolation, canary=lambda root: tools, command=rehearsal_runtime.command)
            override.start()
            self.addCleanup(override.stop)
        self.note.write_text("Minimum contribution 0.02. Signed bar -0.02. Preserve staffing floors.")
        self.spec = case.selection()
        rule = self.spec["decision_rule"]
        rule["fallback"] = rule["branches"]["unexplained"] = rc.WATCH

    def complete(self, stage):
        self.cli("identity", "--stage", stage, "--builder-tool", "builder", "--builder-model", "example")
        self.assertEqual(json.loads(self.cli("gate", stage))["verdict"], "PASS")
        if self._testMethodName == "test_watch":
            self.assertIn("PASS", self.cli("verify", stage))
        if stage == 5:
            # Nobody has needed the Analyst yet. Stage 1 and 2 locks came from the Stakeholder round.
            self.assertEqual([read(latest(self.root / f"stage{n}", "lock.json"))["by"] for n in range(1, 5)],
                             [lock_mode.SIM_LOCK] * 2 + ["parent"] * 2)
            self.assertFalse(list((self.root / "gates").glob("signoff-*")))
            if self._testMethodName == "test_watch":
                self.assertIn("sign-off", self.cli("lock", 5, "--by", lock_mode.SIM_LOCK, "--approval", "Approved", code=2))
            self.cli("signoff-brief")
            self.cli("signoff", "--file", self.put(self.home / "reply", "signed off"))
        actor = "parent" if stage in (3, 4) else lock_mode.SIM_LOCK
        self.cli("lock", stage, "--by", actor, "--approval", "Approved")

    def frame(self, watch):
        db = self.home / "sessions.sqlite"
        with closing(sqlite3.connect(db)) as conn, conn:
            conn.execute(case.example.CREATE)
            rows = list(case.example.sessions(False))
            if watch:
                rows = [(*row[:4], int(row[0] % 50 < 5)) for row in rows]
            conn.executemany("INSERT INTO sessions VALUES (?,?,?,?,?)", rows)
        devices = self.put(self.home / "devices.csv", "device,site\nmobile,A\ndesktop,B\n")
        sites = self.put(self.home / "sites.csv", "site,region\nA,North\nB,\n")
        self.cli("init", "--simulation", "--brief", self.note, "--case-id", "conversion", "--db", db,
                 "--source", f"devices={devices}", "--source", f"sites={sites}")
        self.assertEqual(read(self.root / "run_start.json")["version_check"], "PASS")
        self.put("stage1/stage1_decision.md", RULE)
        self.cli("mode-check", "--spec", self.put(self.home / "draft.json", self.spec))
        self.stakeholder(1)
        self.complete(1)
        self.cli("catalog")
        self.put("stage2/stage2_question.md", "Did mobile conversion fall by day? Check `sites.region`.\nSIDE_METRIC traffic")
        graph = audit.Audited.graph(dict(data=dict(time_basis="bucket"), devices={}, sites={}),
                              [("session", "data", "sessions", "device", "label"),
                               ("device", "devices", "devices", "device", "label"),
                               ("location", "sites", "sites", "site", "label")],
                              ("session", "device", ["device"], "n:1", {}),
                              ("device", "location", ["site"], "1:1", {}))
        self.put(lineage.FAMILY, graph)
        self.cli("lineage")
        self.stakeholder(2)
        self.complete(2)
        self.cli("lineage", "--post-lock")
        self.assertEqual(json.loads(self.cli("feasibility", code=1)),
                         [dict(term="sites.region", failure_type="field_incomplete")])
        self.note.write_text("Region is contextual only.\nFEASIBILITY_ACCEPT sites.region field_incomplete")
        self.stakeholder(2)
        self.complete(2)
        self.cli("lineage", "--post-lock")
        self.assertEqual(json.loads(self.cli("feasibility")), [])

    def design_case(self):
        self.design_files()
        self.put("stage3/fixtures.json", case.fixture_data())
        self.put("stage3/modes.json", self.spec)
        plan = dict(case.example.plan(), chance_test="bucket_jackknife_95", minimum_meaningful_change=.02)
        self.put("stage3/root_cause_plan.json", plan)
        self.put("stage3/stage3_design.md", """Daily conversion by bucket. Preserve staffing floors.
Use mobile rate effect in sorted result order. Region is incomplete and contextual only.
stage4/track_a.sql stage4/run_track_a.py stage4/track_b.R""")
        d = fixture()["declaration"]
        d["rule"] = dict(inputs=dict(effect=dict(unit="number", pointer="/mode_outputs/root_cause_result/4/rate_effect")),
                         branches=[dict(action="repair", when=[dict(input="effect", operator="<=", threshold=-.02)])],
                         otherwise=WATCH)
        d["ranges"][0].update(id="effect", unit="number", lower_change=-.03, upper_change=.03, step=.01)
        self.put("stage3/plausible_ranges.json", d)
        self.cli("mode-check")
        self.cli("sensitivity")
        review = dict(root_cause_review=dict(mode="decompose", verdict="accepted", reason="Windows match launch"))
        self.review(review_identity.subjects(self.root, 3), detail="MODE_REVIEW " + json.dumps(review) + "\n")
        self.complete(3)

    def execute_case(self):
        self.put("stage4/track_a.sql", case.SQL)
        self.put("stage4/run_track_a.py", case.TRACK_A.replace("    result = dict(mode_outputs", """
    for name in ("devices", "sites"):
        db.execute(f"ATTACH DATABASE 'file:input/sources/{name}.sqlite?immutable=1' AS {name}")
    db.execute("CREATE TEMP VIEW sessions AS SELECT s.* FROM main.sessions s "
               "JOIN devices.devices USING(device) JOIN sites.sites USING(site)")
    result = dict(mode_outputs"""))
        self.put("stage4/track_b.R", case.track_b().replace("  DBI::dbDisconnect(db)", """
  DBI::dbDisconnect(db)
  lookup <- function(name) {
    path <- file.path("input", "sources", paste0(name, ".sqlite"))
    conn <- DBI::dbConnect(RSQLite::SQLite(), path, flags = RSQLite::SQLITE_RO)
    on.exit(DBI::dbDisconnect(conn))
    DBI::dbReadTable(conn, name) %>% janitor::clean_names()
  }
  sessions <- sessions %>%
    inner_join(lookup("devices"), by = "device", relationship = "many-to-one") %>%
    inner_join(lookup("sites"), by = "site", relationship = "many-to-one")
"""))
        specs = dict(track_a=dict(cmd=["python3", "stage4/run_track_a.py"], results="a.json"),
                     track_b=dict(cmd=["Rscript", "stage4/track_b.R"], results="b.json"))
        self.put("stage4/runners.json", specs)
        for name, spec in specs.items():
            path = self.root / f"stage4/{name}_result.json"
            proc = subprocess.run(spec["cmd"], cwd=self.root, env=dict(os.environ, HARNESS_LIVE_OUT=str(path)),
                                  capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, proc.stderr)
        review = dict(root_cause_review=dict(definitions_stable=True, verdict="accepted", reason="Same session definition"))
        self.capture_track_review("VERDICT: PASS\nMODE_REVIEW " + json.dumps(review))
        self.complete(4)

    def test_repair(self):
        self.frame(False)
        self.design_case()
        self.execute_case()
        self.finish(False)

    def test_watch(self):
        self.frame(True)
        self.design_case()
        self.execute_case()
        self.finish(True)
        self.assertEqual(json.loads(self.cli("status"))["missing"], [])
        self.assertIn("PASS", self.cli("replay"))

    def finish(self, watch):
        state = modes.outcome(self.root)
        self.assertEqual(state["action"], rc.WATCH if watch else "repair")
        self.cli("fragility")
        d = read(self.root / "stage3/plausible_ranges.json")
        for key, lang, ext, code in (("a", "SQL", "sql", SQL), ("b", "R", "R", R)):
            script = self.put(f"stage5/fragility_track_{key}.{ext}", code)
            source = self.root / f"stage4/track_{key}_result.json"
            inputs = dict(effect="0" if watch else "-0.03")
            result = fragility.replay_sweep(self.root, script, inputs, d)
            self.assertEqual(result["baseline_action"], WATCH if watch else "repair")
            self.assertEqual(result["nearest_changes"][0]["change"], "-0.02" if watch else "0.02")
            self.put(f"stage5/fragility_track_{key}.json", dict(track=key.upper(), language=lang,
                     source=ref(self.root, source), script=ref(self.root, script), inputs=inputs, results=result))
        body, data = case.submission()
        if watch:
            finding, choice = data["mode_claims"]
            finding["quote"] = "The mobile conversion rate was unchanged."
            choice["quote"] = "Operational Action: " + rc.WATCH
            choice["trace"].update(applied_branch="unexplained", action=rc.WATCH)
            data["decision_action"] = rc.WATCH
            body = "\n".join([finding["quote"], choice["quote"], "Result: unexplained",
                              "Explanation E1: undetermined", "Explanation E2: undetermined",
                              "Explanation E3: undetermined", "change_not_confirmed within_chance baseline_sensitive"])
        body += """
Source data confirmed it. Session counts support the comparison.
Source devices confirmed it. Device labels match.
Source sites added nothing. Region coverage is incomplete.
Traffic: unchanged
Preserve staffing floors.
Limits: Observational only. Partial region coverage precludes regional conclusions."""
        self.put("stage5/stage5_conclusion.md", body)
        self.put("stage5/stage5_submission.json", data)
        self.cli("holds")
        self.assertTrue(read(self.root / "stage5/holds.json")["holds"])
        self.review(review_identity.subjects(self.root, 5), stage=5)
        self.complete(5)
        self.assertIn("signoff", read(self.root / "stage5/lock.json"))


# Work in hundredths so that both languages include an exact tie at the threshold.
SQL = """
WITH RECURSIVE rule AS (
 SELECT round(100*json_extract(:inputs,'$.effect')) x,
        round(100*json_extract(:design,'$.rule.branches[0].when[0].threshold')) bar,
        round(100*json_extract(:design,'$.ranges[0].step')) step,
        round(100*json_extract(:design,'$.ranges[0].upper_change')) bound,
        json_extract(:design,'$.rule.branches[0].action') yes,
        json_extract(:design,'$.rule.otherwise') no
), grid(dx) AS (
 SELECT 0 UNION ALL SELECT dx+step FROM grid,rule WHERE dx<bound
), trial AS (
 SELECT *, CASE WHEN x<=bar THEN dx ELSE -dx END delta FROM grid,rule
)
SELECT json_object('baseline_action',iif(x<=bar,yes,no),
 'nearest_change_actions',json_array(iif(x+delta<=bar,yes,no)),
 'nearest_changes',json_array(json_object('change',printf('%.2f',delta/100.0),
 'value',printf('%.2f',(x+delta)/100.0))))
FROM trial WHERE (x<=bar) != (x+delta<=bar) ORDER BY dx LIMIT 1
"""

R = """
suppressPackageStartupMessages(library(dplyr))
design <- jsonlite::read_json("design.json")
effect <- jsonlite::read_json("inputs.json")$effect %>% as.numeric()
branch <- design$rule$branches[[1]]
grid <- design$ranges[[1]]
decide <- function(x) {
  if_else(round(x, 2) <= branch$when[[1]]$threshold, branch$action, design$rule$otherwise)
}
flip <- tibble(change = seq(grid$lower_change, grid$upper_change, by = grid$step)) %>%
  janitor::clean_names() %>%
  mutate(value = effect + change, action = decide(value)) %>%
  filter(action != decide(effect)) %>%
  arrange(abs(change)) %>%
  slice_head(n = 1)
list(baseline_action = jsonlite::unbox(decide(effect)),
     nearest_change_actions = flip$action,
     nearest_changes = list(list(change = jsonlite::unbox(sprintf("%.2f", flip$change)),
                                 value = jsonlite::unbox(sprintf("%.2f", flip$value))))) %>%
  jsonlite::toJSON() %>% cat()
"""


class Ordinary(Rehearsal):
    """The usual run has no analysis mode. This one joins CSV files with the names that real exports carry."""
    test_repair = test_watch = None

    def test_ordinary_decision(self):
        self.note.write_text("Expand at an on-time rate of 80% or more. Otherwise hold steady. Keep two drivers on call.")
        trips = ["Trip.ID,depot,month,Late"]
        trips += [f"{i:03},{'NSEW'[i % 4]},2026-0{5 + i % 2},{int(i < 38)}" for i in range(200)]
        sources = dict(trips="\n".join(trips) + "\n", **{"site-weather": "depot,Temp.C,état\nN,1,a\nS,2,a\nE,3,a\nW,4,a\n"})
        args = [arg for name, body in sources.items()
                for arg in ("--source", f"{name}={self.put(self.home / (name + '.csv'), body)}")]
        self.cli("init", "--simulation", "--brief", self.note, "--case-id", "depots", *args)
        self.put("stage1/stage1_decision.md", "Consider waiting. Expand at 80% or more. Otherwise hold steady.\n"
                 "Required fields: trips.Late, Trip.ID, site-weather.Temp.C (degrees)\nSIDE_METRIC none\n"
                 "## Holds\n- Keep two drivers on call.")
        self.cli("mode-check")
        self.cli("stakeholder", 1, "--file", self.put(self.home / "round", """Frame A [BRIEF] Review expansion at 80% or more.
Recommend A
[STAKEHOLDER] That one. Keep two drivers on call.
Frame: A — Review expansion.
Numbers: 80%; two drivers
Exclusions: None
Confirm to lock: Does this match what you want to lock?"""))
        self.complete(1)
        self.cli("catalog")
        self.put("stage2/stage2_question.md", "What share of trips by month was on time? Check `Late` and `État`.\nSIDE_METRIC none")
        graph = audit.Audited.graph({"trips": dict(time_basis="month"), "site-weather": {}},
                                    [("trip", "trips", "trips", "depot", "label"), ("late", "trips", "trips", "Late", "flag"),
                                     ("weather", "site-weather", "site-weather", "depot", "label"),
                                     ("temperature", "site-weather", "site-weather", "Temp.C", "degrees")],
                                    ("trip", "weather", ["depot"], "n:1", {}))
        self.put(lineage.FAMILY, graph)
        self.cli("lineage")
        self.stakeholder(2)
        self.complete(2)
        self.cli("lineage", "--post-lock")
        self.assertEqual(json.loads(self.cli("feasibility")), [])
        self.assertEqual({r["term"] for r in read(self.root / "gates/feasibility/stage2.json")["terms"]},
                         {"trips.late", "trip.id", "site-weather.temp.c", "état"})

        self.design_files()
        cases = dict(at_limit=([0, 0, 0, 0, 1], 80, "expand"), below=([0, 0, 0, 1], 75, "hold_steady"))
        self.put("stage3/fixtures.json", dict(fixtures=[
            dict(id=key, inputs=flags, expected=dict(rate=rate, action=action)) for key, (flags, rate, action) in cases.items()]))
        self.put("stage3/stage3_design.md", "On-time share of trips by month. Expand at 80% or more. Keep two drivers on call.\n"
                 "stage4/track_a.sql stage4/run_track_a.py stage4/track_b.R")
        d = fixture()["declaration"]
        d["ranges"][0].update(lower_change=-2, upper_change=2)
        self.put("stage3/plausible_ranges.json", d)
        self.cli("sensitivity")
        self.review(review_identity.subjects(self.root, 3))
        self.complete(3)

        self.put("stage4/track_a.sql", ON_TIME_SQL)
        self.put("stage4/run_track_a.py", ON_TIME_PY)
        self.put("stage4/track_b.R", ON_TIME_R)
        specs = dict(track_a=dict(cmd=["python3", "stage4/run_track_a.py"], results="a.json"),
                     track_b=dict(cmd=["Rscript", "stage4/track_b.R"], results="b.json"))
        self.put("stage4/runners.json", specs)
        for name, spec in specs.items():
            path = self.root / f"stage4/{name}_result.json"
            proc = subprocess.run(spec["cmd"], cwd=self.root, env=dict(os.environ, HARNESS_LIVE_OUT=str(path)),
                                  capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(read(path), dict(rate=81, action="expand"))
        self.capture_track_review("VERDICT: PASS")
        self.complete(4)

        self.cli("fragility")
        swap = {"<=bar": ">=bar", "THEN dx ELSE -dx": "THEN -dx ELSE dx", "100*": "10*", "100.0": "10.0", "%.2f": "%.1f",
                "$.effect": "$.rate", "$effect": "$rate", "round(x, 2) <=": "round(x, 1) >="}
        for key, lang, ext, code in (("a", "SQL", "sql", SQL), ("b", "R", "R", R)):
            for before, after in swap.items():
                code = code.replace(before, after)
            script = self.put(f"stage5/fragility_track_{key}.{ext}", code)
            inputs = dict(rate="81")
            result = fragility.replay_sweep(self.root, script, inputs, d)
            self.assertEqual(result, dict(baseline_action="expand", nearest_change_actions=["hold_steady"],
                                          nearest_changes=[dict(change="-1.1", value="79.9")]))
            self.put(f"stage5/fragility_track_{key}.json", dict(
                track=key.upper(), language=lang, source=ref(self.root, self.root / f"stage4/track_{key}_result.json"),
                script=ref(self.root, script), inputs=inputs, results=result))
        self.put("stage5/stage5_conclusion.md", """The on-time rate was 81%, above the 80% bar.
Operational Action: expand
Second source added nothing. Depot weather does not enter the rule.
Keep two drivers on call.
Limits: Observational only. A rate lower by 1.1 points would select hold steady.""")
        self.put("stage5/stage5_submission.json", dict(decision_action="expand"))
        self.cli("holds")
        self.review(review_identity.subjects(self.root, 5), stage=5)
        self.complete(5)
        self.assertEqual(json.loads(self.cli("status"))["missing"], [])


ON_TIME_SQL = """SELECT round(100.0 * sum("Late" = '0') / count(*), 1)
FROM trips JOIN weather."site-weather" USING (depot)"""
ON_TIME_PY = """
import json, os, sqlite3, tempfile
from pathlib import Path

def outcome(rate):
    return dict(rate=rate, action="expand" if rate >= 80 else "hold_steady")

if "HARNESS_FIXTURES" in os.environ:
    rows = json.load(open(os.environ["HARNESS_FIXTURES"]))["fixtures"]
    result = {r["id"]: outcome(round(100 * r["inputs"].count(0) / len(r["inputs"]), 1)) for r in rows}
    output = Path(os.environ["HARNESS_FIXTURE_OUT"]) / "a.json"
else:
    db = sqlite3.connect("file:input/sources/trips.sqlite?immutable=1", uri=True)
    db.execute("ATTACH DATABASE 'file:input/sources/site-weather.sqlite?immutable=1' AS weather")
    with tempfile.TemporaryFile("w+") as scratch:
        scratch.write(str(*db.execute(Path("stage4/track_a.sql").read_text()).fetchone()))
        scratch.seek(0)
        result = outcome(float(scratch.read()))
    output = Path(os.environ["HARNESS_LIVE_OUT"])
output.write_text(json.dumps(result))
"""
ON_TIME_R = """
suppressPackageStartupMessages({
  library(dplyr)
  library(purrr)
})
outcome <- function(trips) {
  trips %>%
    summarise(rate = round(100 * mean(late == 0), 1)) %>%
    mutate(action = if_else(rate >= 80, "expand", "hold_steady")) %>%
    as.list()
}
load_source <- function(name) {
  conn <- DBI::dbConnect(RSQLite::SQLite(), file.path("input", "sources", paste0(name, ".sqlite")), flags = RSQLite::SQLITE_RO)
  on.exit(DBI::dbDisconnect(conn))
  DBI::dbReadTable(conn, name) %>% janitor::clean_names()
}
if (nzchar(Sys.getenv("HARNESS_FIXTURES"))) {
  packet <- jsonlite::read_json(Sys.getenv("HARNESS_FIXTURES"))
  result <- packet$fixtures %>%
    set_names(map_chr(., "id")) %>%
    map(function(item) tibble(late = unlist(item$inputs)) %>% outcome())
  output <- file.path(Sys.getenv("HARNESS_FIXTURE_OUT"), "b.json")
} else {
  result <- load_source("trips") %>%
    inner_join(load_source("site-weather"), by = "depot", relationship = "many-to-one") %>%
    outcome()
  output <- Sys.getenv("HARNESS_LIVE_OUT")
}
jsonlite::write_json(result, output, auto_unbox = TRUE)
"""
