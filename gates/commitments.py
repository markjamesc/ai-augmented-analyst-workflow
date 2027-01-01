"""Append owner commitments after lock and freeze outcome-free Stage 1 history."""
import argparse
import fcntl
import json
import os
import re
import sys
from datetime import date, datetime
from pathlib import Path

from gates import holds
from gates.common import HEX64, now_utc, sha256_bytes, text
from gates.fragility import numeric
from gates.harness.files import REPO, latest, next_path, read, require, save, versions

REQUESTS = REPO / "requests"
LEDGER = REQUESTS / "commitments.jsonl"
SNAPSHOT = "gates/commitments/stage1.json"
DOMAIN = re.compile(r"[a-z][a-z0-9_]*")
IDENT = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]*")
BASE = set("schema_version event recorded_at commitment_id source_ref source_date provenance_status".split())
FIELDS = set("case_id domain scope kind value unit operator expiry supersedes hold_id".split())
# The Designer reads this at Stage 1, when the owner must not be asked. The Parent holds the full index.
PRIVATE = "Condition recorded at Stage 5. Ask the Parent."
# The ledger keeps its first wording, so that a repeated append still matches. The view never shows it.
RECORDED = "Condition recorded at Stage 5. Ask the owner."


def unique(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs), "duplicate keys")
    return obj


def validate(row, active, seen):
    require(isinstance(row, dict), "expected object")
    event = row.get("event")
    require(event in ("activated", "superseded", "expired"), "invalid event")
    require(row.keys() == (BASE | FIELDS if event == "activated" else BASE), "unexpected or missing fields")
    key, ref = row["commitment_id"], row["source_ref"]
    require(type(row["schema_version"]) is int and row["schema_version"] == 1 and
            text(key) and all(IDENT.fullmatch(x) for x in key.split("/")), "invalid schema or id")
    require(isinstance(ref, dict) and ref.keys() == {"path", "sha256"} and text(ref["path"])
            and HEX64.fullmatch(ref["sha256"]), "invalid source reference")
    require(holds.iso(row["source_date"]) and "T" in row["recorded_at"]
            and datetime.fromisoformat(row["recorded_at"].replace("Z", "+00:00")).tzinfo, "invalid date")
    provenance = row["provenance_status"]
    require(provenance in ("verified_v3", "owner_statement", "unverified_v2"), "invalid provenance")
    if event != "activated":
        prior = active.get(key)
        require(prior, "no active commitment")
        if prior["kind"] == "hold":
            require(prior["provenance_status"] == provenance == "verified_v3" and event == "superseded",
                    "cannot release hold")
        del active[key]
        return
    require(key not in seen, "use a new id with supersedes")
    kind, value, scope = row["kind"], row["value"], row["scope"]
    require(kind in ("threshold", "policy", "commitment", "hold") and DOMAIN.fullmatch(row["domain"])
            and IDENT.fullmatch(row["case_id"]), "invalid kind, domain or case")
    require(row["expiry"] is None or holds.iso(row["expiry"]), "invalid expiry")
    old = row["supersedes"]
    if kind == "hold":
        require(IDENT.fullmatch(row["hold_id"]) and text(scope) and old is None
                and value is row["unit"] is row["operator"] is None, "invalid hold")
        require((provenance == "unverified_v2" and key == row["hold_id"]) or
                (provenance == "verified_v3" and key == row["case_id"] + "/" + row["hold_id"]),
                "invalid hold identity")
    else:
        require(IDENT.fullmatch(key) and IDENT.fullmatch(scope) and row["hold_id"] is None
                and (numeric(value) or text(value)), "invalid commitment")
        require(row["operator"] in (None, ">", ">=", "<", "<=", "==", "!=")
                and (row["unit"] is None or text(row["unit"])), "invalid comparison")
        if kind == "threshold":
            require(numeric(value) and row["unit"] and row["operator"], "invalid threshold")
        if old is not None:
            prior = active.get(old)
            require(prior and prior["domain"] == row["domain"] and prior["kind"] == kind
                    and (not prior["expiry"] or prior["expiry"] >= row["source_date"]), "invalid supersedes")
            del active[old]
    seen.add(key)
    active[key] = row


def fold(data):
    active, seen, events = {}, set(), []
    for n, line in enumerate(data.splitlines(), 1):
        try:
            row = json.loads(line.decode(), object_pairs_hook=unique)
            json.dumps(row, allow_nan=False)
            validate(row, active, seen)
            events.append(row)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"LEDGER_INVALID line {n}: {exc}") from exc
    return active, events


