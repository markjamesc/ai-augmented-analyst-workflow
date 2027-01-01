"""Linux isolation and observation for a single disposable invocation."""
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from gates.common import ToolError, sha256_file
from gates.provenance import parse_traces

SYSTEM_PATH = "/usr/bin:/bin"
SYSCALLS = ("?open,openat,?openat2,?creat,execve,?execveat,clone,?clone3,?fork,?vfork,"
            "?link,linkat,?symlink,symlinkat,?rename,renameat,?renameat2,"
            "?open_by_handle_at,?io_uring_setup,ptrace")
BASE = ("/usr/bin", "/usr/lib", "/usr/lib64", "/usr/share/zoneinfo", "/usr/share/locale",
        "/bin", "/lib", "/lib64", "/etc/ld.so.cache", "/etc/localtime", "/etc/R")
# R calls this path directly. Debian links it through /etc/alternatives.
LINKED = ("/usr/bin/which",)


def environment(prefix=None):
    """Sort by code point, as SQLite does, and still read accented text. LC_ALL=C makes R refuse UTF-8 names."""
    return dict(PATH=(str(prefix / "bin") + ":" if prefix else "") + SYSTEM_PATH,
                LANG="C", LC_CTYPE="C.UTF-8", TZ="UTC", HOME="/tmp", TMPDIR="/tmp", PWD="/work")


def tool(name):
    path = shutil.which(name, path=SYSTEM_PATH)
    if not path:
        raise ToolError(f"missing {name}")
    return path


def probe(cmd, **kwargs):
    with subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          stdin=subprocess.DEVNULL, **kwargs) as proc:
        try:
            out, err = proc.communicate(timeout=15)
        except subprocess.TimeoutExpired as exc:
            proc.kill()
            proc.communicate()
            raise ToolError("isolation probe timed out") from exc
        if proc.returncode:
            raise ToolError(f"isolation probe failed: {err[-500:]!r}")
        return out.decode().strip()


def link_names(names, exposed):
    """Find the one hidden name each link needs. Its file must already be exposed."""
    def visible(path):
        return any(path.is_relative_to(p) for p in exposed)

    for name in names:
        path = Path(name)
        if not path.is_file() or not visible(path.resolve()):
            continue
        while path.is_symlink():
            path = Path(os.path.normpath(path.parent / os.readlink(path)))
            if not visible(path):
                yield path  # The read-only bind follows any remaining links.
                break


def roots(root, extra=()):
    paths = []
    for name in (*BASE, *extra):
        path = Path(name)
        resolved = path.resolve()
        if (resolved in (Path("/"), Path.home()) or root.is_relative_to(resolved)
                or resolved.is_relative_to(root)):
            raise ToolError(f"unsafe runtime mount {path}")
        if path.exists() and not any(path.is_relative_to(p) for p in paths):
            paths.append(path)
    return list(map(str, paths + list(link_names(LINKED, paths))))


def runtime(root, name, tools):
    path = shutil.which(name) if name == "Rscript" else shutil.which(name, path=SYSTEM_PATH)
    if not path and name in ("Rscript", "python", "python3"):
        path = shutil.which(name)
    if not path:
        raise ToolError(f"missing interpreter {name}")
    binary = Path(path).resolve()
    prefix = binary.parent.parent
    extra = [] if prefix == Path("/usr") else [prefix]
    mounts = roots(root, extra)
    env = environment(prefix)
    # Probe the selected interpreter under the same boundary as track code.
    with tempfile.TemporaryDirectory() as directory:
        tmp = Path(directory)
        (tmp / "work").mkdir()
        if name == "Rscript":
            args = ["--vanilla", "-e", 'cat(R.version.string,.libPaths(),sep="\\n")']
        elif name in ("python", "python3"):
            args = ["-I", "-c", "import sys; print(sys.version.split()[0])"]
        else:
            args = []
        if args:
            lines = probe(command(tools, tmp, mounts, {}, [str(binary), *args]), env=env).splitlines()
            if not lines:
                raise ToolError("missing interpreter version")
            version = lines[0]
            if name == "Rscript":
                mounts = roots(root, [*extra, *lines[1:]])
        else:
            version = sha256_file(binary)
    return dict(path=str(binary), sha256=sha256_file(binary)), mounts, env, version


def command(tools, tmp, mounts, binds, payload, fd=None, snapshot_fds=None):
    args = [tools["strace"]["path"], "-ff", "-q", "-ttt", "-y", "--kill-on-exit",
            "-s", "65535", "-e", "trace=" + SYSCALLS, "-o", str(tmp / "t"),
            tools["bwrap"]["path"], "--unshare-all", "--unshare-net", "--unshare-user",
            "--disable-userns", "--cap-drop", "ALL", "--die-with-parent",
            "--new-session", "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp",
            "--bind", str(tmp / "work"), "/work", "--chdir", "/work"]
    for path in mounts:
        args.extend(["--ro-bind", path, path])
    for target, source in binds.items():
        args.extend(["--ro-bind", str(source), target])
    if fd is not None:
        args.extend(["--ro-bind-fd", str(fd), "/work/input/data.sqlite"])
    for relative, descriptor in (snapshot_fds or {}).items():
        args.extend(["--ro-bind-fd", str(descriptor), "/work/" + relative])
    return args + ["--", *payload]


def traces(tmp):
    return {p.suffix[1:]: p.read_text(errors="replace") for p in sorted(tmp.glob("t.*"))}


CANARY = """
import os, socket, subprocess, sys
subprocess.check_call([sys.executable, '-c', 'assert open("/work/granted").read()=="grant"'])
try: open(sys.argv[1])
except FileNotFoundError: pass
else: sys.exit(10)
try: open('/work/granted','w')
except OSError: pass
else: sys.exit(11)
assert socket.if_nameindex() == [(1, 'lo')]
assert socket.socket().connect_ex(('192.0.2.1', 80)) != 0
"""


def canary(root):
    try:
        tools = {}
        for name in ("strace", "bwrap"):
            path = tool(name)
            tools[name] = dict(path=path, sha256=sha256_file(path),
                               version=probe([path, "--version"], env=environment()).splitlines()[0])
        with tempfile.TemporaryDirectory() as directory:
            tmp = Path(directory)
            (tmp / "work").mkdir()
            (tmp / "grant").write_text("grant")
            hidden = tmp / "hidden"
            hidden.touch()
            python = tool("python3")
            args = command(tools, tmp, roots(root), {"/work/granted": tmp / "grant"},
                           [python, "-c", CANARY, str(hidden)])
            probe(args, env=environment())
            parts = traces(tmp)
            parsed = parse_traces(parts, python)
            if not parsed["complete"] or not any(
                    path == "/work/granted" and action == "read" and "assert open" in parts[pid]
                    and str(hidden) not in parts[pid] for pid, path, action in parsed["accesses"]):
                raise ToolError("incomplete isolation canary trace")
        return tools
    except (OSError, subprocess.SubprocessError, ValueError, IndexError) as exc:
        raise ToolError(f"isolation unavailable: {exc}") from exc
