"""Slim mode runs with synthetic SQLite sessions and independent SQL and R tracks."""
import json
import re
import sqlite3
import time
import unittest
from contextlib import closing
from copy import deepcopy
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

from gates import root_cause as rc, review_identity
from gates.common import ToolError, sha256_file
from gates.harness import isolation, modes, tracks
from gates.harness.files import read
from gates.tests import test_v3_root_cause as example
from gates.tests.test_hardened_harness import SyntheticRun


def selection():
    outputs, fixtures = [], []
    for fid, name in modes.FIXTURES.items():
        keys = ["period", "bucket"] if name == rc.COVERAGE else ["dimension", "value"]
        options = dict(keys=keys, tolerance=dict(fields=[] if name == rc.COVERAGE else rc.EFFECTS,
                                                absolute_tolerance=1e-9))
        outputs.append(dict(name=name, **options))
        fixtures.append(dict(id=fid, applies_when_fails=name == rc.COVERAGE, **options))
    return dict(active_modes=["root_cause"], ml_mode="None", status="ready",
                why="Conversion fell after launch and the response depends on the explanation.",
                rejected="No randomized comparison.", root_cause=dict(mode="decompose", rule="contribution"),
                decision_thresholds=[dict(id="BAR", value=.02)],
                decision_rule=dict(branches=dict(mobile="repair", paid="hold", unexplained="hold"), fallback="hold"),
                allowed_claim_types=["finding", "recommendation"],
                judgment_rules=[dict(id="contribution", claim_types=["finding"],
                                     applies_when=[dict(output=x) for x in modes.FIXTURES.values()])],
                fixtures=fixtures, reconciliation=dict(outputs=outputs))


def fixture_data():
    data = [dict(zip(example.HEADER, [i, day, "mobile", "paid", value]))
            for i, (day, value) in enumerate([("2026-01-15", 1), ("2026-01-29", 0)])]
    effects = [dict(zip(example.RESULT, [k, v, 1, 1, 0, 1, 0, -1, -1, "locked"]))
               for k, v in [("all", "all"), ("device", "mobile")]]
    gap = [dict(zip(example.COVERAGE, ["check", "2026-01-0"+str(i), n, 0, n, n]))
           for i, n in [(1, 1), (2, 0)]]
    return [dict(id="F-RC-R", inputs=data, expected=dict(rows=effects)),
            dict(id="F-RC-D", inputs=[dict(data[0], bucket="2026-01-01")], expected=dict(rows=gap))]


SQL = ";\n".join([example.census("2026-02-11") + " ORDER BY 1,2",
                 example.breakdown(["device", "channel"]) + " ORDER BY 1,2",
                 example.census("2026-01-02") + " ORDER BY 1,2", example.breakdown(["device"]) + " ORDER BY 1,2"])
TRACK_A = """
import json, os, sqlite3
from pathlib import Path
from unittest.mock import patch

queries = Path("stage4/track_a.sql").read_text().split(";")
headers = %r

def query(db, i):
    rows = [dict(zip(headers[i %% 2], row)) for row in db.execute(queries[i])]
    for row in rows:
        for field in %r:
            if field in row:
                row[field] = round(row[field], 12)
    return rows

if "HARNESS_FIXTURES" in os.environ:
    result = {}
    for fixture in json.load(open(os.environ["HARNESS_FIXTURES"]))["fixtures"]:
        db = sqlite3.connect(":memory:")
        db.execute(%r)
        db.executemany("INSERT INTO sessions VALUES (:id,:bucket,:device,:channel,:converted)", fixture["inputs"])
        result[fixture["id"]] = dict(rows=query(db, 2 if fixture["id"] == "F-RC-D" else 3))
    output = Path(os.environ["HARNESS_FIXTURE_OUT"]) / "a.json"
else:
    db = sqlite3.connect("file:input/data.sqlite?immutable=1", uri=True)
    result = dict(mode_outputs=dict(root_cause_coverage=query(db, 0), root_cause_result=query(db, 1)))
    output = Path(os.environ["HARNESS_LIVE_OUT"])
output.write_text(json.dumps(result))
""" % ([example.COVERAGE, example.RESULT], rc.EFFECTS, example.CREATE)