def project(rows, domain, as_of):
    """Allow-list the advisor fields. Dates prompt review, never release a hold."""
    view = dict(schema_version=1, as_of=as_of, domain=domain, commitments=[], holds=[])
    for row in rows:
        if domain and row["domain"] not in (domain, None):
            continue
        expiry = row["expiry"]
        overdue = expiry and expiry < as_of
        item = {k: row[k] for k in ("commitment_id", "scope", "source_date", "expiry", "provenance_status")}
        item.update(source=row["case_id"], review="no review date" if not expiry else "overdue" if overdue else "current")
        if row["kind"] == "hold":
            if row["source_ref"]["path"].startswith("stage5/") or row["scope"] == RECORDED:
                item["scope"] = PRIVATE
            if not row["domain"]:
                item["domain"] = "unclassified"
            view["holds"].append(dict(item, status="active"))
        elif not overdue:
            item.update({k: row[k] for k in ("kind", "value", "unit", "operator")})
            view["commitments"].append(item)
    return view


def view(domain=None, ledger=LEDGER, as_of=None, directory=REQUESTS):
    require(domain is None or DOMAIN.fullmatch(domain), "invalid domain")
    active, events = fold(ledger.read_bytes() if ledger.exists() else b"")
    index = {}
    for line in (directory / "index.md").read_text().splitlines():
        cells = [x.strip() for x in line.strip().strip("|").split("|")]
        if len(cells) == 5 and holds.iso(cells[0]):
            case = cells[4].split("]")[0].rstrip("/").split("/")[-1].lstrip("[")
            index[sha256_bytes(line.encode())] = dict(case=case, date=cells[0], locked_decision=cells[2])
    domains = {r["domain"] for r in events if r["event"] == "activated"}
    if domain and domain not in domains:
        print("Unknown domain. Known domains:", ", ".join(sorted(domains)), file=sys.stderr)
    covered = {r["case_id"] for r in events if r["event"] == "activated"}
    print(sum(i["case"] not in covered for i in index.values()), "index cases without ledger entries", file=sys.stderr)
    for legacy in read(directory / "legacy_holds.json"):
        key = legacy["hold_id"]
        seed = active.get(key)
        if seed:
            require(seed["kind"] == "hold" and seed["case_id"] == legacy["case_id"]
                    and seed["source_ref"] == legacy["source_ref"], "invalid legacy hold reference")
        label = seed["domain"] if seed else None
        source = index[legacy["source_ref"]["sha256"]]
        require(legacy["status"] == "active", "invalid legacy hold")
        active[key] = dict(legacy, commitment_id=key, domain=label, kind="hold", expiry=None, source_date=source["date"])
    result = project(active.values(), domain, as_of or date.today().isoformat())
    if domain is None:
        result["index"] = list(index.values())
    return result


def checked_view(view):
    """Validate the saved projection locally, without consulting later events."""
    require(isinstance(view, dict) and view.get("schema_version") == 1 and holds.iso(view.get("as_of"))
            and isinstance(view.get("commitments"), list) and isinstance(view.get("holds"), list),
            "invalid commitments view")
    keys = set()
    for family in ("commitments", "holds"):
        for item in view[family]:
            require(isinstance(item, dict) and text(item.get("commitment_id"))
                    and item["commitment_id"] not in keys and text(item.get("scope"))
                    and text(item.get("source")) and holds.iso(item.get("source_date")),
                    "invalid commitment reference")
            keys.add(item["commitment_id"])
            if family == "holds":
                require(item.get("status") == "active" and not {"value", "unit", "operator"} & item.keys(),
                        "invalid hold projection")
            else:
                expiry = item.get("expiry")
                require(expiry is None or holds.iso(expiry) and expiry >= view["as_of"], "expired commitment")
    return view


def freeze(root, domain, ledger, new):
    path = root / SNAPSHOT
    prior = versions(path)
    if prior and not new:
        require(domain is None or read(prior[-1]).get("domain") == domain,
                "frozen commitments use a different domain. Use --new to refresh.")
        return prior[-1]
    require(new or not versions(root / "stage1/lock.json"),
            "Stage 1 locked. Continue without the ledger or use --new to reopen.")
    if new:
        print("Gate and lock Stage 1 and later stages again.", file=sys.stderr)
    return save(next_path(path), view(domain, ledger))


def from_hold(row, domain, registration):
    ref = row["source_ref"]
    scope = ref["quote"] if ref["path"].startswith(("stage1/", "stage2/", "stage3/")) else RECORDED
    key = row["case_id"] + "/" + row["hold_id"]
    if row["status"] == "superseded":
        return dict(event="superseded", commitment_id=key, source_ref=registration["holds_ref"])
    return dict(event="activated", commitment_id=key, case_id=row["case_id"], kind="hold",
                hold_id=row["hold_id"], domain=domain, scope=scope, source_date=row["date"],
                source_ref={k: ref[k] for k in ("path", "sha256")} if ref["sha256"] else registration["holds_ref"],
                expiry=row["expiry"] if holds.iso(row["expiry"]) else None,
                value=None, operator=None, unit=None, supersedes=None)


