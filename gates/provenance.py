"""Execution evidence. Trace decoding is independent of producer capture."""
import math
import os
import re
from pathlib import Path

from gates.common import load_json_strict
from gates.producer_trace import _unescape
from gates.version import WORKFLOW_VERSION

TRACKS = ("track_a", "track_b")
MODES = ("fixture", "live")
SCHEMA = "v3/provenance/1"
CODES = {"PROV_" + name for name in (
    "SNAPSHOT_MISMATCH", "UNAUTHORIZED_READ", "NO_SNAPSHOT_OPEN", "SOURCE_MISMATCH",
    "OUTPUT_MISMATCH", "TRACE_INCOMPLETE", "LOCK_MISMATCH")}
SYSTEM = ("/usr", "/lib", "/lib64", "/etc", "/sys", "/dev", "/proc", "/run")
CALL = re.compile(r'(\w+)\((.*)\)\s+=\s+(-?\d+|\?)(?:<(.+)>)?(?: .*)?$')
STRING = re.compile(r'"(?:[^"\\]|\\.)*"')
FORK = {"fork", "vfork", "clone", "clone3"}


def under(path, roots):
    return any(path == p or path.startswith(p + "/") for p in roots)


def parse_traces(parts, executable):
    """Decode -ff -ttt -y output, keeping process boundaries and failed opens."""
    events = []
    complete = bool(parts)
    forks = 0
    for pid, data in parts.items():
        lines = data.splitlines()
        if not data.endswith("\n") or not lines or not re.search(
                r'\+\+\+ (?:exited with \d+|killed by \w+(?: \(core dumped\))?) \+\+\+$', lines[-1]):
            complete = False
        for line in lines:
            line = re.sub(r'^(?:\[pid\s+\d+\]|\d+)\s+', '', line)
            ts = re.match(r'(\d+\.\d+)\s+', line)
            if ts:
                line = line[ts.end():]
            if line.startswith(("--- ", "+++ ")):
                continue
            match = CALL.fullmatch(line)
            if not match:
                complete = False
                continue
            call, args, result, resolved = match.groups()
            ok = result != "?" and int(result) >= 0
            if call in FORK and ok and int(result):
                forks += 1
            events.append((ts[1] if ts else "", pid, call, args, ok, resolved))
    events.sort(key=lambda row: row[0])
    active = False
    opens = 0
    accesses = []
    for _, pid, call, args, ok, resolved in events:
        if call in ("execve", "execveat") and ok and f'"{executable}"' in args.split(", [")[0]:
            active = True
        if not active:
            continue
        if call in ("ptrace", "io_uring_setup", "open_by_handle_at") and ok:
            complete = False
        if not call.startswith(("open", "creat", "rename", "symlink", "link")):
            continue
        strings = list(STRING.finditer(args))
        if not strings:
            complete = False
            continue

        def path_at(i):
            token = strings[i]
            path = _unescape(token.group()[1:-1])
            prefix = args[:token.start()]
            dirs = re.findall(r'(?:AT_FDCWD|\d+)<(/[^>]*)>', prefix)
            return os.path.normpath(os.path.join(dirs[-1] if dirs else "/work", path))

        if call.startswith(("rename", "link")):
            if ok and len(strings) >= 2:
                accesses.append((pid, path_at(1), "write"))
            continue
        if call.startswith("symlink"):
            if ok and len(strings) >= 2:
                target = os.path.join(os.path.dirname(path_at(1)), _unescape(strings[0].group()[1:-1]))
                accesses.append((pid, os.path.normpath(target), "blocked"))
            continue
        opens += 1
        path = _unescape(resolved) if ok and resolved else path_at(0)
        flags = args[strings[0].end():]
        if ok and ("O_WRONLY" in flags or "O_RDWR" in flags or call == "creat"):
            accesses.append((pid, path, "write"))
        if "O_WRONLY" not in flags and "O_PATH" not in flags and call != "creat":
            accesses.append((pid, path, "read" if ok else "blocked"))
    return dict(complete=bool(complete and active and opens and len(parts) >= forks + 1),
                executed=active, processes=len(parts), accesses=accesses)