def track_b():
    # Reuse the independent project example's pure tidyverse transformations.
    folder = Path(__file__).parent / "r/root_cause_e2e"
    functions = (folder / "ra.R").read_text().split("## Deliver")[0].split("period_for <-")[1]
    return (folder / "config.R").read_text() + """
suppressPackageStartupMessages({
  library(dplyr)
  library(tidyr)
  library(purrr)
})
period_for <-""" + functions + """
## Load and validate ####
prepare <- function(data) {
  sessions <- data %>% janitor::clean_names() %>% mutate(bucket = as.Date(bucket))
  stopifnot(!anyDuplicated(sessions$id), !anyNA(sessions$bucket))
  sessions
}

## Deliver ####
if (nzchar(Sys.getenv("HARNESS_FIXTURES"))) {
  packet <- jsonlite::read_json(Sys.getenv("HARNESS_FIXTURES"))
  result <- packet$fixtures %>% set_names(map_chr(., "id")) %>% imap(function(item, key) {
    data <- item$inputs %>% map(tibble::as_tibble) %>% list_rbind() %>% prepare()
    rows <- if (key == "F-RC-D") coverage(data, cfg$gap_end) else decompose(data, "device") %>% arrange(dimension, value)
    list(rows = rows)
  })
  output <- file.path(Sys.getenv("HARNESS_FIXTURE_OUT"), "b.json")
} else {
  db <- DBI::dbConnect(RSQLite::SQLite(), "input/data.sqlite", flags = RSQLite::SQLITE_RO)
  sessions <- DBI::dbReadTable(db, "sessions") %>% prepare()
  DBI::dbDisconnect(db)
  result <- list(mode_outputs = list(
    root_cause_coverage = coverage(sessions, cfg$end) %>% arrange(period, bucket),
    root_cause_result = decompose(sessions, cfg$groups) %>% arrange(dimension, value)
  ))
  output <- Sys.getenv("HARNESS_LIVE_OUT")
}
jsonlite::write_json(result, output, digits = cfg$digits)
"""


def submission():
    finding = dict(id="rate", type="finding", quote="The mobile rate was a likely contributor.",
                   result_rows=[dict(dimension="device", value="mobile")], evidence=[rc.RESULT])
    recommendation = dict(id="action", type="recommendation", quote="Operational Action: repair",
                          trace=dict(applied_branch="mobile", action="repair", findings=["rate"]))
    body = "\n".join([finding["quote"], recommendation["quote"], "Explanation E1: supported",
                      "Explanation E2: weakened", "Explanation E3: undetermined", "These are not proven causes."])
    return body, dict(decision_action="repair", mode_claims=[finding, recommendation])


