"""Test double for namespace-restricted hosts. Only for this suite's trusted synthetic scripts.

Stage granted files in fresh directories and observe actual reads/writes with Linux inotify.
This supplies synthetic trace events for the gate, with no isolation or security guarantees.
"""
import ctypes
import os
import shutil
import struct
import subprocess
import sys
from pathlib import Path


def command(tools, tmp, mounts, binds, payload, fd=None, snapshot_fds=None):
    work = tmp / "work"
    for name, path in binds.items():
        dest = work / name.removeprefix("/work/")
        dest.parent.mkdir(exist_ok=True, parents=True)
        shutil.copyfile(path, dest)
    descriptors = dict(snapshot_fds or {})
    if fd is not None:
        descriptors["input/data.sqlite"] = fd
    for name, descriptor in descriptors.items():
        (work / name).parent.mkdir(exist_ok=True, parents=True)
        shutil.copyfile(f"/proc/self/fd/{descriptor}", work / name)
    return [sys.executable, __file__, str(work), *payload]


def run(work, payload):
    libc = ctypes.CDLL(None)
    fd = libc.inotify_init1(os.O_NONBLOCK)
    directories = {}
    for path in [work, *(p for p in work.rglob("*") if p.is_dir())]:
        watch = libc.inotify_add_watch(fd, os.fsencode(path), 3)  # IN_ACCESS | IN_MODIFY
        if watch < 0:
            raise OSError("Cannot observe temporary rehearsal files")
        directories[watch] = path.relative_to(work)

    def local(arg):
        return str(work / arg[6:]) if arg.startswith("/work/") else arg

    env = {k: local(v) for k, v in os.environ.items()}
    status = subprocess.run(list(map(local, payload)), cwd=work, env=env).returncode
    events = [f'execve("{payload[0]}", [], 0x0) = 0']
    while True:
        try:
            data = os.read(fd, 65536)
        except BlockingIOError:
            break
        while data:
            watch, mask, _, size = struct.unpack_from("iIII", data)
            name = os.fsdecode(data[16:16+size].split(b"\0")[0])
            data = data[16+size:]
            if name:
                path = directories[watch] / name
                flags = "O_WRONLY" if mask & 2 else "O_RDONLY"
                events.append(f'openat(AT_FDCWD, "{path}", {flags}) = 3</work/{path}>')
    os.close(fd)
    events.append(f"+++ exited with {status} +++")
    (work.parent / "t.1").write_text("\n".join(events) + "\n")
    return status


if __name__ == "__main__":
    sys.exit(run(Path(sys.argv[1]), sys.argv[2:]))