def classify(parsed, root, grants, runtime, track):
    reads, blocked = set(), set()
    counts = dict(runtime=0, kernel=0, probes=0)
    other = "track_b" if track == "track_a" else "track_a"
    created = set()
    for _, path, action in parsed["accesses"]:
        if action == "write":
            created.add(path)
            continue
        relative = path.removeprefix("/work/")
        kind = grants.get(path)
        if other in Path(relative).name or other in Path(relative).parts:
            kind = "unauthorized"
        elif action == "blocked":
            if under(path, SYSTEM) or under(path, runtime):
                counts["probes"] += 1
                continue
            if kind or not (os.path.exists(path) or (root / relative).exists()):
                continue
            kind = "unauthorized"
        elif not kind:
            if under(path, runtime):
                kind = "runtime"
                if os.access(path, os.W_OK) and os.path.isfile(path):
                    with open(path, "rb") as stream:
                        if stream.read(16) == b"SQLite format 3\0":
                            kind = "unauthorized"
            elif under(path, ("/proc", "/dev", "/sys")):
                kind = "kernel"
            elif path in created or path in ("/", "/work", "/work/stage4", "/work/input", "/work/out", "/tmp"):
                kind = "self_created"
            elif under(path, ("/work", "/tmp")) and not os.path.exists(path) and not (root / relative).exists():
                kind = "self_created"
            else:
                kind = "unauthorized"
        if kind in counts:
            counts[kind] += 1
        else:
            (blocked if action == "blocked" else reads).add((relative, kind))
    def rows(items):
        return [dict(path=p, **{"class": k}) for p, k in sorted(items)]
    return dict(reads=rows(reads), blocked=rows(blocked), counts=counts)


def evaluate(manifest, expected):
    """Pure comparison of observations with trusted run and replay identities."""
    m = manifest
    issues = {}

    def signal(code, subject, modes=MODES):
        issues.setdefault(("PROV_" + code, subject), set()).update(modes)

    lock = m["stage3_lock"]
    if any(m[k] != expected[k] for k in ("execution_id", "mode", "workflow_version", "stage3_lock")) or (
            m["end_lock"] != lock or m["workflow_version"] != WORKFLOW_VERSION):
        signal("LOCK_MISMATCH", lock["path"])
    for source in m["sources"]:
        if len({source[k] for k in ("reviewed_sha256", "staged_sha256", "after_sha256")} |
               {expected["sources"].get(source["path"])}) != 1:
            signal("SOURCE_MISMATCH", source["path"])
    snap = m["snapshot"]
    if (not snap["unchanged"] or snap["opened_sha256"] not in (None, expected["snapshot_sha256"])
            or any(snap[k] != expected["snapshot_sha256"] for k in
                   ("expected_sha256", "before_sha256", "after_sha256"))):
        signal("SNAPSHOT_MISMATCH", snap["path"], ["live"])
    for mode, inv in m["invocations"].items():
        if inv["timed_out"]:
            continue
        if not inv["complete"]:
            signal("TRACE_INCOMPLETE", inv["trace"]["path"], [mode])
        elif mode == "live" and not any(r["class"] == "snapshot" and r["path"] == snap["path"]
                                       for r in inv["reads"]):
            signal("NO_SNAPSHOT_OPEN", snap["path"], [mode])
        for row in inv["reads"] + inv["blocked"]:
            if row["class"] == "unauthorized":
                signal("UNAUTHORIZED_READ", row["path"], [mode])
        if (inv["complete"] and not inv["written"]) or not inv["matches"] or inv["output"]["sha256"] != expected["outputs"][mode]:
            signal("OUTPUT_MISMATCH", inv["output"]["path"], [mode])
    return [dict(code=c, track=m["track"], invocations=sorted(modes), subject=p)
            for (c, p), modes in sorted(issues.items())]


def stable(m):
    return {**m, "invocations": {k: {f: v[f] for f in ("exit_code", "output", "matches", "written", "complete")}
                                 for k, v in m["invocations"].items()}}


def check(condition):
    if not condition:
        raise ValueError("invalid execution provenance")


def keys(obj, names):
    check(isinstance(obj, dict) and set(obj) == set(names.split()))
    for key, value in obj.items():
        if key == "opened_sha256" and value is None:
            continue
        if key.endswith("sha256"):
            check(isinstance(value, str) and re.fullmatch("[0-9a-f]{64}", value))
        elif key in ("path", "subject"):
            check(isinstance(value, str) and value and "\0" not in value)


