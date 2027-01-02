# Parent orchestration: review and tool-run templates

See the [slim harness mode contract](harness_modes.md) for mode records, independent builds, outcome intake and worked examples.

For runs with lineage, follow the [multi-source lineage role duties](multi_source_lineage.md#role-duties) when preparing the Stage 2 round and independent builds.

For V3, complete the [identity command](hardened_harness.md#independent-review-and-tool-capture) after the full review or Track B capture and before the gate. Keep the first response blind. After the Stage 2 lock, run `harness feasibility "$run"` and route only term and failure type to a [new round](reentry.md).

Use these templates on every V3 run for the blind Stage 3 design review, the blind Stage 5 critique and the blind Stage 4 Track B Codex run. They encode the mechanical contract the harness enforces and the operational fixes learned on the BTS airline V2 showcase. The Gate Runner runs every harness command except `lock` and `signoff`, which the Parent runs. The Parent also drafts the prompt files and checks the captured output. The evidence rules in [hardened_harness.md](hardened_harness.md#independent-review-and-tool-capture) still govern.

Set up once per shell, from the workflow checkout:

```sh
# Ensure Rscript (with tidyverse, DBI, RSQLite) is on PATH
# These locale settings match the Stage 4 sandbox, so accented text and sorting behave alike in both.
unset LC_ALL
export LANG=C LC_CTYPE=C.UTF-8
harness() { PYTHONDONTWRITEBYTECODE=1 python3 -B -m gates.harness "$@"; }
run="/path/to/run"          # the run root
prep="/path/to/prep"        # prompt files live OUTSIDE the run root
```

Keep prompt drafts, extracts and scratch files outside the run root. Anything written under `run/logs/` is evidence or is scanned as prose.

## Stage 1 packet

Give the Designer the current request, dictionary names and meanings, and the relevant filtered advisor view. Exclude the full index, README, case studies, prior run folders and any answer about a past result. Share only commitments and active hold scope and status. Keep past conclusions, effect sizes, observed metrics and trip proximity out. Use at most three sourced and dated conflicts in the one existing round.

Include this template in the packet for a root-cause decision:

```
Chance test: interval excludes zero
Minimum meaningful change: contribution threshold
Root cause mobile: repair
Root cause unexplained: keep current policy and watch
SIDE_METRIC none
```

Replace the mobile example with one line per agreed explanation and list material side metrics in place of `SIDE_METRIC none`. Keep the other three lines exactly as written. Record the agreed numeric minimum separately in the brief or on a confirmed `PARAM` line.

## Confirmations in the approval channel

These prompts apply only to the harness. In the project layout, use the existing recap confirmation. In the Stakeholder round, send the summary, explanations and alternatives in earlier messages. Replace the ellipsis with the agreed wording. Send only the applicable final prompt.

- Stage 1 — "Here's the decision: ... Do you confirm it?"
- Stage 2 — "Here's the question: ... Do you confirm it?"

Capture the prompt and immediate reply together as described in the [harness instructions](hardened_harness.md). If the Stakeholder changes anything, update the record and ask again.

After Stage 5 passes, post the Analyst sign-off request in the owner's approval channel. Accept the owner's exact reply `signed off` there and record it against that PASS before requesting the separate Stakeholder lock.

For the three full reviews follow the [review failure and completion rules](hardened_harness.md#review-failures). The final two lines supplied by the harness take precedence over template ending instructions. They are for a PASS only. A reviewer stopped by a tool or permission problem leaves out the VERDICT line and says what was blocked, because `VERDICT: FAIL` means that it found a defect.

## Template 1: Stage 3 blind Claude design review

Harness command: `gates.harness review --stage 3`.

### Blind mode check

In V3, start this review with two separate packets, even for a normal run. The Lead Designer chooses the mode and includes the [answer block](mode_selection.md#answer-format) in the design. Keep the two choices separate until both are recorded.

For the first packet, fill `$prep/mode_check_prompt.txt` with the following prompt. Include both locked documents with any Stakeholder records. Withhold the lead's design, reasoning, results and prior answers.

```text
You are the independent Stage 3 reviewer. Use the guide to choose the mode
from the locked decision and question. Return only the guide's answer block.
Explain the closest alternative and flag missing or unseen records.

===== GUIDE =====
<contents of docs/mode_selection.md>
===== LOCKED DECISION =====
<locked Stage 1 decision>
===== LOCKED QUESTION =====
<locked Stage 2 question>
```

Have the Gate Runner capture and seal the answer before releasing the design. Use a separate tool capture so the answer block stays distinct from the verdict.

```sh
harness tool-run "$run" --name mode_check --tool claude --prompt "$prep/mode_check_prompt.txt" \
  --model claude-opus-5-6 --effort xhigh \
  -- claude -p --model claude-opus-5-6 --effort xhigh --tools "" --restricted --strict-mcp-config --output-format text
```

Check for a successful capture and a complete block in `logs/mode_check.stdout`. Preserve the original. If either lock changes, repeat with a fresh blind reviewer and use the new version, such as `logs/mode_check_v2.stdout`. For the second packet, include the sealed response verbatim with the subjects below. Add this instruction to the design review prompt.

```text
Compare your sealed choice below with the lead's block against both locks.
Check the mode, model role, timing, records, status and reasons. Report each
difference as a finding. Fail for unresolved differences or unconfirmed
requirements. Use words without numbers for finding labels.
===== SEALED MODE CHOICE =====
<captured answer block>
```

The Parent numbers findings outside the scanned review, confirms unseen records and returns missing requirements or incompatible modes to framing. Resolve differences and repeat review of repairs before lock. Keep the same blind answer for unchanged locks. This is a reviewer check. The harness checks the full design verdict separately.

### Command

```sh
harness review "$run" --stage 3 --tool claude --prompt "$prep/stage3_review_prompt.txt" \
  --model claude-opus-5-6 --effort xhigh \
  -- claude -p --model claude-opus-5-6 --effort xhigh --tools "" --restricted --strict-mcp-config --output-format text

# Copy the captured stdout to the review document with plain cp (never cp -p):
cp "$run/logs/reviews/stage3_claude.stdout" "$run/stage3/stage3_claude_review.md"
# A later capture is auto-versioned; copy the matching pair, for example:
# cp "$run/logs/reviews/stage3_claude_v2.stdout" "$run/stage3/stage3_claude_review_v2.md"
```

`--tools ""`, `--restricted` and `--strict-mcp-config` keep the reviewer blind: it has no filesystem or MCP tools and sees only the embedded packet. `--output-format text` makes stdout the plain review text that the gate compares byte for byte with the copied document.

### Subjects

Stage 3 covers the latest version of every file under `stage3/` except reviews and locks. List each one with its current SHA-256 (`sha256sum "$run"/stage3/*`). The usual subjects are `stage3_design.md`, `stage3_fixtures.py`, `fixtures.json`, `plausible_ranges.json`, `adversarial.json` and `sensitivity.json` for declared ranges. Add any other current Stage 3 subjects, including SQL. Embed the locked Stage 1 decision, the locked Stage 2 question, the Stage 2 catalog and every subject in the prompt, because the reviewer cannot open files. Include the rc24.1 date rule (`CAST(strftime(...) AS INTEGER)`) in the review checklist.

### Prompt contract

```text
You are the blind independent Stage 3 Design Reviewer. All artifacts are embedded below; you have no filesystem tools. Do not emit tool calls.

EXACT OUTPUT FORMAT REQUIRED BY THE MECHANICAL GATE:
- Line 1 MUST be literally VERDICT: PASS or VERDICT: FAIL, with no leading blank line, no markdown bolding, no heading and no preamble.
- The next lines MUST echo each reviewed subject as "<filename>: <sha256>", one per line:
  stage3_design.md: <sha256 of stage3_design.md>
  stage3_fixtures.py: <sha256 of stage3_fixtures.py>
  fixtures.json: <sha256 of fixtures.json>
  plausible_ranges.json: <sha256 of plausible_ranges.json>
  adversarial.json: <sha256 of adversarial.json>
  sensitivity.json: <sha256 of sensitivity.json when present, omit this line otherwise>
- Then write a short prose summary. SCANNER-SAFE WORDING: outside the hashes above, use no digits, no decimals, no defect codes that contain digits, and no spelled-out number words (for example the words for three or five, ordinals, half or dozen). Do not write waiver or parent ruling.

Challenge each adversarial fixture or exclusion, unexpected transitions, priority conditions and competing interpretations. Challenge the source and coverage of each range, measurement steps, feasible combinations, assumptions and hold priority. Check the executable rule against the locked decision and the worked examples. Challenge an unassessable declaration or unexercised rule.
Check: <design checks for this case, written without digits>
```

Why: the gate requires the first nonblank line of the latest review to be exactly `VERDICT: PASS`, and requires the full SHA-256 of every current subject somewhere in the review. Gate 3 scans Stage 3 prose, including the copied review, for live statistics, so stray digits or number words in the reviewer's prose can fail the blind scan. The sixty-four-character hex hashes are exempt from that scan.

## Template 2: Stage 5 blind Claude critique

Harness command: `gates.harness review --stage 5`.

### Command

```sh
harness review "$run" --stage 5 --tool claude --prompt "$prep/stage5_critique_prompt.txt" \
  --model claude-opus-5-6 --effort xhigh \
  -- claude -p --model claude-opus-5-6 --effort xhigh --tools "" --restricted --strict-mcp-config --output-format text

cp "$run/logs/reviews/stage5_claude.stdout" "$run/stage5/stage5_claude_critique.md"
# Later captures: cp "$run/logs/reviews/stage5_claude_v2.stdout" "$run/stage5/stage5_claude_critique_v2.md"
```

### Programmatic Stage 4 extraction rule

Build the Stage 4 evidence block from the actual file. Never guess key names and never hand-write a summary shape. On the showcase run the first critique packet summarized `carrier_origin_summary` under an invented `carve_out_rows` key that came out empty, so the reviewer could not check the pair-level figures.

1. Inspect the real top-level keys and types:

```sh
python3 -B -c 'import json,sys; d=json.load(open(sys.argv[1])); print(type(d).__name__); [print(k, type(v).__name__, len(v) if isinstance(v,(list,dict)) else v) for k,v in (d.items() if isinstance(d,dict) else []) if k != "model_evidence"]' "$run/stage4/track_a_result.json"
```

2. Serialize the evidence with the keys exactly as they are. For mode runs omit raw model CSV strings and attach the verified mode result from the latest passing Stage 4 gate. Keep every other top-level value that is not a long row list in full. For each long list of row objects, keep the row count and every flagged row, where a flagged row is any row with at least one boolean field set to true (for example a qualification flag), detected from the data rather than assumed by name:

```sh
python3 -B - "$run" > "$prep/stage5_stage4_extract.json" <<'EOF'
import hashlib, json, sys
from collections import Counter
from pathlib import Path
from gates.harness.files import latest, read
from gates.harness import modes, tracks
from gates.harness.checks import latest_submission
root = Path(sys.argv[1])
data = tracks.live(root / "stage4", "track_a")
receipt = read(latest(root / "gates", "stage4_gate.json"))
assert receipt["verdict"] == "PASS"
verified = receipt["stage4"].get("modes")
LONG = 50

def flagged(rows):
    return [r for r in rows if isinstance(r, dict) and any(v is True for v in r.values())]

out = {"top_level_keys": list(data) if isinstance(data, dict) else None}
if isinstance(data, dict):
    if verified:
        out["verified_modes"] = verified
        model = verified.get("model", {})
        if "unit_actions" in model:
            # Modify in-memory copies only. Keep the full subject hash in the prompt.
            submission = read(latest_submission(root / "stage5"))
            units = model.pop("unit_actions")
            if submission.pop("unit_actions") != units:
                raise ValueError("Repair the submitted actions before critique")
            spec, = [s for s in modes.declaration(root)["reconciliation"]["outputs"] if s["name"] == "scores"]
            key, = spec["keys"]
            cutoff = modes.governing(root, modes.declaration(root))["model_decision"]["value"]
            scores = [{str(r[key]): r[".pred"] for r in result["mode_outputs"]["scores"]}
                      for result in (data, tracks.live(root / "stage4", "track_b"))]
            ordered = sorted(units, key=lambda r: min(abs(t[r["unit"]] - cutoff) for t in scores))
            digest = hashlib.sha256(json.dumps(units, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
            model["unit_summary"] = {
                "total_rows": len(units), "by_action": Counter(r["action"] for r in units),
                "sha256": digest, "cutoff": cutoff,
                "nearest": [dict(r, track_a=scores[0][r["unit"]], track_b=scores[1][r["unit"]])
                            for r in ordered[:10]]}
            submission["unit_actions"] = {"matches_verified_sha256": digest}
            out["submission_for_critique"] = submission
    for key, value in data.items():
        if verified and key == "model_evidence":
            out[key] = "See verified_modes for checked model results"
        elif verified and key == "mode_outputs":
            out[key] = {k: v if len(v) <= LONG else {"total_rows": len(v), "flagged_rows": flagged(v)}
                        for k, v in value.items()}
        elif isinstance(value, list) and len(value) > LONG:
            out[key] = {"total_rows": len(value), "flagged_rows": flagged(value),
                        "note": "long list: row count plus every row with a true boolean field"}
        else:
            out[key] = value
else:
    out["result"] = data
json.dump(out, sys.stdout, indent=2)
EOF
```

3. Before sending, confirm the extract is faithful: every top-level key of `track_a_result.json` appears in the extract, each long list reports its true row count, and its `flagged_rows` is not empty when the conclusion names flagged rows. If the design flags rows without boolean fields, include those rows by the field the reviewed design names, and say which field was used. Embed the extract, locked decision, rule, ranges and current Stage 5 subjects in the prompt. For v3.1 the subjects include both sensitivity sweeps with their scripts and any holds declaration. Gate 5 fails when the critique omits the hash of any of them. Include the exact values for both tracks at the decisive boundary. For A, use only the extract's `submission_for_critique` for the submission body. Keep the SHA-256 of the complete original submission as the subject hash. The unit digest covers the ordered list in compact sorted-key JSON with ASCII escaping. The packet includes counts by action and the ten closest units across both tracks. Add any other units named in the conclusion. Never paste the full operating list or raw model evidence. The gate checks every submitted action.

### Prompt contract

```text
You are the independent Stage 5 critique reviewer. Critically review stage5_conclusion.md and stage5_submission.json against the locked Stage 1 Decision and the exact Stage 4 verified live results below (Track A SQL equals Track B tidyverse R). Check numeric grounding (including pair-level or row-level figures), preservation of every locked Stage 1 hold, disclosure of limits, and alignment with the locked decision rule.

STRICT OUTPUT FORMAT REQUIREMENT:
- Line 1 MUST be literally VERDICT: PASS (no blocking defects) or VERDICT: FAIL (any blocking defect). No markdown bolding, no preamble, no heading before Line 1.
- Echo the exact subject hashes below. Name the latest version of each file. Include holds_declaration.json and post_hoc_ranges.json when present.
stage5_conclusion.md: <sha256 of stage5_conclusion.md>
stage5_submission.json: <sha256 of stage5_submission.json>
fragility.json: <sha256 of fragility.json>
holds.json: <sha256 of holds.json>
fragility_track_a.json: <sha256 of fragility_track_a.json>
fragility_track_a.sql: <sha256 of fragility_track_a.sql>
fragility_track_b.json: <sha256 of fragility_track_b.json>
fragility_track_b.R: <sha256 of fragility_track_b.R>
holds_declaration.json: <sha256 if present, otherwise omit this line>
post_hoc_ranges.json: <sha256 if present, otherwise omit this line>
- Then give blocking defects, non-blocking observations and a scope note. If any required evidence is missing from this packet, say so and do not treat the unverified claim as checked.

Independently recompute the decisive boundary or check the tested range. For each reported pair, check both moves together, including dependent ratios and priority holds. For a flip, recompute both `each_alone` actions and check any infeasible move. Check directional range shares, grid resolution, ties and whether the wording limits the finding to tested points. Check denominator consistency, withdrawn ranges, post hoc disclosure, certainty claims and each hold against its source. Check that both sweeps compute their answers and agree. They may differ only when fragility.json has track_disagreement, and the conclusion must then state tracks_disagree and what each track found. When fragility.json has mode_fallback, the verified mode set the action and the ranges describe the measured rule only. Keep the locked action unchanged.

=== LOCKED STAGE 3 RULE AND RANGES ===
<design and plausible_ranges.json, including any original pre-execution declaration>

=== SUBJECTS FOR LIMITS AND RESTRICTIONS ===
<fragility.json, holds.json and any holds_declaration.json or post_hoc_ranges.json>

=== SUBJECTS: INDEPENDENT SENSITIVITY SWEEPS ===
<fragility_track_a.json, fragility_track_a.sql, fragility_track_b.json and fragility_track_b.R>

=== LOCKED STAGE 1 DECISION ===
<locked Stage 1 decision>

=== STAGE 4 VERIFIED LIVE RESULTS (EXACT FROM track_a_result.json) ===
<extract produced by the rule above>

=== SUBJECT: stage5_conclusion.md ===
<conclusion>

=== SUBJECT: stage5_submission.json ===
<submission, or refer to submission_for_critique above for A>
```

A `VERDICT: FAIL` stays on disk as history. Repair by adding a new conclusion or submission version, rebuild the prompt, rerun the review (the harness writes the next `_vN` capture) and copy that capture's stdout to the matching critique version.

## Template 3: Stage 4 blind Track B Codex execution

For V3, have the independent implementer begin the final response with `VERDICT: PASS` for a completed rebuild or `VERDICT: FAIL` for a blocking finding. Preserve the first capture before comparing outputs.

Always launch Codex through `gates.harness tool-run` from the very first attempt. Never run Codex directly and redirect it into ad-hoc `.stdout` or `.stderr` files inside `run/logs/`: capture files are write-once, a stray sibling makes the harness refuse the capture name ("incomplete transcript already exists"), and a capture missing its prompt, model or effort fails the Track B provenance check at gate 4.

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -B -m gates.harness tool-run \
  --name track_b_codex --tool codex --model <model> --effort <effort> --strace \
  --prompt <prompt_file> <run_root> \
  -- codex exec -s workspace-write --skip-git-repo-check -C <run_root>/stage4 -
```

Why every flag matters:

- `--name track_b_codex`: gate 4 looks for the latest `logs/track_b_codex*.json`. The harness auto-versions reruns to `track_b_codex_v2`, `track_b_codex_v3` and so on. Never pass `_v2` yourself; a name ending in `_vN` is refused as invalid.
- `--tool codex`: Track B requires Codex, and the first command token's basename must be `codex`.
- `--prompt <prompt_file>`: the harness saves the prompt as a read-only (`0444`) `.prompt` sibling and pipes it to the command's stdin. The gate checks the prompt digest recorded in the metadata.
- `--model <model>` and `--effort <effort>`: both must be non-empty strings in the capture metadata or `capture_files()` rejects the capture. Omitting them records null and fails gate 4.
- `--strace`: records the file, process and network trace as a non-empty read-only (`0444`) `.strace` sibling, the blindness proof that Track B did not read Track A files or the snapshot outside its contract. Gate 4 requires it. Inspect the trace after the run.
- `-s workspace-write`: lets Codex write its Track B outputs in its workspace. `--skip-git-repo-check` allows the run folder, which is not a git repository. `-C <run_root>/stage4` sets the Codex working directory. The final `-` tells `codex exec` to read the prompt from stdin.
- Bare `codex` as the first command token: never wrap it in `bash -c`, because the basename check expects `codex`.

The Track B prompt tells Codex to read only the reviewed Stage 3 design and its own Track B script, never to read, list or reference any `track_a*` file, to run the Track B script for fixtures and live output as the design declares, and to finish with a one-line summary.

## Operational guardrails learned in the V2 showcase

- **Stakeholder logs.** Keep `run/logs/stakeholder/` strictly for Stages 1 and 2: `stage1.md` and `stage2.md` (and their versions) only. The blind scan reads every file under `logs/`, so a Stage 5 Stakeholder dialogue saved there is scanned for live statistics at gate 5. Save the Stage 5 Stakeholder dialogue outside `run/`, beside the run folder.
- **Executive lock messages.** Send a two- to three-sentence plain-English summary of the Stage 1 decision or a short summary of the Stage 2 question in an earlier message. The final harness prompt contains only the agreed decision or question and the confirmation ask. Keep the full audit specs on disk.
- **Modification times.** Copy staged artifacts into the run with plain `cp`, not `cp -p`, after `init` or the prior stage lock, so modification times stay strictly sequential. `cp -p` preserves the older source time and can put a file before the evidence it must follow.
