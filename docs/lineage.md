# How the workflow evolved

## Retiring drafts

Before the first lock of a stage, move an obsolete draft with `python3 -m gates.harness supersede "$run" --stage 2 --file lineage_v2.json --reason "Missing terms"`. Use the corresponding stage number and bare filename for other drafts. Save the successor first, here `lineage_v3.json`. The command refuses to archive the newest draft while an older one remains, because the older one would come back into force. The command saves the original filename, SHA-256, timestamp and reason in `stage2/history/index.json`. The latest active file wins. Stage 2 also marks the lineage revision and its predecessors retired. Run the same command to move a revision that `lineage --supersede` already marked. Broken drafts lose their structural check but remain subject to leak scans. Archived files follow the scan rules of their active family. An archived PARAM keeps its value only when the brief or a recorded round states it, and never authorizes current text. Never put readings in a reason. For locked artifacts follow the re-entry procedure.

Over roughly 112 days from September through December 2026, the central question changed.
Instead of asking how many reviewers agreed, the analyst asked which records and checks could show that a conclusion was wrong.

## Early September · Blind answers in separate chats

Several AI models answered the same question in separate web chats without seeing one another’s answers.
A human compared the responses and settled disagreements.
The harder problem was a shared mistake that produced no disagreement at all.
The analyst began locking business rules and measurement contracts before any model wrote code or made claims.

## Mid-September through October · Testing the checks

Controlled experiments removed or changed individual workflow controls to see which failures slipped through.
Each trial ended with a decision to **KEEP**, **REVERT** or **HALT**.
The useful question was concrete. Which defect did this check catch, and what happened without it?

## November · Separating judgment from execution

Roles with isolated context replaced manual coordination across web chats.
Humans retained control of the decision, framing and recommendation at Stages 1, 2 and 5.
At Stages 3 and 4, deterministic Python gates checked the design and execution.
SQL and R analysts computed results blind to one another’s work, then compared outputs.
SHA-256 receipts sealed the evidence so later changes could be detected.

## What the head-to-head drafts taught

Two drafts were designed to compare approaches.
The single-chat ChatGPT draft put every role in one conversation, leaving no independent check on the analysis.
The multi-role draft with outside ChatGPT review added a fresh perspective, but a review comment still needed a link to the underlying records.
The durable gains came from locking rules, running repeatable checks and recomputing results independently.

## December · Tracing claims to records

The team tied every claim to records and executable checks, then removed checks that had not earned their place.
Three blind cases tested the method on [NYC building complaints](../case-studies/nyc-dob-complaints/),
[Austin traffic stops](../case-studies/austin-open-policing/) and [LAFD response metrics](../case-studies/lafd-response-metrics/).
Published references stayed closed until each conclusion was locked.

The math checks held. The main remaining difficulty was helping stakeholders decide what action was on the table and what evidence would change it.
Version 2 targets that conversation with a Stage 1 executive advisor.

## What stayed

- Human approval of the decision, question and conclusion.
- Measurement rules fixed before results are visible.
- Blind SQL and R calculations checked against one another.
- Claims tied to records, executable checks and sealed receipts.