def prepare(rows, run, source, day):
    from gates import stage1_advisor as advisor
    from gates.harness import evidence

    require(isinstance(rows, list), "expected an array of rows")
    if run:
        evidence.locked_snapshot(run, 5)
        require(holds.registered(run), "register holds first")
        reg = read(latest(run / "gates/holds", "registered.json"))
        registered = {r["hold_id"]: r for r in reg["holds"]}
        source = latest(run / "stage1", "stage1_decision.md", "stage1_framing.md")
        day = read(latest(run / "stage1", "lock.json"))["locked_at"][:10]
        log = latest(run / "logs/stakeholder", "stage1.md").read_text()
        allowed = advisor.Recap.read(advisor.captured_blocks(log)[-1]).values[0]
    else:
        require(holds.iso(day), "supply --date YYYY-MM-DD")
    data = source.read_bytes()
    body = data.decode()
    if not run:
        allowed = advisor.numbers(body)
    ref = dict(path=str(source.relative_to(run)) if run else source.name, sha256=sha256_bytes(data))
    for obj in rows:
        require(isinstance(obj, dict), "expected row object")
        row = dict(obj)
        if run and row.keys() == {"hold_id", "domain"}:
            hold = registered.get(row["hold_id"])
            require(hold, "unknown registered hold")
            if hold["provenance_status"] == "unverified_v2":
                continue
            row = from_hold(hold, row["domain"], reg)
            if row["event"] == "superseded":
                day5 = read(latest(run / "stage5", "lock.json"))["locked_at"][:10]
                row["source_date"] = day5
        else:
            require(not (row.keys() & (BASE - {"event", "commitment_id"})) and row.get("kind") != "hold",
                    "use registered holds and generated references")
            if row.setdefault("event", "activated") == "activated":
                row.setdefault("case_id", reg["case_id"] if run else source.stem)
                require(not run or row["case_id"] == reg["case_id"], "wrong case")
                for k in ("hold_id", "unit", "operator", "expiry", "supersedes"):
                    row.setdefault(k, None)
                value = row.get("value")
                require(numeric(value) or text(value) and value in body, "expected exact source quote")
                quantities = advisor.numbers(advisor.leaf_text(value))
                require(advisor.numbers(advisor.leaf_text([row.get("unit"), row.get("scope")])) <= allowed,
                        "scope or unit number absent from confirmed source")
                require((not numeric(value) or quantities) and quantities <= allowed,
                        "value absent from confirmed source")
            else:
                require(not run and text(row.get("commitment_id")) and row["commitment_id"] in body,
                        "cite the id in a written owner decision")
        yield dict(schema_version=1, recorded_at=now_utc(), source_date=day, source_ref=ref,
                   provenance_status="verified_v3" if run else "owner_statement") | row


def append(ledger, rows, *, run=None, source=None, day=None):
    from gates import lock_mode
    if run:
        require(not any(p.is_symlink() for p in (run, *run.parents)), "symlink in run path")
        run = run.resolve(strict=True)
        require(not ledger.resolve().is_relative_to(run), "ledger must be outside the run")
        if lock_mode.mode(run) == "SIMULATED":
            require(ledger.resolve() != LEDGER.resolve() and not (ledger.exists() and LEDGER.exists()
                    and ledger.samefile(LEDGER)), "simulation requires a separate --ledger")
    batch = list(prepare(rows, run, source, day))
    # Lock the directory so even the first append can be validated before creation.
    fd = os.open(ledger.parent, os.O_RDONLY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        before = ledger.read_bytes() if ledger.exists() else b""
        _, events = fold(before)
        extra = b""
        for row in batch:
            if any(dict(old, recorded_at=row["recorded_at"]) == row for old in events):
                continue
            extra += (json.dumps(row, allow_nan=False) + "\n").encode()
            events.append(row)
        if extra:
            if before and not before.endswith(b"\n"):
                extra = b"\n" + extra
            fold(before + extra)
            with ledger.open("ab") as out:
                out.write(extra)
    finally:
        os.close(fd)


def main():
    cli = argparse.ArgumentParser()
    commands = cli.add_subparsers(dest="action", required=True)
    show = commands.add_parser("view")
    show.add_argument("--domain")
    show.add_argument("--out", type=Path)
    add = commands.add_parser("append")
    group = add.add_mutually_exclusive_group(required=True)
    group.add_argument("--run", type=Path)
    group.add_argument("--source", type=Path)
    add.add_argument("--date")
    add.add_argument("--file", type=Path, required=True)
    for parser in (show, add):
        parser.add_argument("--ledger", type=Path, default=LEDGER)
    a = cli.parse_args()
    try:
        if a.action == "append":
            append(a.ledger, read(a.file), run=a.run, source=a.source, day=a.date)
        else:
            result = view(a.domain, a.ledger)
            print(save(next_path(a.out), result) if a.out else json.dumps(result, indent=2))
    except (ValueError, OSError, KeyError, TypeError) as exc:
        cli.error(str(exc))


if __name__ == "__main__":
    main()
