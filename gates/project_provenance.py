"""Check project execution references without running project code."""
import os
from pathlib import Path

from gates import lineage, lock_mode, provenance
from gates.common import gate_record_read, load_json_strict, ref_current, ref_of, safe_rel, text
from gates.harness.files import versions

OUTPUTS = "artifacts/stage4/outputs.json"
PIN = "artifacts/workflow_pin.json"
LOCK = "artifacts/stage3_technical_lock.json"
IMPLEMENTATIONS = ("ra", "rb", "sql")


def document(root, name):
    path = safe_rel(root, name)
    data, error = load_json_strict(path) if path else (None, True)
    return data if not error and isinstance(data, dict) else {}


def manifest_signals(root, m, impl, execution_id, lock, snapshot, bind):
    """Shared execution checks. The caller binds the track-specific products."""
    signals = set()
    if (m.get("track") != impl or m.get("execution_id") != execution_id
            or m.get("stage3_lock") != lock or m.get("mode") != lock_mode.mode(root)
            or m.get("fixture_only")):
        signals.add("PROV_LOCK_MISMATCH")
    issues = m.get("signals")
    if not isinstance(issues, list) or (not issues and m.get("verdict") != "PASS"):
        signals.add("PROV_TRACE_INCOMPLETE")
    else:
        for issue in issues:
            code = issue.get("code") if isinstance(issue, dict) else issue
            signals.add(code if isinstance(code, str) and code in provenance.CODES else "PROV_TRACE_INCOMPLETE")
    if m.get("end_lock", lock) != lock:
        signals.add("PROV_LOCK_MISMATCH")
    snap = m.get("snapshot")
    start = document(root, "run_start.json")
    multi = "snapshots" in start or "used_sources" in m or "snapshots" in m
    hashes = ["expected_sha256", "before_sha256", "after_sha256"]
    if not multi or isinstance(snap, dict) and snap.get("opened_sha256") is not None:
        hashes.append("opened_sha256")
    if (not isinstance(snap, dict) or snap.get("unchanged", True) is not True
            or any(snap.get(k) != snapshot.get("sha256") for k in hashes)):
        signals.add("PROV_SNAPSHOT_MISMATCH")
    if multi:
        try:
            bind(ref_of(root, "run_start.json"), "PROV_SNAPSHOT_MISMATCH")
            paths = versions(Path(root) / lineage.FAMILY)
            if paths:
                bind(ref_of(root, str(paths[-1].relative_to(root))), "PROV_LOCK_MISMATCH")
            expected = provenance.snapshot_expectations(root, start)
            approved = expected["snapshots"]
            lineage.verify_snapshots(Path(root), approved)
            for item in provenance.snapshot_files(approved.values()):
                bind(dict(path=item["path"], sha256=item["sha256"]), "PROV_SNAPSHOT_MISMATCH")
            signals.update("PROV_" + code for code, _ in provenance.snapshot_issues(m, expected))
        except (ValueError, TypeError, KeyError, OSError):
            signals.add("PROV_SNAPSHOT_MISMATCH")
    sources = m.get("sources")
    if not isinstance(sources, list) or not sources:
        signals.add("PROV_SOURCE_MISMATCH")
    else:
        for src in sources:
            if not isinstance(src, dict):
                signals.add("PROV_SOURCE_MISMATCH")
                continue
            digest = src.get("reviewed_sha256")
            bind(dict(path=src.get("path"), sha256=digest), "PROV_SOURCE_MISMATCH")
            if digest != src.get("staged_sha256") or digest != src.get("after_sha256"):
                signals.add("PROV_SOURCE_MISMATCH")
    bind(m.get("trace"), "PROV_TRACE_INCOMPLETE")
    return signals


def check(g, outputs=None, *, downstream=False):
    root = g.root
    o = document(root, OUTPUTS) if outputs is None else outputs
    pin = document(root, PIN)
    if ("provenance" not in o and not str(pin.get("workflow_version")).startswith("v3.")
            and "snapshots" not in document(root, "run_start.json")):
        g.extra["provenance_status"] = "unverified_v2"
        return
    signals = set()

    def bind(item, code):
        if not ref_current(root, item) or g.use(item["path"]) != item:
            signals.add(code)
            return False
        return True

    if os.path.isfile(os.path.join(root, PIN)):
        g.use(PIN)
    outputs_ref = g.use(OUTPUTS)
    lock = g.use(LOCK)
    ok, _, checked_ref, checked = gate_record_read(root, "G3S")
    snapshot = (checked or {}).get("snapshot") if ok else None
    if ok:
        g.use(checked_ref["path"])
    if not isinstance(snapshot, dict) or not snapshot.get("sha256"):
        signals.add("PROV_SNAPSHOT_MISMATCH")
        snapshot = {}
    ran = o.get("snapshot")
    if not isinstance(ran, dict) or any(ran.get(k) != snapshot.get(k) for k in ("id", "sha256")):
        signals.add("PROV_SNAPSHOT_MISMATCH")
    if isinstance(ran, dict) and "path" in ran:
        bind(dict(path=ran["path"], sha256=ran.get("sha256")), "PROV_SNAPSHOT_MISMATCH")
    p = o.get("provenance")
    p = p if isinstance(p, dict) else {}
    manifests = p.get("manifests")
    manifests = manifests if isinstance(manifests, dict) else {}
    if not text(p.get("execution_id")) or not lock["sha256"] or o.get("fixture_only"):
        signals.add("PROV_LOCK_MISMATCH")
    if set(manifests) != set(IMPLEMENTATIONS):
        signals.add("PROV_TRACE_INCOMPLETE")
    used = None
    for impl in IMPLEMENTATIONS:
        item = manifests.get(impl)
        if not bind(item, "PROV_TRACE_INCOMPLETE"):
            continue
        m = document(root, item["path"])
        signals.update(manifest_signals(root, m, impl, p.get("execution_id"), lock, snapshot, bind))
        if "used_sources" in m:
            if used is not None and used != m["used_sources"]:
                signals.add("PROV_SNAPSHOT_MISMATCH")
            used = m["used_sources"]
        for section in ("fixtures", "outputs"):
            refs = o.get(section)
            refs = refs.get(impl) if isinstance(refs, dict) else None
            if not isinstance(refs, dict) or not refs or refs != m.get(section):
                signals.add("PROV_OUTPUT_MISMATCH")
            else:
                for output in refs.values():
                    bind(output, "PROV_OUTPUT_MISMATCH")
    if downstream:
        for gid in ("G4a", "G4b"):
            ok, _, _, rec = gate_record_read(root, gid)
            if (not ok or rec.get("provenance_verdict") != "PASS" or rec.get("parity_verdict") != "PASS"
                    or any(r not in rec["inputs"] for r in [outputs_ref, *manifests.values()])):
                signals.add("PROV_LOCK_MISMATCH")
    verdict = "FAIL" if signals else "PASS"
    g.extra.update(provenance_verdict=verdict, provenance_signals=sorted(signals), provenance_status=verdict)
    g.add("Execution provenance", not signals, ", ".join(sorted(signals)) or "current")


def parity(g, reports, expected):
    if "provenance_verdict" in g.extra:
        passed = expected > 0 and len(reports) == expected and all(r["match"] for r in reports)
        g.extra["parity_verdict"] = "PASS" if passed else "FAIL"