class HarnessModes(SyntheticRun, unittest.TestCase):
    def root_cause_design(self, plan):
        self.root = self.home / "conversion"
        db = self.home / "db"
        with closing(sqlite3.connect(db)) as conn:
            conn.execute(example.CREATE)
            conn.executemany("INSERT INTO sessions VALUES (?,?,?,?,?)", example.sessions(False))
            conn.commit()
        self.note.write_text("Require 95% in June 2026. Minimum contribution 0.02.")
        self.cli("init", "--brief", self.note, "--db", db, "--case-id", "conversion")
        self.put("stage1/stage1_decision.md", "Consider waiting. Required field: id\nRoot cause mobile: repair\n"
                 "Root cause paid: hold\nRoot cause unexplained: hold")
        subjects = self.design()
        subjects[1].write_text(json.dumps(fixture_data()))
        return subjects + [self.put("stage3/modes.json", selection()), self.put("stage3/root_cause_plan.json", plan)]

    def lock_root_cause_design(self, subjects):
        review = dict(root_cause_review=dict(mode="decompose", verdict="accepted", reason="Windows match launch"))
        body = "VERDICT: PASS\nMODE_REVIEW " + json.dumps(review) + "\n" + "\n".join(map(sha256_file, subjects))
        body = self.packet_reply(3, body)
        time.sleep(.005)
        self.cli("review", "--stage", 3, "--tool", "claude", "--prompt", self.note,
                 "--model", "fake", "--effort", "high", "--", self.home / "claude", body)
        self.put("stage3/stage3_claude_review.md", body)
        self.close(3)

    def test_mode_check_stakeholder_reply(self):
        with patch.object(self, "advisor", return_value=self.advisor("That one.")):
            self.root_cause_design(example.plan())
        self.cli("mode-check")

    def test_root_cause_closed_dates(self):
        plan = example.plan()
        plan["closed"] = dict(dates=["2026-01-01"], reason="Holiday")
        subjects = self.root_cause_design(plan)
        self.cli("mode-check")
        self.lock_root_cause_design(subjects)

    def test_root_cause(self):
        subjects = self.root_cause_design(example.plan())
        self.cli("mode-check")
        for field in ("assignment_rule", "rules", "notes"):
            with self.fork_run():
                self.put("stage3/root_cause_plan.json", dict(example.plan(), **{field: ["Saw 123456 records"]}))
                self.assertIn("possible live statistic", self.cli("mode-check", code=2))
        with self.fork_run():
            p = example.plan()
            p["explanations"][0]["predicts"][0]["value"] = "18-24"
            self.put("stage3/root_cause_plan.json", p)
            self.assertIn("possible live statistic", self.cli("mode-check", code=2))
            p["explanations"][0]["predicts"][0]["value"] = "age_18_24"
            self.put("stage3/root_cause_plan.json", p)
            self.cli("mode-check")
            p["causal_claim"] = dict(supported=True, rule="causal")
            self.put("stage3/root_cause_plan.json", p)
            self.assertIn("causal premises", self.cli("mode-check", code=2))
        with self.fork_run():
            p = example.plan()
            p["dimensions"][0]["source"] = "sessions.device"
            p["explanations"][0]["predicts"][0]["value"] = "absent"
            self.put("stage3/root_cause_plan.json", p)
            self.assertIn("Predicted label absent: device absent", self.cli("mode-check"))
        with self.fork_run():
            d = selection()
            d["fixtures"][0]["tolerance"]["absolute_tolerance"] = .001
            self.put("stage3/modes.json", d)
            self.assertIn("Bound numeric tolerance", self.cli("mode-check", code=2))
        self.lock_root_cause_design(subjects)
        with self.fork_run():
            self.put("stage3/root_cause_plan.json", {})
            self.cli("verify", 3, code=2)
        self.put("stage4/track_a.sql", SQL)
        self.put("stage4/run_track_a.py", TRACK_A)
        self.put("stage4/track_b.R", track_b())
        self.put("stage4/runners.json", dict(track_a=dict(cmd=["python3", "stage4/run_track_a.py"], results="a.json"),
                                            track_b=dict(cmd=["Rscript", "stage4/track_b.R"], results="b.json")))
        live = live_tables(self.home / "db")
        time.sleep(.01)
        for track in "ab":
            self.put(f"stage4/track_{track}_result.json", live)
        review = dict(root_cause_review=dict(definitions_stable=True, verdict="accepted", reason="Same session definition"))
        self.cli("tool-run", "--name", "track_b_codex", "--prompt", self.note, "--model", "fake",
                 "--effort", "high", "--strace", "--", self.home / "codex", self.packet_reply(4, "VERDICT: PASS\nMODE_REVIEW " + json.dumps(review)))
        self.close(4)
        self.assertEqual(modes.outcome(self.root)["state"], "mobile")
        self.cli("fragility")
        self.cli("holds")
        body, data = submission()
        self.put("stage5/stage5_conclusion.md", body)
        self.put("stage5/stage5_submission.json", data)
        self.review(review_identity.subjects(self.root, 5), stage=5)
        self.close(5)
        self.assertIn("repair", self.cli("exec-brief", "--stage", 5))
        for bad in (body.replace("likely ", ""), body.replace("Explanation E1:", ""),
                    body.replace("a likely contributor", "responsible for the decline")):
            altered = deepcopy(data)
            altered["mode_claims"][0]["quote"] = bad.splitlines()[0]
            with self.assertRaises(ValueError):
                modes.finish(self.root, bad, altered)
        with self.assertRaises(ValueError):
            modes.finish(self.root, body, dict(data, decision_action="hold"))
        with self.assertRaisesRegex(ValueError, "causal language"):
            modes.finish(self.root, body + "\nMobile caused the drop.", data)
        with self.assertRaisesRegex(ValueError, "Wrong recommendation"):
            altered = deepcopy(data)
            altered["mode_claims"][1]["trace"]["applied_branch"] = "paid"
            modes.finish(self.root, body, altered)
        with self.assertRaisesRegex(ValueError, "stage5_submission.json.*mode_claims"):
            modes.finish(self.root, body, dict(decision_action="repair"))
        with self.assertRaisesRegex(ValueError, "matched 'caused'"):
            modes.finish(self.root, body + "\n- No evidence of a competitor effect\n- Mobile caused the drop", data)
        with self.assertRaisesRegex(ValueError, "Likely contributors"):
            modes.finish(self.root, body + "\nLikely contributors", data)
        self.put("stage3/root_cause_plan_v2.json", example.plan())
        self.assertFalse(modes.late(self.root))
        self.put("stage3/root_cause_plan_v3.json", dict(example.plan(), revision="later"))
        self.assertIn("plan_locked_late", modes.execute(self.root, selection(), dict(a=live, b=live))["reasons"])

    def test_scoped_parity(self):
        d = selection()
        value = dict(contribution=1, mode_outputs={rc.RESULT: [dict(contribution=1)], rc.COVERAGE: []})
        other = deepcopy(value)
        other["mode_outputs"][rc.RESULT][0]["contribution"] += 1e-10
        modes.parity(d, value, other, {}, "live", False, tracks.compare)
        other["contribution"] += 1e-10
        with self.assertRaisesRegex(ValueError, "live.contribution"):
            modes.parity(d, value, other, {}, "live", False, tracks.compare)
        other["mode_outputs"][rc.RESULT][0]["contribution"] += 1
        with self.assertRaisesRegex(ValueError, "root_cause_result"):
            modes.parity(d, value, other, {"contribution": 10}, "live", False, tracks.compare)

    @patch.object(modes, "late", return_value=False)
    def test_data_gap_and_threshold_disagreement(self, _):
        d = selection()
        self.put("stage3/modes.json", d)
        self.put("stage3/root_cause_plan.json", example.plan())
        self.put("logs/track_b_codex.json", {})
        self.put("logs/track_b_codex.stdout", 'MODE_REVIEW {"root_cause_review":{"definitions_stable":true,'
                 '"verdict":"accepted","reason":"Stable"}}')
        db = self.home / "db"
        with closing(sqlite3.connect(db)) as conn:
            conn.execute(example.CREATE)
            conn.executemany("INSERT INTO sessions VALUES (?,?,?,?,?)", example.sessions(True))
            conn.commit()
        live = live_tables(db)
        state = modes.execute(self.root, d, dict(a=live, b=live))
        self.assertEqual((state["state"], state["action"], state["reasons"]), ("unexplained", "hold", ["missing_data"]))
        self.put("gates/stage4_gate.json", dict(stage4=dict(modes=state)))
        self.put("stage4/track_a_result.json", live)
        body, data = submission()
        data["decision_action"] = "hold"
        finding, rec = data["mode_claims"]
        finding["quote"] = "Coverage is incomplete."
        rec.update(quote="Operational Action: hold", trace=dict(action="hold", applied_branch="unexplained", findings=["rate"]))
        body = "\n".join([finding["quote"], rec["quote"], "Result: unexplained", "missing_data",
                          *("Explanation " + e + ": undetermined" for e in state["explanations"])])
        modes.finish(self.root, body, data)
        modes.finish(self.root, body.replace("Result: unexplained", "Result: unexplained\nBecause coverage is incomplete, the fallback applies."), data)
        with self.fork_run():
            previous = self.root / "logs/track_b_codex.stdout"
            self.put("logs/track_b_codex_v2.json", {})
            self.put("logs/track_b_codex_v2.stdout", previous.read_text())
            previous.write_text(previous.read_text().replace("true", "false"))
            revised = modes.execute(self.root, d, dict(a=live, b=live))
            self.put("gates/stage4_gate.json", dict(stage4=dict(modes=revised)))
            with self.assertRaisesRegex(ValueError, "earlier review"):
                modes.finish(self.root, body, data)
            modes.finish(self.root, body + "\n" + revised["prior_reviews"][0], data)
        with self.assertRaisesRegex(ValueError, "reasons"):
            modes.finish(self.root, body.replace("missing_data", ""), data)
        with closing(sqlite3.connect(db)) as conn:
            conn.execute("UPDATE sessions SET converted=1 WHERE bucket >= '2026-01-29' AND id % 100 = 2")
            conn.commit()
        live = live_tables(db)
        other = deepcopy(live)
        for row in other["mode_outputs"][rc.RESULT]:
            if row["value"] in ("mobile", "all"):
                row["comparison_numerator"] += 9e-10
        for row in other["mode_outputs"][rc.COVERAGE]:
            if row["bucket"] == "2026-01-29":
                row["numerator"] += 9e-10
        for out in d["reconciliation"]["outputs"]:
            out["tolerance"]["fields"] += ["numerator" if out["name"] == rc.COVERAGE else "comparison_numerator"]
        modes.parity(d, live, other, {}, "live", False, tracks.compare)
        state = modes.execute(self.root, d, dict(a=live, b=other))
        self.assertEqual(state["action"], "hold")
        self.assertIn("attribution_disagreement", state["reasons"])
        other["mode_outputs"][rc.RESULT][0]["mix_effect"] = 1
        with self.assertRaisesRegex(ValueError, "locked method"):
            modes.execute(self.root, d, dict(a=live, b=other))

    def test_review_and_threshold_binding(self):
        for line in ("", '{"root_cause_review":{"verdict":"rejected","reason":"Disagree","mode":"decompose"}}',
                     '{"root_cause_review":{"verdict":"rejected","verdict":"accepted","reason":"OK","mode":"decompose"}}'):
            with self.assertRaises(ValueError):
                modes.review("MODE_REVIEW " + line if line else "", "decompose")
        self.put("logs/stakeholder/stage1.md", "PARAM BAR 2%")
        modes.threshold(self.root, dict(threshold="BAR", value=.02))
        with self.assertRaisesRegex(ValueError, "Stage 1"):
            modes.threshold(self.root, dict(threshold="BAR", value=.95))

    def test_numeric_order_in_late_plan_check(self):
        declaration = self.put("stage3/modes.json", selection())
        plan = self.put("stage3/root_cause_plan_v10.json", example.plan())
        artifacts = [dict(path="stage3/modes.json", sha256=sha256_file(declaration)),
                     dict(path="stage3/root_cause_plan_v10.json", sha256=sha256_file(plan)),
                     dict(path="stage3/root_cause_plan_v2.json", sha256="old")]
        with patch.object(modes.fragility, "pre_execution_lock", return_value=dict(artifacts=artifacts)):
            self.assertFalse(modes.late(self.root))
            self.put("stage3/root_cause_plan_v11.json", {})
            self.assertTrue(modes.late(self.root))

    def test_draft_retraction(self):
        self.put("stage3/root_cause_plan.json", example.plan())
        self.put("stage3/modes.json", dict(active_modes=["normal"], ml_mode="None", status="ready",
                                          why="Use measured evidence", rejected="Insufficient coverage"))
        path = self.put("stage3/root_cause_plan_v2.json", dict(retracted=True, reason="Insufficient coverage"))
        self.assertEqual(modes.declaration(self.root)["active_modes"], ["normal"])
        with self.fork_run():
            self.put("stage4/track_a_result.json", {})
            with self.assertRaisesRegex(ValueError, "after live"):
                modes.declaration(self.root)
        self.put("stage3/lock.json", dict(artifacts=[]))
        with self.assertRaisesRegex(ValueError, "before the first"):
            modes.declaration(self.root)
        self.put("stage3/lock.json", dict(artifacts=[modes.ref(self.root, path)]))
        self.assertEqual(modes.declaration(self.root)["active_modes"], ["normal"])

    def test_refusals(self):
        self.put("stage3/root_cause_plan.json", {})
        with self.assertRaisesRegex(ValueError, "modes.json"):
            modes.declaration(self.root)
        self.put("stage3/modes.json", dict(selection(), active_modes=["model", "experiment"]))
        with self.assertRaisesRegex(ValueError, "No model"):
            modes.declaration(self.root)
        for active in (["model"], ["experiment"], ["tradeoffs"], ["root_cause", "model"], ["root_cause", "tradeoffs"]):
            self.put("stage3/modes.json", dict(selection(), active_modes=active))
            with self.assertRaisesRegex(ValueError, "Unsupported|alone|separately"):
                modes.declaration(self.root)


