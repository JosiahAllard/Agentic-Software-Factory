---
name: topic-session
description: Use as a coordinator when the owner wants to drive one topic's work directly in a plain session - a batch of records built on one branch, the owner deciding as it goes. Covers the worktree, your batch hold, the brief, `launch.py topic`, and how the work comes back for review and landing.
---

# A topic session

Plain owner-driven session (no agent), mark `topic`, named `topic-<slug>`: one record batch, one branch, own linked worktree. Builder's backlog rights: read, pull, edit text (scope too), release/block own pulls; never add, price, close, land, merge. Record writes refused unless `batch:` is its branch (`<kit>/docs/backlog.md` "Roles"). Files no records (owner, coordinator do).

## Starting one (the coordinator)

1. `python <kit>/tools/new_worktree.py -C <repo> <area>/<slug>` (prints path, branch). Never main checkout.
2. Release your held pulls of those records (skill backlog-ops), then hold each for the batch: `python <kit>/tools/backlog.py -C <your worktree> set <ID> --batch <branch>`.
3. Brief in scratch from `brief-template.md` beside this file, every placeholder filled: records, worktree, scope, off limits, session key if `session:`, your session name. Split or new class: never small, never set by docs; design (parts, one job each, dependency direction, net size) reviewed before build. Adds checks; never restates, cuts a skill's.
4. `python <kit>/tools/launch.py topic --worktree <worktree> --brief <brief file> --slug <slug> [--account <n>|auto] --plan` shows window; without `--plan` starts (`<kit>/docs/launcher.md` "Topic"). Refuses non-linked worktree, missing brief, live same name.
5. Name to owner. Stop by name when owner done: `python <kit>/tools/launch.py stop --name topic-<slug>`.

## What the hold does

- Held from other branches: `next` passes it (`held for the batch on <branch>`); any pull onto another branch refused, `--reason` or not.
- Own-branch pull takes whole batch first: rank, cap no refusal, no `preempt` line. Other refusals stand: live pull elsewhere, fold-in guard, resources, `requires:`.
- Lift: your own step, `set <ID> --unset batch`, when owner drops a record or topic abandoned (then releases session's pulls).

## When the session reports

Session runs touched tests, sends you branch, tip, results, records; one gate after review, on your ask. Take it as work: review, verdict, land, close. The session never lands.
