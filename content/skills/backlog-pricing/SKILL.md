---
name: backlog-pricing
description: Use when you price a backlog record (coordinator) - the checks that close or narrow it first, what each priority 1-5 means, tie-breaks, and who may close what.
---

# Backlog pricing

`python <kit>/tools/backlog.py -C <worktree> set <ID> --priority <n> --priority-by <who>` (skill backlog-ops, step 8). Coordinator: prices 1-5 (`--priority-by agent`, or `owner` recording an owner-given price); over an owner price, always with `--priority-by`; clears one with `--priority - --priority-by -` (never `--unset`: both are required fields). Owner-blocked: the owner's.

## A. Before pricing: close or narrow

Check against code, docs; close or narrow when:

- done (`close`, naming what did it) or obsolete (`retire`, citing check);
- duplicate;
- nitpick or overengineering (skill backlog-ops, step 2, "The bar");
- owner-dropped;
- no observed failure, concrete defect, cleanup (file:line) or owner request.

Part fails: narrow, not close.

## B. What each priority means

- p1: critical work (a broken main or CI, live failure, data loss) or what the owner set top priority; nothing else.
- p2: blocks a p1, red gate, live failure in focus area.
- p3: real defect or owner feature blocking nothing.
- p4: cleanup, docs, dead code, tooling comfort.
- p5: nice-to-have; never closed for sitting at p5.

Ties: focus area, then smaller. Never raise for ease.

## C. Who closes what

- Coordinator retires any record failing A not owner-held, `priority_by: owner` included, citing check (`retire <ID> --why "<check>"`; done: `close`, not retire).
- Owner-held failing A: the owner's.
- Speed record closes only with before/after seconds from next daily or full run (local agent timing not enough), every named untaken lever filed as own record.
