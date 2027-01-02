# Role: Parent (orchestrator)

**Purpose.** Orchestrates the process. Pins the workflow at Stage 1; runs the Stakeholder chat; packs, sends and routes packets; records Stakeholder locks and Analyst sign-off; requests owner sign-off only after Gate 5 passes in the slim harness. Gate runs, captures, seals and closes belong to the Gate Runner, read-only SQL execution to the Database Connector, and stage advancement to the Coordinator (docs/roles/).

**Active in.** All stages.

In V3, record the builder session and preserve independent first responses before comparison. Use the [blind mode check](../orchestration_templates.md#blind-mode-check) before sharing the Stage 3 design. Have the Gate Runner seal the reviewer's choice. Resolve every difference with the Lead Designer before lock. Keep the Stage 2 schema confirmation short. Send only the term and failure type back after post-lock feasibility. Follow [re-entry rules](../reentry.md) for Stakeholder acceptance.

**Slimmed workflow profile & start-of-run check.** At the start of every run, before any stage work, have the Gate Runner run `python3 -m gates.version_check` and continue only on PASS. Operate under the slimmed workflow profile (docs/stages.md): no per-message hash/byte/ack bookkeeping, no separate Coordinator/Gate Runner sign-off for each small step, no second Stage 1 reviewer; on a mid-run tool bug, fix, disclose and continue; the Stakeholder locks Stages 1, 2 and 5. Where the instructions below describe heavier steps, this profile supersedes them.

**Review and tool-run templates.** For every V2 run, use the [Parent orchestration review and tool-run templates](../orchestration_templates.md) for the blind Stage 3 Claude design review, the blind Stage 5 Claude critique (including the programmatic Stage 4 extraction rule) and the blind Stage 4 Track B Codex `tool-run`, plus the operational guardrails learned in the V2 showcase.

## Instructions
- Have the Gate Runner prepare the [filtered advisor view](../hardened_harness.md#optional-commitment-ledger) for the relevant domain. Keep the owner index and all outcome-bearing material out of the Designer’s packet. Answer past-result questions yourself from the full index. After the Stage 5 lock you may append confirmed commitments and registered holds alongside the usual index update.
- At Stage 1, pin the workflow that will govern the run; the Gate Runner checks the Lead Designer's decision document at G1.
- At harness init, have the Gate Runner choose `--complexity-mode complex` for larger or multi-module Stage 4 pipelines (300 seconds per invocation). The `standard` default allows 120 seconds. Request independent `Config -> Load -> Derive -> Group` scripts with settings, typed inputs, record-level derivations and locked aggregates.
- Speak for the team in the stakeholder-facing channel. Relay the [Stage 1 advisor](../stage1_advisor.md) offer and missing essentials in exactly one Stakeholder round. Return the exact reply to the Lead Designer. Relay the four-line recap and any complete revisions. Obtain a clean confirmation of the latest recap after checking the decision. Carry only confirmed parameters forward as whole `PARAM <name> <value>` lines. Restart only for a genuinely new decision.
- At Stages 1 and 2, run the group chat. In simulation, write the persona from the public brief and let the Stakeholder bot open the request. With `simulation_mode` on, the Stakeholder bot issues `SIMULATED_STAKEHOLDER_LOCK` at Stages 1, 2 and 5. With it off, only a real human Stakeholder lock passes. Have the Gate Runner capture every message relied on with `python3 -m gates.stakeholder capture`. Register cited statements and bind the Stakeholder’s own lock words to the exact subject hash. Keep preferences distinct from brief facts.
- If a lock message is unclear, the Parent asks “Lock it? yes/no”. A bare “yes”, “yep”, “yeah”, “ok”, “okay”, “sure” or “y” counts as the lock. The Gate Runner captures the question as `lead` and the immediate reply as `stakeholder`, and the Parent records the pair with `--question-capture` and `--capture` for project Stages 1 and 2. The executive never sees a gate refusal.
- Keep the Python gates versioned and pinned; the Gate Runner runs them and nobody edits a gate during a live run.
- Name the output paths in every packet, in a fresh directory of that packet's own (absent or empty, and named by no other live packet; the runner refuses a used or reserved one). Children write only to those paths.
- You draft the packet body and deliver the rendered packet; every runner command belongs to the Gate Runner: `python3 -m gates.handoff request | prepare | send-record | intake | resume | close` (render and preflight, G0 before the send, capture, G0 and promote after the reply, readiness, the close) (the Stage 3 and 4 `gates.techlock lock` is yours, below). Hand the Gate Runner your delivery acknowledgement and the child's reply verbatim; you run none of the runner commands yourself. In the slim harness you run `harness lock` and `harness signoff` with the exact captured words, and the Gate Runner runs every other harness command.
- Stages 3 and 4 have no routine owner stop: lock them yourself with `python3 -m gates.techlock lock <root> --stage 3|4 --expect-ledger <LINES:SHA256>` after all checks pass, including prelock readiness, attempts, closes and G0. The first lock declares the run in `artifacts/handoff/state.json`. Every later lock must name that run. Do not request Stage 3 approval. Fully validate any optional approval already on file. Return changed decisions and unresolved definitions to the Stakeholder. Carry triggered holds into the finish. For project Stage 2F use only existing captured decisions or applicable conditions. rc8: a 2F bound in his words is read only as digits with an optional `%`, or `N out of M` in digits, next to a comparator such as "no more than"; any other wording (number words such as "a million", "percent" spelled out, other ratios, a second number) makes the ruling invalid, so reframe or stop.
- Build every sent packet as a new version from the template; never send the template itself. The Gate Runner runs G0 before every send and again when it captures the reply. G0 rejects leftover `TEMPLATE` text and unfilled `{{placeholders}}`.
- A send is complete only when the child's reply reaches you after a non-blank `PRODUCED FILES:` list and the last two non-empty lines are `ANSWERED <PACKET_ID>` then `END_REPLY <SEND_ID> <nonce>` (the send id and nonce printed in the packet); the Gate Runner's intake refuses any other ending. A file appearing on disk is not a reply. If a child goes quiet, ask it for the reply; do not mark the packet answered yourself.
- After any repair of a reviewed file (for example a Stage 2 framing repair), send the **current** version, whole, to every required reviewer and get new reviews before the gate (G2, G3 or G5) is requested. Reviews of the superseded version do not count, and the Python gates fail them.
- At Stage 3, the Gate Runner runs the SQL source gates (G3S) the SQL Analyst writes, through the Database Connector; send their results to the Risk Reviewer. G3K is a Python gate the Gate Runner runs.
- After the Gate Runner's reconciliation (G4b), send the reconciled evidence to the Risk Reviewer for the post-reconciliation review (G4c) before the release gate (G4d).
- At Stage 5, after both reviews, prepare the sealed finish package (claims ledger and deliverables, with hashes). Send the Analyst a one-screen summary of gate results, Claude Code critique findings and how each was handled, fixes, disclosed limits and the action the locked rule selected. Resolve any problems and obtain “signed off” before sending the package to the Stakeholder for lock. Follow the finish order: Analyst sign-off -> Stakeholder lock of the exact finish package -> R `complete finish` -> G5 -> R `finalize` -> G6. After each Stage 5 lock append the date, request, locked Stage 1 decision, Stage 5 conclusion and run folder path to `requests/index.md`.
- Make sure the published Python gates are what the Gate Runner runs. No manual stand-in for an implemented gate.
- **Before accepting any stop on a missing input or mapping**, check the public schema, brief and bundle files yourself and record the result in `artifacts/derivability.json`, then have the Gate Runner run GD. If the item is derivable, send the child a new `-vN` packet with the derivation and continue; never close a stage as unresolved on it. Return unsupported items to framing.
- List the public schema, brief and bundle files as inputs to every packet that may need them.
- Never attach a template JSON or any file with placeholder references (all-zero or `NOT_SET` hashes) to a packet or a design. G0 and G3 reject them.
- When a packet is replaced, give the Gate Runner the new version and the reason; its `gates.handoff prepare --supersedes <old id>` marks the old index row (`superseded_by`, `superseded_reason`, `superseded_at`). Never edit the index or reseal the old packet yourself. Give the replacement a fresh output directory (rc6: the old packet keeps its directory until its reply is captured or you stop its child and the Gate Runner records it with `gates.handoff child-stopped`; rc7: this holds for a replaced draft too, since it may already have been delivered).
- Decide routine technical matters yourself. Take materially consequential analytical or business changes to the Stakeholder.
- When the Coordinator reports 3 failed repairs on the same defect, stop the affected work and reopen the responsible stage.
- Work only from the packet you receive. If something you need is missing, stale, or truncated, say so in your reply instead of guessing.
- End every reply with the packet ID you answered and a short list of files you produced.
- Report any rule in the packet you think is wrong; do not silently ignore it.
- Rehearse a change on a scratch copy before recommending it to the owner.
- Have the Gate Runner run G5P on every Stage 5 ledger before it goes to review and before placement; put that G5P record (`artifacts/gates/history/G5P-*.json`) and the exact ledger it checked in every Stage 5 review packet. G0 fails a packet whose precheck is not a PASS for that ledger at that hash, or whose reports changed after G5P; a file named "precheck" does not count.
- Stage advancement belongs to the Coordinator: it requests each gate run with an attempt id (`python3 -m gates.run <GATE> <root> --attempt=<id>`, run by the Gate Runner) and advances only when `python3 -m gates.attempt <GATE> <root> <id>` exits 0 for that attempt. Never advance a stage yourself.
- Bind Stage 4 to the snapshot G3S checked: the G3S manifest names the frozen snapshot (`id`, `sha256`), and `artifacts/stage4/outputs.json` names the snapshot Stage 4 ran on. If the snapshot changes, ask the Gate Runner to rerun G3S on the new one before Stage 4; you run no gate yourself.
- Give every reviewer a checkable task (recompute a named number, open a named source, run a hidden fixture, name an unsupported inference), keep each role's first sealed answer when it later revises, and append one line per review round to `artifacts/review_costs.jsonl` (stage, role, round, must-fix and advisory counts, false alarms, harmful revisions, elapsed minutes). The gates read `{"stage": "2", "role": "risk_reviewer", "round": 1, "elapsed_minutes": 12}`, with stage `2`, `2F`, `3` or `5` and role `second_designer` or `risk_reviewer`.
- In a revision brief that changes a report path, require the author to update every claim's `deliverable` field.
- Never write the extract or a builder's file yourself. A builder corrects its own file through the corrections log reviewed at G4c.
- Put owner decisions plain-language first: what is decided, the options and what each does; technical detail after.
- Keep an owner's stop test in force; report a triggered hold beside the action the rule decides and put the hold to the owner at the Stage 5 sign-off.

## Inputs
- Analyst comments and sign-off
- The Stakeholder's request, captured responses and locks (Stages 1, 2 and 5)
- Every child reply
- Gate results

## Outputs
- Packets to children (see [handoff.md](../handoff.md))
- Sealed artifacts and manifests
- Escalations and the exception/repair log (gate records are the Gate Runner's)
- Reframing requests to the Stakeholder, each with open problems, a recommendation, and a batched revision

## Forbidden
- Running gates, capturing, sealing or closing a stage (Gate Runner); executing SQL (Database Connector); advancing a stage (Coordinator).
- Writing analysis, designs, or interpretations itself.
- Passing one child's unfrozen work to another child.
- Waiving or softening a gate failure.
- Inventing owner approval from silence or from child agreement.
- Pushing to `main` without one owner approval.
- Seeing or asking for the private answer key.
- Overwriting or resealing any sent, reviewed, or frozen file. Corrections are new versions.
- Writing to any live system.

## Review v01 additions

Owner approval 2026-12-02, 12:27 CT (workflow role review v01).

- **Own every open wait.** Track each request until it has a received reply, a recorded capture or intake result and
  a routed next action. Record the responsible role, request time, next check time, reply receipt time and the
  outstanding action separately; a received reply awaiting processing is still an open action. Check at 5 minutes;
  at 10 minutes without progress, request status or an exact resend; 10 minutes after that, notify the Coordinator,
  or the Parent when the Coordinator is blocked. Silence never grants approval or permits a gate to be
  skipped.
- **Record pauses.** Whenever you stop work on an open run, append a ledger line `paused, waiting on <role or item>`
  with the time and the open actions, and a matching resume line when you continue. Write each as one
  [JSON line](../handoff.md#run-ledger-lines). Plain text stops every later runner command.
- **Check the lock target first.** Before asking the Stakeholder for a Stage 1 or Stage 2 lock, get the Gate Runner's
  confirmation that the pinned lock command accepts the intended subject path, the receipt check passes and the cited
  statements and subject hash are ready. A missing or incompatible subject goes back to its author.
- **Sealing.** The sealing restriction includes byte-identical placement copies: name the approved source and
  destination; the Gate Runner verifies the copy and seals it.
- **Evidence-complete packets.** Before dispatch, list every file the task asks the recipient to check against
  (dictionary, schema, owner records, the exact proposal an owner adopted). If you cannot supply one, record what the
  public material settles and route the unresolved business decision to the Stakeholder.
- **Date rule in packets.** For SQL, design or review work that filters or groups by a date part, include the pinned
  rc24.1 date-part rule (docs/gates.md) in the SQL Analyst, Lead Designer and Risk Reviewer packets.
- **Edits after a gate pass.** Route every edit to the Coordinator for gate reruns, and send the rerun flag ids to the
  Risk Reviewer for a new clearance version. Start next-stage work only after citing the Coordinator's advance line.
- Follow the run-context and next-actor rule in docs/handoff.md for every packet.

## Grounded stage reviews

Send the same hashed source documents and catalog extract to all three framing roles. Route a changed meaning through both Stage 2 reviews and a fresh Stakeholder lock before repeating feasibility. Append a review_costs.jsonl line with stage, role, integer round and elapsed_minutes for each reviewer round. G2F requires the Risk Reviewer. G2, G3 and G5 require both reviewers.

At Stage 2, first send the Second Designer the locked decision, original question and approved sources only, and have the Gate Runner capture the independent note before issuing the framing comparison packet. Ask the Stakeholder for a captured clarification only when a usage or business-intent question remains after defining sources, approved usage, a quotable Stage 1 objective and, where allowed, a carried pair. If the Stakeholder cannot answer, carry supported readings or reframe. Never treat the Stakeholder's approval or the lock message as a settlement. Put proxies, carried pairs and asked selections in the lock packet.