SWEEP_SQL = """WITH RECURSIVE steps(i) AS (SELECT -2 UNION ALL SELECT i + 1 FROM steps WHERE i < 4),
base AS (SELECT CAST(json_extract(:inputs, '$.mobile_rate') AS REAL) mobile,
                CAST(json_extract(:inputs, '$.paid_mix') AS REAL) paid,
                json_extract(:design, '$.rule.branches[0].when[0].threshold') bar),
moves AS (SELECT 0 k, i, mobile + i * 0.005 value, mobile + i * 0.005 mobile, paid, bar FROM base, steps
          UNION ALL SELECT 1, i, paid + i * 0.005, mobile, paid + i * 0.005, bar FROM base, steps),
actions AS (SELECT k, i, value, CASE
    WHEN round(mobile, 9) <= bar AND round(mobile, 9) <= round(paid, 9) THEN 'repair'
    WHEN round(paid, 9) <= bar THEN 'hold' ELSE 'keep_current_policy_and_watch' END action FROM moves),
ranked AS (SELECT a.k, a.i, a.value, a.action, row_number() OVER (PARTITION BY a.k ORDER BY abs(a.i), a.i) n
           FROM actions a JOIN actions b ON a.k = b.k AND b.i = 0 AND a.action <> b.action),
nearest AS (SELECT keys.k, r.i, r.value, r.action FROM (SELECT 0 k UNION SELECT 1) keys
            LEFT JOIN ranked r ON r.k = keys.k AND r.n = 1 ORDER BY keys.k)
SELECT json_object('baseline_action', (SELECT action FROM actions WHERE k = 0 AND i = 0),
  'nearest_change_actions', json_group_array(action),
  'nearest_changes', json_group_array(CASE WHEN i IS NULL THEN NULL ELSE
     json_object('change', printf('%.3f', i * 0.005), 'value', printf('%.3f', value)) END)) FROM nearest"""

