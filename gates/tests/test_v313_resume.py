"""Interrupt only disposable synthetic projects. Exercise recovery through the command interfaces."""
import contextlib
import io
import json
import shutil
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from gates import handoff, lock_mode, techlock
from gates.common import sha256_file
from gates.harness import evidence
from gates.harness.files import latest, read, versions
from gates.tests import test_v312_rehearsal as rehearsal, test_fix_v01_item2_handoff as packets
from gates.tests.test_hardened_harness import SyntheticRun


class Interrupted(BaseException):
    pass


class FiveStages(rehearsal.Rehearsal):
    test_watch = test_repair = None

    def test_restart_through_reopen_and_finish(self):
        self.frame(False)
        self.assertEqual([read(p)["result"] for p in versions(self.root / "gates/feasibility/stage2.json")],
                         ["REOPEN", "PASS"])
        self.design_case()
        self.execute_case()
        self.finish(False)
        self.assertIn("register-holds", self.cli("status", code=1))
        self.cli("register-holds")
        self.assertEqual(json.loads(self.cli("status"))["missing"], [])

    def complete(self, stage):
        self.cli("identity", "--stage", stage, "--builder-tool", "builder", "--builder-model", "example")
        original = evidence.stage_checks

        def stop(root, n, *args, **kwargs):
            result = original(root, n, *args, **kwargs)
            if n == stage:
                raise Interrupted
            return result

        with patch.object(evidence, "stage_checks", stop), self.assertRaises(Interrupted):
            self.cli("gate", stage)
        self.cli("resume")
        if stage == 4:
            self.assertEqual(len(list((self.root / "gates").glob("interrupted-*"))), 1)
        locks = self.root / f"stage{stage}/lock.json"
        count = len(versions(locks))
        for kind in ("gate", "lock"):
            actor = "parent" if stage in (3, 4) else lock_mode.SIM_LOCK
            if kind == "lock" and stage == 5:
                self.assertFalse(list((self.root / "gates").glob("signoff-*")))
                self.cli("signoff", "--file", self.put(self.home / "reply", "signed off"))
            args = ("gate", stage) if kind == "gate" else ("lock", stage, "--by", actor, "--approval", "Approved")
            family = evidence.receipt(self.root, stage) if kind == "gate" else locks
            target = evidence.next_path(family)
            save = evidence.save

            def crash(path, value):
                saved = save(path, value)
                if path == target:
                    raise Interrupted
                return saved

            with patch.object(evidence, "save", crash), self.assertRaises(Interrupted):
                self.cli(*args)
            digest = sha256_file(target)
            with self.fork_run():
                damaged = self.root / target.relative_to(family.parents[1])
                damaged.chmod(0o644)
                damaged.write_bytes(damaged.read_bytes()[:30])
                damaged.chmod(0o444)
                self.cli("resume", code=2)
            self.cli("resume")
            self.cli("resume")
            self.assertEqual(sha256_file(target), digest)
            if kind == "gate":
                self.assertEqual(read(target)["verdict"], "PASS")
                self.assertIn("PASS", self.cli("verify", stage, "--attempt", read(target)["attempt_id"]))
        self.assertEqual(len(versions(locks)), count + 1)
        evidence.validate_locks(self.root)


class Compatibility(SyntheticRun, unittest.TestCase):
    fixture_version = "v3.1.2"

    def test_previous_release_still_validates(self):
        self.assertEqual(read(self.root / "run_start.json")["workflow_version"], self.fixture_version)
        evidence.integrity(self.root)


