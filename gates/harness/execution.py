"""Trusted collection of runner-owned outputs and execution observations."""
import json
import os
import shutil
import subprocess
import tempfile
import time
from contextlib import ExitStack
from pathlib import Path

from gates import provenance as prov
from gates.common import ToolError, sha256_bytes, sha256_file
from . import isolation
from .files import read, save


def snapshot_source(path, track):
    """Mount selection seam for regression tests. No caller-controlled override."""
    return path


def identity(stat):
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


def store(bundle, name, data):
    path = save(bundle / name, data)
    return dict(path=f"gates/provenance/{bundle.name}/{name}", sha256=sha256_file(path))


def invoke(root, bundle, manifest, mode, sources, packet, result, timeout, env):
    track = manifest["track"]
    live = mode == "live"
    name = f"{track}.{mode}"
    with tempfile.TemporaryDirectory() as directory, ExitStack() as stack:
        tmp = Path(directory)
        work = tmp / "work"
        for sub in ("stage4", "input", "out"):
            (work / sub).mkdir(parents=True, exist_ok=True)
        binds = {"/work/input/brief.md": root / "input/brief.md"}
        grants = {"/work/input/brief.md": "brief"}
        # The staging area stays on the host. Only this track's subset is bound.
        for source in sources:
            target = tmp / "code" / source.relative_to(root)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
        for item in manifest["sources"]:
            target = tmp / "code" / item["path"]
            digest = sha256_file(target)
            if item["staged_sha256"] == item["reviewed_sha256"]:
                item["staged_sha256"] = digest
            dest = "/work/" + item["path"]
            binds[dest] = target
            grants[dest] = "source"
        cmd = manifest["command"].copy()
        cmd[0] = manifest["interpreter"]["path"]
        env = env.copy()
        fd = None
        if live:
            snap = manifest["snapshot"]
            approved = root / snap.get("origin", snap["path"])
            if sha256_file(approved) != snap["expected_sha256"]:
                raise ValueError("PROV_SNAPSHOT_MISMATCH: changed approved input")
            mounted = snapshot_source(approved, track)
            fd = os.open(mounted, os.O_PATH | os.O_NOFOLLOW)
            stack.callback(os.close, fd)
            handle = Path(f"/proc/self/fd/{fd}")
            before = identity(os.fstat(fd))
            snap["before_sha256"] = sha256_file(handle)
            grants["/work/input/data.sqlite"] = "snapshot"
            output = f"stage4/{track}_result.json"
            env["HARNESS_LIVE_OUT"] = "/work/" + output
        else:
            source = save(tmp / "packet.json", packet)
            manifest["fixture_sha256"] = sha256_file(source)
            binds["/work/fixtures.json"] = source
            grants["/work/fixtures.json"] = "fixture_packet"
            output = "out/" + result
            cmd += ["--fixtures", "/work/fixtures.json", "--fixture-out", "/work/out"]
            env.update(HARNESS_FIXTURES="/work/fixtures.json", HARNESS_FIXTURE_OUT="/work/out")
        path = work / output
        fresh = not os.path.lexists(path)
        mounts = manifest["runtime"]["mounts"]
        argv = isolation.command(manifest["tools"], tmp, mounts, binds, cmd, fd)
        started = time.time_ns()
        error = ""
        try:
            proc = subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout,
                                  env=env, pass_fds=() if fd is None else (fd,))
            code = proc.returncode
            if code:
                error = f"{track} exited {code}: {proc.stderr[-500:]!r}"
        except subprocess.TimeoutExpired:
            code = None
            error = f"{track} timed out after {timeout} seconds"
        ended = time.time_ns()
        if live:
            snap["after_sha256"] = sha256_file(handle)
            snap["unchanged"] = before == identity(os.fstat(fd)) == identity(mounted.stat())
        for item in manifest["sources"]:
            for p in (tmp / "code" / item["path"], root / item["path"]):
                digest = sha256_file(p)
                if digest != item["reviewed_sha256"]:
                    item["after_sha256"] = digest
        parts = isolation.traces(tmp)
        parsed = prov.parse_traces(parts, cmd[0])
        if code and not parsed["executed"]:
            raise ToolError(f"payload did not start: {error}")
        observed = prov.classify(parsed, root, grants, mounts, track)
        if live:
            opened = any(row["class"] == "snapshot" for row in observed["reads"])
            snap["opened_sha256"] = snap["before_sha256"] if opened else None
        dependencies = manifest["runtime"]["dependencies"]
        known = {d["path"] for d in dependencies}
        for _, path_name, action in parsed["accesses"]:
            if (action == "read" and path_name not in known and prov.under(path_name, mounts)
                    and os.path.isfile(path_name) and prov.under(os.path.realpath(path_name), mounts)):
                dependencies.append(dict(path=path_name, sha256=sha256_file(path_name)))
                known.add(path_name)
        dependencies.sort(key=lambda d: d["path"])
        regular = (fresh and not path.parent.is_symlink() and not path.is_symlink()
                   and path.is_file() and path.stat().st_nlink == 1)
        written = regular and any(p == "/work/" + output and act == "write"
                                  for _, p, act in parsed["accesses"])
        value = None
        if regular:
            try:
                value = read(path)
            except ValueError as exc:
                error = error or str(exc)
        else:
            error = error or f"{track} did not write {path.name}"
        trace = "".join(f"=== pid {pid} ===\n{body}" for pid, body in parts.items())
        inv = dict(exit_code=code, timed_out=code is None, started_epoch_ns=started, ended_epoch_ns=ended,
                   processes=parsed["processes"], complete=parsed["complete"], **observed,
                   written=written, matches=value is not None,
                   trace=store(bundle, name + ".strace", trace.encode()),
                   output=store(bundle, name + ".output.json", path.read_bytes() if regular else b"null\n"))
        manifest["invocations"][mode] = inv
        return value, error


def runtime_identity(root, command, tools, *, model=False):
    if command[0].startswith("stage4/"):
        digest = sha256_file(root / command[0])
        interpreter = dict(path="/work/" + command[0], sha256=digest)
        mounts, env, version = isolation.roots(root), isolation.environment(), digest
    else:
        interpreter, mounts, env, version = isolation.runtime(root, command[0], tools)
    if model:
        env.update(OMP_NUM_THREADS="1", OPENBLAS_NUM_THREADS="1", MKL_NUM_THREADS="1")
    runtime = dict(mounts=mounts, environment=env, version=version, dependencies=[])
    policy = sha256_bytes(json.dumps([runtime, sha256_file(isolation.__file__)], sort_keys=True).encode())
    return dict(interpreter=interpreter, runtime=runtime, isolation_policy_sha256=policy), env