SWEEP_R = """
library(dplyr)
library(purrr)

## Load ####
inputs <- jsonlite::read_json("inputs.json") %>% map_dbl(as.numeric)
design <- jsonlite::read_json("design.json")
bar <- design$rule$branches[[1]]$when[[1]]$threshold

## Derive ####
decide <- function(x) {
  x <- round(x, 9)
  case_when(
    x[["mobile_rate"]] <= bar & x[["mobile_rate"]] <= x[["paid_mix"]] ~ "repair",
    x[["paid_mix"]] <= bar ~ "hold",
    TRUE ~ design$rule$otherwise
  )
}
baseline <- decide(inputs)
nearest <- map(design$ranges, function(range) {
  steps <- seq(round(range$lower_change / range$step), round(range$upper_change / range$step))
  tibble(change = steps[order(abs(steps), steps)] * range$step) %>%
    mutate(value = inputs[[range$id]] + change,
           action = map_chr(value, ~ decide(replace(inputs, range$id, .x)))) %>%
    filter(action != baseline) %>%
    slice_head(n = 1)
})

## Deliver ####
result <- list(
  baseline_action = baseline,
  nearest_change_actions = map(nearest, ~ if (nrow(.x)) .x$action else NULL),
  nearest_changes = map(nearest, ~ if (nrow(.x)) {
    list(change = sprintf("%.3f", .x$change), value = sprintf("%.3f", .x$value))
  } else NULL)
)
cat(jsonlite::toJSON(result, auto_unbox = TRUE, null = "null"))
"""