class Recovery(SyntheticRun, unittest.TestCase):
    fixture_version = None

    def test_lost_scratch_mid_capture(self):
        prompt = self.put(self.home / "scratch", "blind packet")
        args = ("review", "--stage", 3, "--tool", "claude", "--model", "other", "--effort", "high")
        with patch("gates.harness.__main__.run_tool", side_effect=Interrupted), self.assertRaises(Interrupted):
            self.cli(*args, "--prompt", prompt, "--", self.home / "claude")
        prompt.unlink()
        self.cli("resume")
        meta = self.root / "logs/reviews/stage3_claude.json"
        self.assertEqual(read(meta)["exit_code"], 130)
        self.assertEqual(meta.with_suffix(".prompt").read_text(), "blind packet")
        self.cli(*args, "--prompt", meta.with_suffix(".prompt"), "--", self.home / "claude", "bad", code=1)
        self.assertEqual(len(versions(meta)), 2)

    def test_archive_interrupted_and_stale_temp(self):
        for stage in range(1, 6):
            name = "draft.md"
            draft = self.put(f"stage{stage}/{name}", "earlier draft")
            replace = Path.replace

            def crash(path, target):
                if path.name == ".index.tmp":
                    raise Interrupted
                return replace(path, target)

            with patch.object(Path, "replace", crash), self.assertRaises(Interrupted):
                self.cli("supersede", "--stage", stage, "--file", name, "--reason", "correct wording")
            self.cli("resume")
            self.assertEqual((draft.parent / "history" / name).read_text(), "earlier draft")
            stray = self.put(f"stage{stage}/partial.tmp", "{")
            self.assertIn("temporary", self.cli("resume", code=2))
            self.assertIn("temporary", self.cli("gate", stage, code=2))
            self.assertFalse(evidence.receipt(self.root, stage).exists())
            stray.rename(self.home / f"kept-{stage}")
            self.cli("resume")

    def test_symlink_is_a_recorded_failure(self):
        """The scan for scratch files must not turn a bad stage file into a tool error without a receipt."""
        (self.root / "stage1/link").symlink_to(self.note)
        self.stakeholder(1)
        self.assertEqual(json.loads(self.cli("gate", 1, code=1))["verdict"], "FAIL")

    def test_half_csv_and_json(self):
        from gates.lineage import _import_csv
        import csv
        for stage in range(1, 6):
            with self.assertRaises(csv.Error):
                _import_csv(self.put(f"stage{stage}/data.csv", 'a,b\n1,"cut'), self.home / f"db{stage}", "test")
            with self.assertRaises(ValueError):
                read(self.put(f"stage{stage}/data.json", '{"value":'))


