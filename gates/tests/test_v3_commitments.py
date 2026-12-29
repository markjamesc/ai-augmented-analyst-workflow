"""Stage 1 history, source validation and replay."""
import json
import tempfile
import unittest
from contextlib import chdir
from pathlib import Path
from unittest.mock import patch

from gates import commitments as C, legacy_holds, review_identity, version_check
from gates import stage1_advisor as advisor
from gates.common import sha256_file
from gates.harness import evidence
from gates.harness.files import REPO, read, save
from gates.run import run_gate
from gates.tests import fixture_project as F
from gates.tests.test_hardened_harness import SyntheticRun


DAY = "2026-12-22"
DOMAIN = "emergency_response"
TAG = f"LEDGER: limit-a {DAY}"
LEGACY = "v2-lafd-response-metrics"


def event(key, **changes):
    row = dict(schema_version=1, event="activated", recorded_at=DAY + "T00:00:00Z",
               commitment_id=key, case_id="c01", domain=DOMAIN, scope="missing_core_fields",
               kind="threshold", value=15, unit="percent", operator=">", source_date=DAY,
               source_ref=dict(path="stage1/decision.md", sha256="a" * 64), expiry=None,
               supersedes=None, hold_id=None, provenance_status="verified_v3")
    return dict(row, **changes)


def fixture(path):
    rows = [event("limit-a"), event("gap-old", value=12), event("gap-new", value=10, supersedes="gap-old"),
            event("limit-b", domain="policing", value=20),
            event("c01/hold-x", kind="hold", hold_id="hold-x", value=None, operator=None, unit=None,
                  expiry="2026-12-01", scope="Preserve floors.")]
    for key, expiry in (("policy-old", "2026-12-28"), ("policy-today", "2026-12-29")):
        rows.append(event(key, kind="policy", expiry=expiry, value="Preserve floors", unit=None, operator=None))
    for item, domain in zip(read(C.REQUESTS / "legacy_holds.json"), ("building_inspection", "policing", DOMAIN)):
        rows.append(event(item["hold_id"], kind="hold", domain=domain, value=None, operator=None, unit=None,
                          **{k: item[k] for k in ("hold_id", "case_id", "scope", "source_ref", "provenance_status")}))
    path.write_text("".join(json.dumps(row) + "\n" for row in rows))
    return path