def validate(m):
    keys(m, "schema emitted_by case_id workflow_version workflow_commit mode execution_id track stage3_lock "
         "end_lock rule_sha256 runners command parameters entry tools interpreter runtime isolation_policy_sha256 "
         "snapshot sources invocations fixture_sha256 signals verdict")
    check(m["schema"] == SCHEMA and m["emitted_by"] == "gates.harness.execution"
          and m["workflow_version"] == WORKFLOW_VERSION and m["mode"] in ("REAL", "SIMULATED")
          and m["track"] in TRACKS and m["verdict"] in ("PASS", "FAIL"))
    for key in ("execution_id", "case_id", "workflow_commit"):
        check(isinstance(m[key], str) and m[key])
    check(re.fullmatch(r"[\w][\w.-]{2,119}", m["execution_id"]))
    for key in ("stage3_lock", "end_lock", "runners", "entry", "interpreter"):
        keys(m[key], "path sha256")
    keys(m["tools"], "strace bwrap")
    for tool in m["tools"].values():
        keys(tool, "path sha256 version")
        check(isinstance(tool["version"], str) and tool["version"])
    keys(m["parameters"], "tolerances fixture_result")
    params = m["parameters"]
    check(isinstance(params["fixture_result"], str) and Path(params["fixture_result"]).name == params["fixture_result"]
          and params["fixture_result"].endswith(".json") and isinstance(params["tolerances"], dict))
    for name, value in params["tolerances"].items():
        check(re.fullmatch(r"\w+", name) and type(value) in (int, float) and value >= 0 and math.isfinite(value))
    keys(m["runtime"], "mounts environment dependencies version")
    check(isinstance(m["runtime"]["version"], str) and m["runtime"]["version"])
    check(isinstance(m["runtime"]["dependencies"], list))
    for dependency in m["runtime"]["dependencies"]:
        keys(dependency, "path sha256")
    env = m["runtime"]["environment"]
    threads = " OMP_NUM_THREADS OPENBLAS_NUM_THREADS MKL_NUM_THREADS" if "OMP_NUM_THREADS" in env else ""
    keys(env, "PATH LANG LC_ALL TZ HOME TMPDIR PWD" + threads)
    check(all(env[k] == "1" for k in threads.split()))
    for values in (m["command"], m["runtime"]["mounts"]):
        check(isinstance(values, list) and values and all(isinstance(s, str) and s for s in values))
    check(all(isinstance(s, str) for s in m["runtime"]["environment"].values()))
    origin = "origin" in m["snapshot"]
    if origin:
        check(re.fullmatch(r"outcomes/v[1-9]\d*/outcomes\.sqlite", m["snapshot"]["origin"]))
    keys(m["snapshot"], "path expected_sha256 before_sha256 opened_sha256 after_sha256 read_only unchanged"
         + (" origin" if origin else ""))
    check(m["snapshot"]["read_only"] is True and type(m["snapshot"]["unchanged"]) is bool
          and m["snapshot"]["path"] == "input/data.sqlite")
    check(isinstance(m["sources"], list) and m["sources"])
    for source in m["sources"]:
        keys(source, "path reviewed_sha256 staged_sha256 after_sha256")
    keys(m["invocations"], "fixture live")
    for mode, inv in m["invocations"].items():
        keys(inv, "exit_code timed_out started_epoch_ns ended_epoch_ns processes complete reads blocked "
             "counts written matches trace output")
        for flag in ("timed_out", "complete", "written", "matches"):
            check(type(inv[flag]) is bool)
        check(inv["exit_code"] is None if inv["timed_out"] else type(inv["exit_code"]) is int)
        keys(inv["counts"], "runtime kernel probes")
        for n in (inv["processes"], inv["started_epoch_ns"], inv["ended_epoch_ns"], *inv["counts"].values()):
            check(type(n) is int and n >= 0)
        check(inv["ended_epoch_ns"] >= inv["started_epoch_ns"])
        for field, suffix in (("trace", "strace"), ("output", "output.json")):
            keys(inv[field], "path sha256")
            check(inv[field]["path"] == f"gates/provenance/{m['execution_id']}/{m['track']}.{mode}.{suffix}")
        check(isinstance(inv["reads"], list) and isinstance(inv["blocked"], list))
        for row in inv["reads"] + inv["blocked"]:
            keys(row, "path class")
            check(row["class"] in ("snapshot", "brief", "source", "fixture_packet", "self_created",
                                    "runtime", "kernel", "unauthorized"))
    opened = any(r["class"] == "snapshot" and r["path"] == m["snapshot"]["path"]
                 for r in m["invocations"]["live"]["reads"])
    check(opened == (m["snapshot"]["opened_sha256"] is not None))
    check(len({s["path"] for s in m["sources"]}) == len(m["sources"]))
    check(m["entry"]["path"] in m["command"] and m["entry"]["path"] in {s["path"] for s in m["sources"]})
    check(isinstance(m["signals"], list))
    for issue in m["signals"]:
        keys(issue, "code track invocations subject")
        check(issue["code"] in CODES and issue["track"] == m["track"]
              and issue["invocations"] in (["live"], ["fixture"], list(MODES)))
    expected = dict(execution_id=m["execution_id"], mode=m["mode"], workflow_version=WORKFLOW_VERSION,
                    stage3_lock=m["stage3_lock"], snapshot_sha256=m["snapshot"]["expected_sha256"],
                    sources={s["path"]: s["reviewed_sha256"] for s in m["sources"]},
                    outputs={k: v["output"]["sha256"] for k, v in m["invocations"].items()})
    check(m["signals"] == evaluate(m, expected))
    check((m["verdict"] == "FAIL") == bool(m["signals"] or any(
        v["timed_out"] for v in m["invocations"].values())))
    check(m["verdict"] == "FAIL" or not m["signals"] and all(
        v["complete"] and v["written"] and v["matches"] and not v["timed_out"]
        for v in m["invocations"].values()))


def load(path):
    check(not path.is_symlink() and path.is_file() and path.stat().st_mode & 0o7777 == 0o444)
    manifest, error = load_json_strict(path)
    check(not error)
    validate(manifest)
    return manifest