def noisy_sessions():
    """The documented drop, with swings between days that are larger than the drop itself."""
    for day in range(42):
        bucket = (date(2026, 1, 1) + timedelta(days=day)).isoformat()
        for i in range(100):
            mobile = i < 50
            converted = (8 if day % 2 else 2) if not mobile else (10, 0)[day % 2 == 0] if day < 28 else 4 * (day % 2)
            yield (day*100 + i, bucket, "mobile" if mobile else "desktop", "paid" if (i+day) % 2 else "organic",
                   int(i % 50 < converted))


class WithinChance(SyntheticRun, unittest.TestCase):
    """A current run whose measured rule and verified fallback select different actions."""
    fixture_version = None
    lock_root_cause_design = HarnessModes.lock_root_cause_design

    def framing(self):
        super().framing()
        self.put("stage2/stage2_question.md", "Use 95% in June 2026?\nSIDE_METRIC none")

    def test_fallback_passes_finish_with_declared_ranges(self):
        docs = (Path(__file__).parents[2] / "docs/harness_modes.md").read_text()
        d, plan, ranges = map(json.loads, re.findall(r"`{3}json\n(.*?)\n`{3}", docs, re.S)[:3])
        framing = re.search(r"`{3}text\n(Root cause mobile:.*?)\n`{3}", docs, re.S)[1]
        self.root = self.home / "noisy"
        db = self.home / "db"
        with closing(sqlite3.connect(db)) as conn:
            conn.execute(example.CREATE)
            conn.executemany("INSERT INTO sessions VALUES (?,?,?,?,?)", noisy_sessions())
            conn.commit()
        self.note.write_text("Require 95% in June 2026. Minimum contribution 0.02. A drop reads as -0.02 or lower.")
        self.cli("init", "--brief", self.note, "--db", db, "--case-id", "noisy")
        self.put("stage1/stage1_decision.md", "Consider waiting. Required field: id\n" + framing)
        subjects = self.design()
        subjects[1].write_text(json.dumps(fixture_data()))
        subjects[-1].write_text(json.dumps(ranges))
        subjects += [self.put("stage3/modes.json", d), self.put("stage3/root_cause_plan.json", plan)]
        self.cli("mode-check")
        subjects.append(Path(self.cli("sensitivity").strip()))
        self.lock_root_cause_design(subjects)

        self.put("stage4/track_a.sql", SQL)
        self.put("stage4/run_track_a.py", TRACK_A)
        self.put("stage4/track_b.R", track_b())
        self.put("stage4/runners.json", dict(track_a=dict(cmd=["python3", "stage4/run_track_a.py"], results="a.json"),
                                            track_b=dict(cmd=["Rscript", "stage4/track_b.R"], results="b.json")))
        time.sleep(.01)
        for track in "ab":
            self.put(f"stage4/track_{track}_result.json", live_tables(db))
        review = dict(root_cause_review=dict(definitions_stable=True, verdict="accepted", reason="Same session definition"))
        self.cli("tool-run", "--name", "track_b_codex", "--prompt", self.note, "--model", "fake",
                 "--effort", "high", "--strace", "--", self.home / "codex", self.packet_reply(4, "VERDICT: PASS\nMODE_REVIEW " + json.dumps(review)))
        self.close(4)
        state = modes.outcome(self.root)
        watch = rc.WATCH
        self.assertEqual((state["state"], state["reasons"], state["action"]), ("unexplained", ["within_chance"], watch))

        report = read(Path(self.cli("fragility").strip()))
        self.assertEqual(report["baseline_action"], "repair")
        self.assertEqual(report["mode_fallback"]["decision_action"], watch)
        self.cli("holds")
        reason = "The launch review ended and nothing remains to watch."
        finding = dict(id="change", type="finding", quote="The fall is within ordinary variation between days.",
                       result_rows=[dict(dimension="all", value="all")], evidence=[rc.COVERAGE, rc.RESULT])
        rec = dict(id="action", type="recommendation", quote="Operational Action: " + watch,
                   trace=dict(applied_branch="unexplained", action=watch, findings=["change"]))
        body = "\n".join([finding["quote"], rec["quote"], "Result: unexplained", *state["reasons"], *state["flags"],
                          *("Explanation " + e + ": undetermined" for e in state["explanations"]), reason,
                          "Limitation: This is descriptive only."])
        data = dict(decision_action=watch, no_holds_reason=reason, mode_claims=[finding, rec])
        self.put("stage5/stage5_conclusion.md", body)
        self.put("stage5/stage5_submission.json", data)
        results = dict(baseline_action="repair", nearest_change_actions=["keep_current_policy_and_watch", None],
                       nearest_changes=[dict(change="0.015", value="-0.015"), None])
        for track, language, ext, code in (("a", "SQL", "sql", SWEEP_SQL), ("b", "R", "R", SWEEP_R)):
            script = self.put(f"stage5/fragility_track_{track}.{ext}", code)
            self.put(f"stage5/fragility_track_{track}.json", dict(
                track=track.upper(), language=language, inputs=dict(mobile_rate="-0.03", paid_mix="0"),
                source=modes.ref(self.root, self.root / f"stage4/track_{track}_result.json"),
                script=modes.ref(self.root, script), results=results))
        with self.fork_run():  # The measured rule's action is still the wrong decision.
            self.put("stage5/stage5_submission.json", dict(data, decision_action="repair"))
            self.review(review_identity.subjects(self.root, 5), stage=5)
            self.assertIn("verified mode fallback", str(self.gate(5, 1)))
        self.review(review_identity.subjects(self.root, 5), stage=5)
        self.close(5)
        self.cli("verify", 5)
        brief = self.cli("exec-brief", "--stage", 5)
        self.assertIn("eep current policy and watch", brief)
        self.assertIn("measured rule only", brief)
        self.replay()

    def replay(self):
        """The v3.1 rows and the root-cause outcome of a complete run are checked again on a copy."""
        def result(stage, check, code=0):
            return re.search(rf"(?m)^{stage} +{check} {{2,}}(.+)$", self.cli("replay", code=code))[1].split(maxsplit=1)
        shown = self.cli("replay")
        for row in ("3 +analysis mode +PASS +root_cause", "4 +isolated tracks +PASS +rerun", "4 +analysis mode +PASS +root_cause",
                    "5 +disclosures +PASS +-", "5 +independent sweeps +PASS +-", "5 +analysis mode +PASS +root_cause"):
            self.assertRegex(shown, f"(?m)^{row}$")
        with patch.object(isolation, "canary", side_effect=ToolError("missing bwrap")):
            self.assertEqual(result(5, "independent sweeps"), ["PASS", "recorded evidence only"])
        with patch.object(modes, "late", return_value=True):
            self.assertEqual(result(4, "analysis mode", 1), ["FAIL", "see below"])


def live_tables(path):
    with closing(sqlite3.connect(path)) as db:
        def query(i, header):
            result = [dict(zip(header, row)) for row in db.execute(SQL.split(";")[i])]
            for row in result:
                for field in rc.EFFECTS:
                    if field in row:
                        row[field] = round(row[field], 12)
            return result
        return dict(mode_outputs={rc.COVERAGE: query(0, example.COVERAGE), rc.RESULT: query(1, example.RESULT)})