class Project(unittest.TestCase):
    def test_torn_journal_and_stale_runner_lock(self):
        root = Path(packets.base_project())
        self.addCleanup(shutil.rmtree, root)
        folder = root / handoff.TX_DIR
        folder.mkdir(parents=True)
        (root / "artifacts/handoff/.runner.lock").touch()
        (folder / "prepare-broken.json").write_text("{")
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(handoff.main(["resume", str(root)]), 1)

    def test_capture_conflict_and_cli_stop(self):
        case = packets.Handoff()
        case.setUp()
        self.addCleanup(case.tearDown)
        with patch.object(handoff, "_CRASH_AT", "index_captured"), self.assertRaises(handoff.Crash):
            case.full_cycle()
        capture = next(Path(case.root).glob("captures/*/*.json"))
        capture.chmod(0o644)
        capture.write_text("{}")
        capture.chmod(0o444)
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(handoff.main(["resume", case.root, "--ledger", case.ledger]), 1)

    def test_technical_receipt_before_ledger(self):
        for stage in ("3", "4"):
            with tempfile.TemporaryDirectory() as root:
                path = Path(root) / techlock.RECEIPT[stage]
                path.parent.mkdir()
                techlock._write_once(root, techlock.RECEIPT[stage], b'{"stage":"' + stage.encode() + b'"}')
                ledger = str(Path(root) / "ledger")
                with patch.object(techlock, "validate", return_value=[("current", False, "changed")]):
                    with self.assertRaises(techlock.Refused):
                        techlock.lock(root, stage, ledger=ledger)
                with patch.object(techlock, "validate", return_value=[]):
                    techlock.lock(root, stage, ledger=ledger)
                    with self.assertRaises(techlock.Refused):
                        techlock.lock(root, stage, ledger=ledger)
                self.assertEqual(len(Path(ledger).read_text().splitlines()), 1)
                self.assertEqual(json.loads(Path(ledger).read_text())["receipt_sha256"], sha256_file(path))

    def test_technical_lock_retry_after_a_pause(self):
        with tempfile.TemporaryDirectory() as root, patch.object(techlock, "validate", return_value=[]):
            ledger = str(Path(root) / "ledger")
            initial = handoff.ledger_prefix(ledger)
            techlock._write_once(root, techlock.RECEIPT["3"], b'{"stage":"3"}')
            handoff.append_ledger(ledger, {"actor": "parent", "event": "paused, waiting on Gate Runner"})
            with self.assertRaisesRegex(handoff.Stop, "stale request"):
                techlock.lock(root, "3", expect=initial, ledger=ledger)
            guide = (Path(__file__).resolve().parents[2] / "docs/reentry.md").read_text()
            self.assertIn("retry the technical lock with the refreshed prefix", guide)
            techlock.lock(root, "3", expect=handoff.ledger_prefix(ledger), ledger=ledger)
            pause, lock = map(json.loads, Path(ledger).read_text().splitlines())
            self.assertEqual(pause["actor"], "parent")
            self.assertEqual(lock["prior_ledger"]["lines"], 1)

    def test_close_rechecks_attempt_and_keeps_one_record(self):
        from gates import close, common
        for gate in ("G1", "G2", "G3", "G4d", "G5"):
            with self.subTest(gate=gate), tempfile.TemporaryDirectory() as root:
                folder = Path(root)
                (folder / "input").write_text("fixture")
                common.write_json_atomic({"packets": []}, str(folder / handoff.INDEX))
                for gid in close.required_gates(gate):
                    rec = dict(gate=gid, result="PASS", inputs=[common.ref_of(root, "input")], attempt_id=gid + "-a")
                    common.write_json_atomic(rec, str(folder / f"artifacts/gates/{gid}.json"))
                ledger = str(folder / "ledger")
                with patch.object(handoff, "_CRASH_AT", "after_ledger_append"), self.assertRaises(handoff.Crash):
                    handoff.close(root, gate, handoff.ledger_prefix(ledger), ledger)
                record, = (folder / close.CLOSE_DIR).glob("*.json")
                gate_path = folder / f"artifacts/gates/{gate}.json"
                original = gate_path.read_bytes()
                gate_path.write_text(json.dumps(dict(read(gate_path), attempt_id="replacement")))
                self.assertIn("STOP", handoff.resume(root, ledger)[0][2])
                gate_path.write_bytes(original)
                self.assertEqual(handoff.resume(root, ledger)[0][2], "completed")
                self.assertEqual(handoff.resume(root, ledger), [])
                self.assertEqual(list((folder / close.CLOSE_DIR).glob("*.json")), [record])
                self.assertEqual(len(Path(ledger).read_text().splitlines()), 1)

    def packets(self):
        case = packets.Handoff()
        case.setUp()
        self.addCleanup(case.tearDown)
        return case

    def resume(self, case):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = handoff.main(["resume", case.root, "--ledger", case.ledger])
        return code, out.getvalue()

    def pause(self, case):
        line = dict(at="2027-01-01T09:30:00-06:00", actor="parent", event="paused, waiting on Gate Runner")
        with open(case.ledger, "a") as ledger:
            ledger.write(json.dumps(line) + "\n")

    def test_pause_line_does_not_strand_an_interrupted_intake(self):
        """The Parent must log a pause. The operation then continues on a new request that names the line."""
        for step in ("g0", "after_ledger_append"):
            with self.subTest(step=step):
                case = self.packets()
                pid = packets.PID
                handoff.prepare(case.root, pid, packets.packet_body(case.root, pid), case.exp(), ledger=case.ledger)
                handoff.send_record(case.root, pid, "delivered", case.exp(), ai="provider-a", ledger=case.ledger)
                case.write_output(pid)
                reply = packets.reply_body(pid)
                stale = case.exp()
                with patch.object(handoff, "_CRASH_AT", step), self.assertRaises(handoff.Crash):
                    handoff.intake(case.root, pid, reply, stale, ledger=case.ledger)
                self.pause(case)
                code, text = self.resume(case)
                self.assertEqual(code, 1, text)
                self.assertIn("make a new request", text)
                with self.assertRaises(handoff.Stop):  # The old request never saw the line.
                    handoff.intake(case.root, pid, reply, stale, ledger=case.ledger)
                tx = handoff.intake(case.root, pid, reply, case.exp(), ledger=case.ledger)
                self.assertTrue(tx["done"])
                self.assertEqual(case.row()["status"], "answered")
                lines = [line for line in case.runner_lines() if line["op"] == "intake"]
                self.assertEqual(len(lines), 1)
                named = [p["event"] for p in lines[0]["parent_lines_named"]]
                self.assertEqual(named, ["paused, waiting on Gate Runner"] if step == "g0" else [])
                self.assertEqual(self.resume(case)[0], 0)

    def test_changed_earlier_line_still_stops(self):
        case = self.packets()
        pid = packets.PID
        body = packets.packet_body(case.root, pid)
        with patch.object(handoff, "_CRASH_AT", "index"), self.assertRaises(handoff.Crash):
            handoff.prepare(case.root, pid, body, case.exp(), ledger=case.ledger)
        path = Path(case.ledger)
        path.write_text(path.read_text().replace("run started", "run restarted"))
        with self.assertRaisesRegex(handoff.Stop, "earlier ledger lines changed"):
            handoff.prepare(case.root, pid, body, case.exp(), ledger=case.ledger)

    def test_failed_intake_does_not_hold_recovery(self):
        case = self.packets()
        pid, successor = packets.PID, packets.PID + "-v2"
        handoff.prepare(case.root, pid, packets.packet_body(case.root, pid), case.exp(), ledger=case.ledger)
        handoff.send_record(case.root, pid, "delivered", case.exp(), ai="provider-a", ledger=case.ledger)
        (Path(case.root) / "docs/design_note.md").write_text("Changed after send.\n")
        case.write_output(pid)
        with self.assertRaises(handoff.Stop):
            handoff.intake(case.root, pid, packets.reply_body(pid), case.exp(), ledger=case.ledger)
        code, text = self.resume(case)
        self.assertEqual(code, 0, text)
        self.assertIn("already answered", text)
        self.assertEqual(case.row()["status"], "captured")
        body = packets.packet_body(case.root, successor, extra=f"SUPERSEDES: {pid}\n")
        handoff.prepare(case.root, successor, body, case.exp(), supersedes=pid, reason="input changed", ledger=case.ledger)
        self.assertEqual(self.resume(case)[0], 0)

    def test_refused_packet_is_corrected_under_its_id(self):
        case = self.packets()
        pid = packets.PID
        with patch.object(packets, "REQUIRED_S3_RISK", []):
            incomplete = packets.packet_body(case.root, pid)
        with self.assertRaisesRegex(handoff.Stop, "required attachments"):
            handoff.prepare(case.root, pid, incomplete, case.exp(), ledger=case.ledger)
        self.assertFalse(list(Path(case.root).glob("packets/**/*.md")))
        with self.assertRaisesRegex(handoff.Stop, "correct it under that id"):
            handoff.prepare(case.root, pid + "-v2", packets.packet_body(case.root, pid + "-v2"), case.exp(),
                            supersedes=pid, ledger=case.ledger)
        self.assertFalse(list(Path(case.root).glob("packets/**/*.md")))
        handoff.prepare(case.root, pid, packets.packet_body(case.root, pid), case.exp(), ledger=case.ledger)
        self.assertEqual(case.row()["status"], "draft")
        self.assertEqual(self.resume(case)[0], 0)
        with self.assertRaisesRegex(handoff.Stop, "a correction is a new version"):  # Written bytes never change.
            handoff.prepare(case.root, pid, packets.packet_body(case.root, pid, extra="NOTE: other\n"), case.exp(), ledger=case.ledger)

    def test_refused_close_succeeds_once_its_cause_is_fixed(self):
        from gates import close, common
        with tempfile.TemporaryDirectory() as root:
            folder = Path(root)
            (folder / "input").write_text("fixture")
            common.write_json_atomic({"packets": []}, str(folder / handoff.INDEX))
            for gid in close.required_gates("G1"):
                rec = dict(gate=gid, result="PASS", inputs=[common.ref_of(root, "input")], attempt_id=gid + "-a")
                common.write_json_atomic(rec, str(folder / f"artifacts/gates/{gid}.json"))
            ledger = folder / "ledger"
            args = ["close", root, "--gate", "G1", "--ledger", str(ledger), "--expect-ledger"]

            def run(*command):
                out = io.StringIO()
                with contextlib.redirect_stdout(out):
                    return handoff.main(list(command)), out.getvalue()

            def prefix():
                now = handoff.ledger_prefix(str(ledger))
                return f"{now['lines']}:{now['sha256']}"

            (folder / "input").write_text("changed")
            self.assertEqual(run(*args, prefix())[0], 1)
            self.assertFalse(list(folder.glob(close.CLOSE_DIR + "/*.json")))
            (folder / "input").write_text("fixture")
            ledger.write_text(json.dumps(dict(actor="parent", event="input restored")) + "\n")
            code, text = run(*args, prefix())
            self.assertEqual(code, 0, text)
            self.assertEqual(len(list(folder.glob(close.CLOSE_DIR + "/*.json"))), 1)
            self.assertEqual(run("resume", root, "--ledger", str(ledger))[0], 0)

    def test_published_files_stay_readable(self):
        from gates import common
        with tempfile.TemporaryDirectory() as root:
            plain = Path(root) / "plain"
            plain.touch()
            common.write_once(str(Path(root) / "record.json"), b"{}")
            common.write_once(str(Path(root) / "frozen.json"), b"{}", mode=0o444)
            self.assertEqual((Path(root) / "record.json").stat().st_mode, plain.stat().st_mode)
            self.assertEqual((Path(root) / "frozen.json").stat().st_mode & 0o7777, 0o444)
            self.assertFalse(list(Path(root).glob(".publish-*")))

    def test_interrupted_technical_supersession(self):
        for stage in ("3", "4"):
            with tempfile.TemporaryDirectory() as root:
                techlock._write_once(root, techlock.RECEIPT[stage], b'{"original":true}')
                with patch("gates.techlock.os.remove", side_effect=Interrupted), self.assertRaises(Interrupted):
                    techlock.supersede(root, stage, "revised")
                with self.assertRaises(techlock.Refused):
                    techlock.supersede(root, stage, "different")
                folder = Path(root) / techlock.DIR / "superseded"
                first, = folder.glob("*.json")
                with patch.object(techlock, "now_utc", return_value="2031-01-01T00:00:00Z"):
                    dst = techlock.supersede(root, stage, "revised")
                self.assertEqual(list(folder.glob("*.json")), [Path(root) / dst])
                self.assertEqual(Path(root) / dst, first)
                # Experiment runs read the withdrawal time here. A retry must not move it.
                when = datetime.strptime(first.name.split("_")[1], "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
                self.assertLess(abs((datetime.now(timezone.utc) - when).total_seconds()), 60)

    def test_publish_interruption_does_not_expose_partial_json(self):
        from gates import common
        with tempfile.TemporaryDirectory() as root:
            dest = Path(root) / "receipt.json"
            with patch("gates.common.os.fsync", side_effect=Interrupted), self.assertRaises(Interrupted):
                common.write_once(dest, b"{}")
            self.assertFalse(dest.exists())
            common.write_once(dest, b"{}")
            with self.assertRaises(FileExistsError):
                common.write_once(dest, b"bad")
            self.assertEqual(read(dest), {})