class History(SyntheticRun, unittest.TestCase):
    def offer(self, reply, tag="INDEX: NYC DOB", value="10%"):
        log = self.advisor(reply).replace("Numbers: None", "Numbers: " + value)
        self.put(advisor.LOG, f"Frame A [PROPOSED from {tag}] Consider waiting at 15%.\n" + log)
        self.put("stage1/stage1_decision.md", f"Consider waiting at {value}.\nPARAM cap {value}")

    def through_two(self):
        self.close(1)
        self.cli("catalog")
        self.stakeholder(2)
        self.put("stage2/stage2_question.md", "Consider waiting?")
        self.gate(2)

    def test_reject_index(self):
        self.offer("No, 15% is out of date. Use 10%.")
        self.through_two()

    def freeze(self):
        self.ledger = fixture(self.home / "ledger")
        self.args = ("commitments", "--domain", DOMAIN, "--ledger", self.ledger)
        self.cli(*self.args)
        return self.root / C.SNAPSHOT

    def test_rejected_history(self):
        self.freeze()
        for reply in ("No, 15% is out of date. Use 10%.", "15% is too strict. Use 10%.",
                      "Drop the 2026-12-22 limit. Use 10%.", "Drop the December 22, 2026 limit. Use 10%."):
            with self.subTest(reply=reply), self.fork_run():
                self.offer(reply, TAG)
                self.through_two()

    def test_no_view_or_declaration(self):
        self.offer("Keep the limit.", TAG, "15%")
        self.assertIn("frozen commitments view", str(self.gate(1, 1)))
        self.freeze()
        self.put("stage1/stage1_decision_v2.md", "Consider waiting at 15%.")
        self.assertIn("possible live statistic", str(self.gate(1, 1)))

    def test_counts_and_live_values(self):
        self.freeze()
        for reply in ("54.3%", "32 rows", "15 rows"):
            with self.subTest(reply=reply), self.fork_run():
                self.offer(reply + ". Use 10%.", TAG)
                self.assertIn("possible live statistic", str(self.gate(1, 1)))

    def test_confirm_and_replay(self):
        path = self.freeze()
        before = path.stat().st_mtime_ns
        self.offer("Keep that limit.", TAG, "15%")
        log = self.root / advisor.LOG
        log.write_text(f"Frame A [PROPOSED from LEDGER: {LEGACY} {DAY}] Consider waiting.\n" + log.read_text())
        self.close(1)
        self.assertIn("c01/hold-x", str(read(self.root / "gates/stage1_gate.json")["checks"]))
        self.ledger.write_text("malformed")
        self.assertIn(str(path), self.cli(*self.args))
        self.assertEqual(path.stat().st_mtime_ns, before)
        with patch.object(C, "date") as clock:
            clock.today.return_value.isoformat.return_value = "2030-01-01"
            self.cli("verify", 1)
            self.cli("catalog")
            self.stakeholder(2)
            self.put("stage2/stage2_question.md", "Consider waiting at 15%?")
            self.gate(2)
        path.chmod(0o644)
        path.write_text("{}")
        path.chmod(0o444)
        self.cli("verify", 1, code=2)

    def test_unconfirmed(self):
        self.freeze()
        self.offer("Use 10%.", TAG)
        for extra in ("Use 15%.", "PARAM old 15%"):
            with self.fork_run():
                with (self.root / "stage1/stage1_decision.md").open("a") as out:
                    out.write("\n" + extra)
                self.assertIn("restores excluded", str(self.gate(1, 1)))
        self.through_two()
        self.put("stage2/stage2_question_v2.md", "Use 15%?")
        self.assertIn("discarded Stage 1", str(self.gate(2, 1)))

    def test_optional(self):
        self.stakeholder(1)
        self.assertFalse(any("commitments" in i["path"] for i in evidence.inputs(self.root, 1)))
        self.close(1)
        self.assertIn("without the ledger", self.cli("commitments", "--domain", DOMAIN, code=2))
        self.assertFalse((self.root / C.SNAPSHOT).exists())
        self.freeze_after_lock()

    def freeze_after_lock(self):
        args = ("commitments", "--domain", DOMAIN, "--new", "--ledger", self.home / "absent")
        self.assertIn("lock Stage 1", self.cli(*args))
        self.cli(*args)
        self.assertTrue((self.root / C.SNAPSHOT).with_name("stage1_v2.json").exists())
        self.close(1)
        self.cli("verify", 1)

    def test_record_simulation(self):
        self.root = self.home / "simulation"
        self.cli("init", "--simulation", "--brief", self.note, "--db", self.home / "db", "--case-id", "sim")
        self.freeze()
        with self.assertRaises(ValueError):
            C.append(self.ledger, [], run=self.root)

        def framing():
            self.offer("Keep that limit.", TAG, "15%")
            with (self.root / "stage1/stage1_decision.md").open("a") as out:
                out.write("\nRequired field: id\n## Holds\n- Preserve staffing floors.")
            self.close(1)
            self.cli("catalog")
            self.stakeholder(2)
            self.put("stage2/stage2_question.md", "Consider waiting at 15%?")

        with patch.object(self, "framing", framing):
            self.tracks()
        self.close(4)
        self.cli("fragility")
        self.put("stage5/stage5_conclusion.md", "Preserve staffing floors. Observational only.")
        self.put("stage5/stage5_submission.json", {"decision": "wait"})
        data = read(Path(self.cli("holds").strip()))
        hold = data["holds"][0]
        hold["scope"] = "private result 54.3%"
        self.put("stage5/holds_v2.json", data)
        self.review(review_identity.subjects(self.root, 5), stage=5)
        self.close(5)

        def snapshot():
            return {p: (p.stat().st_mtime_ns, sha256_file(p)) for p in evidence.files(self.root)}

        before = snapshot()
        rows = [dict(domain=DOMAIN, hold_id=hold["hold_id"]),
                dict(domain=DOMAIN, commitment_id="confirmed", kind="threshold", scope="limit",
                     value=15, unit="percent", operator=">"),
                dict(domain=DOMAIN, commitment_id="policy", kind="policy", scope="staff",
                     value="Preserve staffing floors.")]
        original = self.ledger.read_bytes()
        with self.assertRaisesRegex(ValueError, "simulation"):
            C.append(C.LEDGER, rows, run=self.root)
        for value in (99, "Observed result"):
            with self.assertRaisesRegex(ValueError, "source"):
                C.append(self.ledger, rows + [dict(rows[-1], value=value)], run=self.root)
            self.assertEqual(original, self.ledger.read_bytes())
        save(self.home / "rows.json", rows)
        argv = ["commitments", "append", "--run", self.root.name, "--file", "rows.json",
                "--ledger", self.ledger.name]
        with chdir(self.home), patch("sys.argv", argv):
            Path("alias").symlink_to(self.root, target_is_directory=True)
            with self.assertRaisesRegex(ValueError, "symlink"):
                C.append(self.ledger, rows, run=Path("alias"))
            C.main()
        recorded = self.ledger.read_bytes()
        self.assertTrue(recorded.startswith(original))
        self.assertNotIn(b"private result", recorded)
        self.assertIn(("sim/" + hold["hold_id"]).encode(), recorded)
        C.append(self.ledger, rows, run=self.root)
        self.assertEqual(recorded, self.ledger.read_bytes())
        self.assertEqual(before, snapshot())


