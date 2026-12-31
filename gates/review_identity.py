"""Bind local, self-reported identities to immutable review captures."""
import time

from gates.harness.files import (base, capture_evidence, capture_files, files, has_effort, next_path,
                                 numbered, read, ref, require, save, versions)


def valid_label(value):
    return (isinstance(value, str) and value.strip().casefold() not in
            {"", "unknown", "none", "n/a", "tbd", "default", "auto"})


def label(value):
    require(valid_label(value), "invalid identity label")
    return value.strip()


def captured(path, tool, *, historical=False, builder_model=None):
    check = capture_evidence if historical else capture_files
    data, output = check(path, (tool,))
    raw_model = data.get("model")
    model = raw_model.strip() if isinstance(raw_model, str) else None
    valid_model = valid_label(model)
    if not historical:
        require(valid_model, "invalid identity label")
    if builder_model and model:
        require(model.casefold() != builder_model.casefold(), "same builder and reviewer model")
    cmd = data["cmd"]
    for i, arg in enumerate(cmd):
        if arg in ("-m", "--model"):
            named = cmd[i+1] if i+1 < len(cmd) else ""
        elif arg.startswith(("-m=", "--model=")):
            named = arg.split("=", 1)[1]
        else:
            continue
        if builder_model:
            require(named.strip().casefold() != builder_model.casefold(), "same builder and reviewer model")
        if named != model:
            require(historical, "capture model mismatch")
            valid_model = False
    return data, output, valid_model


def subjects(root, stage):
    directory = root / f"stage{stage}"
    excluded = {"lock.json"}
    if stage == 3:
        excluded.update(("stage3_claude_review.md", "stage3_codex_review.md"))
    if stage == 5:
        from gates.harness.checks import latest_submission
        from gates.harness.files import latest
        names = ["fragility.json", "holds.json"]
        from gates.harness.files import v31
        if v31(root):
            names.extend(["fragility_track_a.json", "fragility_track_b.json", "fragility_track_a.sql",
                          "fragility_track_b.R"])
            if versions(directory / "holds_declaration.json"):
                names.append("holds_declaration.json")
        if versions(directory / "post_hoc_ranges.json"):
            names.append("post_hoc_ranges.json")
        return [latest(directory, "stage5_conclusion.md"), latest_submission(directory),
                *(latest(directory, name) for name in names)]
    return [p for p in files(directory) if base(p).name not in excluded
            and p == versions(base(p))[-1]]


def build(root, stage, tool, model, session, reviewed_at, builder_capture=None):
    tool, model, session = map(label, (tool, model, session))
    paths = subjects(root, stage)
    refs = [ref(root, p) for p in paths]
    builder_ref = None
    if builder_capture:
        path = root / builder_capture
        require(path.parent == root / "logs" and path.suffix == ".json", "invalid builder capture")
        data, _, _ = captured(path, tool)
        require(data["model"] == model, "builder model mismatch")
        builder_ref = ref(root, path)
        paths.extend(path.with_suffix(s) for s in (".json", ".stdout", ".stderr", ".prompt"))
    record = dict(schema_version=1, case_id=read(root / "run_start.json")["case_id"], stage=stage,
                  subject_refs=refs,
                  builder_tool=tool, builder_model=model, builder_session=session,
                  builder_capture_ref=builder_ref, reviewer_tool="none", reviewer_model="none",
                  reviewer_session="none", review_capture_ref=None, blind_packet_sha256=None,
                  first_response_sha256=None, verdict="none", findings=[], resolved_findings=[],
                  reviewed_at=reviewed_at)
    if stage >= 3:
        logs = root / "logs"
        families = ([logs / "track_b_codex.json"] if stage == 4 else
                    sorted({base(p) for p in (logs / "reviews").glob(f"stage{stage}_*.json")}))
        require(families, "missing independent review")
        verdicts = []
        for family in families:
            captures = versions(family)
            require(captures and captures[0] == family, "missing first response")
            reviewer = family.stem.split("_")[-1]
            for i, meta in enumerate(captures, 1):
                require(meta == numbered(family, i), "missing review version")
                historical = i < len(captures)
                data, output, valid_model = captured(meta, reviewer, historical=historical,
                                                     builder_model=model)
                paths.extend((meta, output, meta.with_suffix(".stderr")))
                if data["prompt_sha256"] is not None:
                    paths.append(meta.with_suffix(".prompt"))
                if i == 1:
                    first = data["stdout_sha256"]
                line = output.read_text(errors="replace" if historical else "strict").strip().splitlines()[0:1]
                if not historical:
                    require(line in (["VERDICT: PASS"], ["VERDICT: FAIL"]), "missing captured verdict")
                if (data["exit_code"] != 0 or not valid_model or not has_effort(data)
                        or data["prompt_sha256"] is None or line != ["VERDICT: PASS"]):
                    record["findings"].append(ref(root, output))
            verdicts.append(line == ["VERDICT: PASS"])
            sid = str(meta.relative_to(root))
            require(session != sid and builder_ref != ref(root, meta), "same implementation session")
            # The primary review is the first tool family. All supplemental
            # reviews also undergo the harness transcript and verdict checks.
            if family == families[0]:
                record.update(reviewer_tool=reviewer, reviewer_model=data["model"], reviewer_session=sid,
                              review_capture_ref=ref(root, meta), blind_packet_sha256=data["prompt_sha256"],
                              first_response_sha256=first)
        record["verdict"] = "PASS" if all(verdicts) else "FAIL"
        if record["verdict"] == "PASS":
            record["resolved_findings"] = record["findings"].copy()
    require(type(reviewed_at) is int and all(p.stat().st_mtime_ns <= reviewed_at for p in paths),
            "identity predates subject or capture")
    return record


def emit(root, args):
    item = build(root, args.stage, args.builder_tool, args.builder_model,
                 args.builder_session or f"stage{args.stage}-{args.builder_tool}", time.time_ns(),
                 args.builder_capture)
    family = root / f"gates/reviews/stage{args.stage}.json"
    if args.stage == 4 and versions(family):
        check_rebuild(read(versions(family)[-1]), item)
    return save(next_path(family), item)


def check_rebuild(previous, item):
    require(previous["subject_refs"] == item["subject_refs"]
            or previous["review_capture_ref"] != item["review_capture_ref"],
            "changed implementation needs a new Track B capture")


def validate(root, stage, started):
    family = root / f"gates/reviews/stage{stage}.json"
    records = versions(family)
    require(records, "missing review identity")
    path = records[-1]
    require(not path.is_symlink() and path.stat().st_mode & 0o7777 == 0o444, "identity must be frozen")
    item = read(path)
    if stage == 4 and len(records) > 1:
        check_rebuild(read(records[-2]), item)
    ns = item["reviewed_at"]
    require(type(ns) is int and ns < started and path.stat().st_mtime_ns <= started,
            "identity must precede gate")
    expected = build(root, stage, item["builder_tool"], item["builder_model"], item["builder_session"],
                     ns, (item["builder_capture_ref"] or {}).get("path"))
    require(type(item["schema_version"]) is int and type(item["stage"]) is int and item == expected
            and (stage < 3 or item["verdict"] == "PASS"), "invalid or stale review identity")
