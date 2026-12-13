---
name: coordinator-dispatch
description: Use as a coordinator before any dispatch - pulling the record, the worktree, writing a brief, choosing the role and tier, assigning shared resources or a measurement, requesting a deep-worker session, continuing or resuming agents, and the daily prune and weekly tool-set upkeep runs.
---

# Coordinator: dispatch

## Before the agent starts

- **Pull at dispatch**, never after: `python <kit>/tools/backlog.py -C <worktree> pull <ID>` (`--session <key>`: session-owned). Finished work on an unpulled record gone from the offer: pre-emption. Unpriced: outside the offer, so `pull <ID> --reason "<why>"` (skill backlog-pricing); builder never prices.
- **Design first: pull `--design`**: `pull <ID> --design` holds the record but claims no scope or resource, so a broad scope blocks no build while the design is written and reviewed; the guard holds the branch's source writes. Before the claim, `set <ID> --add-scope <path>` for each `## Files` path the scope lacks (the claim narrows to Files and refuses a path outside the scope). Publishing the approving review with `record` claims it (skill branch-review, A.2); else claim with a plain `pull <ID>` as that branch (`--as <branch>` from the store); a `STALE:` line means main changed the design's scope since it was read: have a design reviewer re-check it (`<kit>/docs/backlog.md` "Design pulls").
- **Fill free slots from plain `next`**, not `--session` alone: a session `next` offers only that key's records; its NOTE `the N untagged are in plain next` means records it does not offer. Empty session offer is not "nothing startable".
- **Bundle** same-area open records, still reviewable; never high-risk with unrelated work.
- **One workstream = one branch = one worktree**: `python <kit>/tools/new_worktree.py -C <repo> <branch>` unless profile differs; dispatch into it, never a host-isolated one.
- Another session's worktree: written only by its agent or one dispatched in; never you via `-C`, never round a refusal.
- Running topic session's record files: no dispatch.
- `.kit.json`, owner-only paths (`--find kit-json`, key `owner.paths`): a hub approval (skill hub-ops step 5), never a builder.
- Redesign/mockup slices: umbrella record's element checklist, one line per element, each slice-owned; closes when all ticked against landed slices (`<kit>/docs/backlog.md` "Umbrella records").

## The brief

Fields:
- Role: role; why raised (roster.md).
- Record: ID, observed failure, done state; no unneeded machinery (option, tool, seam). Removal: what goes; done when net lines fall; nothing added to enforce it.
- Design: design-doc section + "design first: report your design and wait for approval" (skill builder, step 3); small change: approved home, contract, files. Split or new class: never small, never set by docs; design (parts, one job each, dependency direction, net size) reviewed.
- Design review: its brief names the branch, the worktree and the record whose `## Design` it reviews. Before it, add-scope any `## Files` path the scope lacks. On its APPROVE you publish it with the record (skill branch-review, A.2); until then the guard holds the builder's source writes.
- Read: exact files, sections, ranges, `path:Symbol` entries, code/tool/test extended; doc topics, never pasted rules. No paths: ~35 builder calls.
- Scope: their files; others' files, whose.
- Risk: level; risk-map path or why higher (unlisted no reason).
- Resources: assigned locks, ports, devices.
- Tests: touched tests while building; no gate before review; one gate on reviewed tip after verdict.
- Owner: where the owner's answer is kept (record's `## Owner answer`); never restated.
- Limits: no land, merge or push (a remote worker pushes its own branch).

Rules:
- Extra checks, overridden steps only; never restates or shortens a skill checklist. No-tests brief keeps skill builder's "Delete stale tests" (commit names current cover).
- Repo brief template (`--find brief`) followed.
- Review (analyst): tool `review_pack` first (CLI fallback: `python <kit>/tools/review_pack.py -C <repo> <branch>`), + approved design.
- Docs-writer: keyword lines `ID | status | area | keywords | ref`, max 300 chars (`specialty-docs` `doc-writing.md`, "Findings and doc edits").
- Owner-approved change: author asks from worktree (skill hub-ops, step 5), files at approval's base; hub commits on approval, author never.
- Specialty (`specialty-*` in `<kit>/content/skills/`; the creative ones in `<kit>/content/packs/creative/skills/`): "Load skill `<name>` first"; role >= its `Dispatch:` minimum. Creative: `creative.md` beside this file, first.

## Which role, which tier

`roster.md` beside this file: roles, tiers, reviewer model, deep-worker requests, routing. Tiers, host model maps: `<kit>/docs/ROSTER.md`.

- **Remote worker** (where your host offers a remote agent): a heavy run needing nothing local (no lock resource: GPU, device, port, live client, hub; no owner paths, local-only data or secrets) goes there, not to the lock queue. Brief self-contained. Pull from a local worktree made first (`new_worktree.py`); nothing is pushed before dispatch: the worker starts from the work base on that `<area>/<slug>` and pushes only it (never the base, never force, never lands). It has no `<kit>` folder: the brief gives the commit form, `git commit` by explicit paths (never `git add -A`) with the Co-Authored-By trailer `<kit>/docs/commit.md` gives, the model named in the brief. Fast-forward the worktree from the fetched branch; then as any branch: the one gate on the reviewed tip is the final gate (`<kit>/docs/gate-run.md` "The final gate": local, or the external run where the base has the workflow), whose record lives here and checks what the kit's tools would. Landing removes the remote branch. No remote agent, or unreachable: dispatch locally, note why.

## Shared resources and measurements

- Serialise profile's unshareables (test machine, database, ports, deploy target, lock files: `--find lock`). Unlisted, collision possible: stop, ask.
- Quoted-number run owns the resource: pause all, run, release. Design, arms, decision rule written first; counts with sample size; rule applied literally; later readings apart.
- Scratch folder per agent. "Nothing running": check processes.

## While agents run

- Review hand-backs at once; same agent while cache warm (`<kit>/docs/ROSTER.md`: longer-window role). Profile's round count per artefact, then reseed from written summary; review analyst, long-context strong/deep coder: fresh. Never park a large-context agent for a small fix.
- Busy agent may miss queued message: resend in full.
- Background run dies with agent: replacement reads logs first; before resume/replace check its jobs, lock runs, ports, worktree.
- Few long-running agents.
- **Agents that die together** (API error, usage limit): shared resources first (orphans, stale locks, ports, main vs remote); continue each with short summary, most valuable first. Usage limit: wait.
- Host planner may lack write tool: plan in report. Never assume one host's agents, tools, file names on another.

## Upkeep

Daily prune, stale worktrees, weekly tool-set run: `upkeep.md` beside this file.
