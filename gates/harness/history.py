"""Move unlocked drafts without losing their receipt hashes or disclosure checks."""
import re
import time
from datetime import datetime
from pathlib import Path

from gates import lineage
from gates.common import sha256_file
from .files import base, files, next_path, read, require, save, stamp, version, versions


def archived(directory):
    folder = directory / "history"
    require(not folder.is_symlink(), "symlink history")
    index = folder / "index.json"
    entries = read(index) if index.exists() else []
    require(isinstance(entries, list), "Invalid history index")
    indexed = {}
    for i, entry in enumerate(entries):
        name = entry["filename"]
        path = folder / name
        require(Path(name).name == name and path.is_file() and not path.is_symlink()
                and name not in indexed and set(entry) == {"filename", "sha256", "timestamp", "reason"}
                and sha256_file(path) == entry["sha256"] and datetime.fromisoformat(entry["timestamp"]).tzinfo
                and entry["reason"].strip(),
                "Invalid history entry")
        indexed[name] = entry["reason"]
        if i:
            require(read(folder / f"index_v{i}.json") == entries[:i], "Changed history index")
    for path in files(folder):
        if path == index or (path.parent == folder and (m := re.fullmatch(r"index_v([1-9]\d*).json", path.name))
                             and int(m[1]) < len(entries)):
            continue
        yield path, indexed.get(path.name, "")


# Names that latest() reads as one family.
ALIASES = (("stage1_decision.md", "stage1_framing.md"), ("stage2_question.md", "stage2_framing.md"),
           ("stage2_catalog.json", "stage2_profile.json"), ("fixtures.json", "stage3_fixtures_expected.json"),
           ("stage5_submission.json", "stage5_answer.json", "submission.json"))


def check_successor(directory, path):
    """Archiving the newest draft must never bring an older one back into force."""
    name = base(path).name
    names = next((group for group in ALIASES if name in group), (name,))
    others = [version(p) for n in names for p in versions(directory / n) if p != path]
    require(not others or max(others) >= version(path),
            f"Archiving {path.name} would revive version {max(others, default=0)}. "
            f"Save its successor {next_path(base(path)).name} first")


def archive(root, stage, filename, reason):
    from .catalog import check_statistics
    directory = root / f"stage{stage}"
    path = directory / filename
    require(Path(filename).name == filename and path.is_file() and not path.is_symlink()
            and base(path).name not in ("lock.json", "index.json", Path(lineage.SUPERSEDED).name),
            "Name a stage draft file")
    require(not versions(directory / "lock.json"), "Only supersede drafts before the first stage lock")
    require(filename != ".index.tmp" and not filename.endswith((".pyc", ".pyo")), "Invalid draft name")
    require(reason.strip(), "Give a supersession reason")
    if stage <= 3:
        check_statistics(reason, set(), "", "", "supersession reason", workflow=True)
    list(archived(directory))
    folder = directory / "history"
    target = folder / filename
    require(not target.exists(), "Already archived")
    check_successor(directory, path)
    folder.mkdir(exist_ok=True)
    index = folder / "index.json"
    entries = read(index) if index.exists() else []
    if base(path) == root / lineage.FAMILY and version(path) > lineage.superseded(root):
        lineage.supersede(root, filename, reason)
    if entries:
        save(folder / f"index_v{len(entries)}.json", index.read_bytes())
    entries.append(dict(filename=filename, sha256=sha256_file(path), timestamp=stamp(time.time_ns()), reason=reason))
    pending = save(folder / ".index.tmp", entries)
    path.rename(target)
    pending.replace(index)
    return target