class Projection(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.ledger = fixture(self.root / "ledger")
        self.view = C.view(DOMAIN, self.ledger, "2026-12-29")

    def test_active_only(self):
        self.assertEqual({r["commitment_id"]: r["review"] for r in self.view["commitments"]},
                         {"limit-a": "no review date", "gap-new": "no review date", "policy-today": "current"})
        verified, legacy = self.view["holds"]
        self.assertEqual((verified["status"], verified["review"]), ("active", "overdue"))
        self.assertEqual((legacy["commitment_id"], legacy["provenance_status"]), (LEGACY, "unverified_v2"))
        self.assertNotIn("index", self.view)
        self.assertTrue(legacy_holds.validate())
        C.fold(C.LEDGER.read_bytes())

    def test_missing_and_unclassified(self):
        off = C.view(ledger=self.root / "missing")
        self.assertEqual(len(off["holds"]), 3)
        self.assertIn("locked_decision", off["index"][0])
        self.assertNotIn("Pause repositioning for 60 days", str(off))
        self.ledger.write_bytes(b"\n".join(self.ledger.read_bytes().splitlines()[:-1]))
        for domain in ("new_area", "policing"):
            items = C.view(domain, self.ledger)["holds"]
            self.assertTrue(any(r["commitment_id"] == LEGACY and r["domain"] == "unclassified" for r in items))

    def test_private_fields(self):
        (self.root / "index.md").write_text((C.REQUESTS / "index.md").read_text() +
                                            "| 2026-12-23 | private 888 | Stay | private 777 | case |\n")
        rows = read(C.REQUESTS / "legacy_holds.json")
        rows[-1]["restriction"] = "private 333"
        save(self.root / "legacy_holds.json", rows)
        for case in ("first", "second"):
            row = dict(case_id=case, hold_id="end", status="active", scope="private 444", date=DAY,
                       source_ref=dict(path="stage5/stage5_conclusion.md", quote="private 555", sha256=None),
                       expiry="unknown")
            item = C.from_hold(row, DOMAIN, dict(holds_ref=dict(path="stage5/holds.json", sha256="b" * 64)))
            with self.ledger.open("a") as out:
                print(json.dumps(event("unused") | item), file=out)
        for domain in (None, DOMAIN):
            view = C.view(domain, self.ledger, directory=self.root)
            self.assertNotIn("private", str(view))
            self.assertEqual({r["commitment_id"] for r in view["holds"] if r["scope"] == C.PRIVATE},
                             {"first/end", "second/end"})

    def test_strict(self):
        for raw in (b'{"x":1,"x":2}', b'{"x":NaN}', b'{"x":1e999}', b'{}',
                    json.dumps(event("a", extra=1)).encode(), json.dumps(event("a", domain="AAA")).encode(),
                    json.dumps(event("a", supersedes="limit-b")).encode()):
            with self.assertRaisesRegex(ValueError, "LEDGER_INVALID line 11"):
                C.fold(self.ledger.read_bytes() + raw)

    def test_hold_closure(self):
        row = dict(event="superseded", commitment_id="c01/hold-x", schema_version=1,
                   source_ref=dict(path="stage5/holds.json", sha256="b" * 64), source_date=DAY,
                   recorded_at=DAY + "T00:00:00Z", provenance_status="verified_v3")
        for invalid in (dict(row, event="expired"), dict(row, provenance_status="owner_statement")):
            with self.assertRaisesRegex(ValueError, "cannot release"):
                C.fold(self.ledger.read_bytes() + json.dumps(invalid).encode())
        active, _ = C.fold(self.ledger.read_bytes() + json.dumps(row).encode())
        self.assertNotIn("c01/hold-x", active)

    def test_owner_append(self):
        source = self.root / "memo"
        source.write_text("Set a limit of 17%. Preserve floors. Retire limit-a. " + LEGACY)
        row = dict(commitment_id="limit-c", domain=DOMAIN, scope="missing", kind="threshold",
                   value=17, unit="percent", operator=">", supersedes="limit-a")

        def add(*rows):
            C.append(self.ledger, list(rows), source=source, day=DAY)

        add(row)
        before = self.ledger.read_bytes()
        add(row)
        for bad in (dict(row, scope="other"), dict(row, commitment_id="bad", value=28),
                    dict(event="expired", commitment_id=LEGACY), dict(event="superseded", commitment_id=LEGACY)):
            with self.assertRaises(ValueError):
                add(bad)
            self.assertEqual(before, self.ledger.read_bytes())
        source.write_text("Retire limit-c.")
        add(dict(event="expired", commitment_id="limit-c"))
        active, _ = C.fold(self.ledger.read_bytes())
        self.assertFalse({"limit-a", "limit-c"} & active.keys())

    def check(self, points, view=True):
        return advisor.check(points + F.ADVISOR_ROUND, "total order amount is above 10",
                             "Active customers above 10.", view=self.view if view else None)

    def point(self, key="limit-a", day=DAY, value="15%"):
        return f"Frame A [PROPOSED from LEDGER: {key} {day}] Consider {value}.\n"

    def test_citations(self):
        for key in ("policy-old", "gap-old", "limit-b", "unknown"):
            with self.assertRaisesRegex(ValueError, "inactive"):
                self.check(self.point(key))
        for error, point in (("source date", self.point(day="2026-12-21")), ("not found", self.point(value="54.3%")),
                             ("requires PROPOSED", self.point().replace("PROPOSED from ", ""))):
            with self.assertRaisesRegex(ValueError, error):
                self.check(point)
        with self.assertRaisesRegex(ValueError, "frozen"):
            self.check(self.point(), False)

    def test_conflict_cap(self):
        three = self.point() * 2 + self.point("gap-new", value="10%") + self.point(LEGACY)
        self.check(three)
        with self.assertRaisesRegex(ValueError, "three"):
            self.check(three + self.point("policy-today", value="floors"))

    def test_index_sources(self):
        index = self.root / "index.md"
        index.write_text("| 2026-12-22 | 88 cases | Require 15% | Observed 54.3% | sample |")
        with patch.object(advisor, "INDEX", index):
            for val in ("88", "54.3%", "2026"):
                with self.assertRaisesRegex(ValueError, "not found"):
                    self.check(f"Frame A [PROPOSED from INDEX: sample] Review {val}.\n")

    @unittest.skipUnless(F.r_available(), "requires R receipts")
    def test_project(self):
        root = self.root / "project"
        F.build_r_project(str(root), last=2)
        F.add_stage2(str(root), str(self.root / "pin"))
        save(root / "artifacts/stage1/commitments_view.json", self.view)
        log = root / advisor.LOG
        log.write_text(self.point() + F.ADVISOR_ROUND)
        for gate in ("G1", "G2"):
            rec = run_gate(gate, str(root), record=False)
            self.assertEqual(rec["result"], "PASS", [c for c in rec["checks"] if c["result"] != "PASS"])
        log.write_text(self.point("gap-old") + F.ADVISOR_ROUND)
        self.assertEqual(run_gate("G1", str(root), record=False)["result"], "FAIL")

    def test_version_independent(self):
        with patch.object(C, "view", side_effect=AssertionError), patch.object(C, "fold", side_effect=AssertionError):
            self.assertEqual(version_check.check_repo()["result"], "PASS")

    def test_packet_docs(self):
        for path in ("docs/stage1_advisor.md", "docs/roles/lead-designer.md"):
            doc = (REPO / path).read_text()
            self.assertIn("filtered", doc)
            self.assertNotIn("requests/index.md", doc)
