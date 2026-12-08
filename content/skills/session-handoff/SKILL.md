---
name: session-handoff
description: Use at a coordinator's session start (fresh or as a successor), when the hub's usage crossover tells you to checkpoint and stand down (coordinator or long-running session), and when a coordinator needs a successor for its context or has nothing left to start. Covers the start checks, the state note and the ready record.
---

# Session start and hand-off

Successor: context (own call) or account (hub's checkpoint) only; never for work (`next` is pulled). Never mid-landing, live session, exclusive window.

## Coordinator start

1. List agents, sessions (host tool). Other live coordinator here, not predecessor: stop, tell owner.
2. Coordinator, agent (optional) profiles by section (`doc_index.py --find <topic>`; tool `doc_find` first, entries only; CLI fallback); `docs/ops/coordinator-runbook.md` if any, reread after compaction. No agent profile: `<kit>/content/default-profile.md` + README + instructions; landings need owner's go: a hub question, `--class go`. No coordinator profile: instructions, README, CI, scripts, inferences marked; never wait.
3. `python <kit>/tools/coord_state.py -C <repo> start`; start context: note path + tail, `hub pending`, `next`, `--classify`, `rulebooks`; "could not read X": run it. Guessed note: `state-<your session name>.md`. Successor ("read <state file>"): whole note; `# Coordinator state:` note: `python <kit>/tools/coord_state.py -C <main checkout> show --session <old session>`. Fill holds: `python <kit>/tools/launch.py fill-hold` (<kit>/docs/hub-fill.md "Fill hold and usage"); one on your repo or the machine: start nothing new until it ends. A successor's one hub act at start is the `checkin` record its first message asks for.
4. Real state before note: `python <kit>/tools/land.py -C <main checkout> --queue` (tool `land_queue` first; CLI fallback); per listed landing `python <kit>/tools/gate.py wait-result <branch> --tip <sha> --kind land --timeout 0 -C <main checkout>` (`RESULT`: final; exit 7: running, rerun `wait-result` in background, never resubmit); `git ls-remote <remote>` main + branches; processes, jobs, ports; `python <kit>/tools/machine_lock.py status`; profile's locks, ports.
5. Predecessor's agents report to it; never await them. Re-dispatch a worktree only once stopped (no cwd process, 5 min unchanged); else wait.
6. `python <kit>/tools/worktree_remove.py -C <main checkout> --classify --apply` (removes A, E; drops O). B: land or record why not. C: dispatch, or stop record + `--abandon`. L: never land, reuse, remove. Any pull quiet 4 h (no process, lock, queued verdict): `python <kit>/tools/backlog.py -C <checkout> release <ID> --reason "<why>"`. `python <kit>/tools/backlog.py -C <checkout> list --orphans` (tool `backlog_list` with `orphans` first; CLI fallback): every pull, its state. Each `NO WORKTREE`, `NO LIVE AGENT` or `IDLE` row not yours in flight, and each note "Open pulls" row with no `<ID>: agent` judgment line whose `pulled_session` is the predecessor's: built and gated, land it (adopt); else re-dispatch; else its `->` route (`release`); else a hub question. Any other row with no agent line: a hub question.
7. Pricing: `python <kit>/tools/backlog.py -C <repo> list --needs-priority` (tool `backlog_list` with `needs_priority` first; CLI fallback); price every one, follow-ups included: skill backlog-pricing step A first (close, retire or narrow), then 1-5; owner-needed: bound hub question (skill hub-ops), batched with look-ahead ones.
8. Queue note's unsubmitted LAND verdicts; fill slots.
9. No fill-check job (host cron tools), or one with other text (delete it): create, recurring `17 * * * *`: "Fill check: count agents in flight against your cap. A free slot and no fill hold on your repo (`launch.py fill-hold`): start an item of yours that can start, else pull the next record from `next` and dispatch it. Items waiting on a landing, a live slot or an owner answer hold no slot. Nothing startable, no agent in flight or waiting on a gate, landing queue clear: post a `stop` ready record (Checkpoint step 4). Else do nothing and say nothing." No pull check job: create, recurring `23 */4 * * *`: "Pull check: run `python <kit>/tools/backlog.py -C <checkout> list --orphans` (tool `backlog_list` with `orphans` first; CLI fallback). Each `IDLE`, `NO LIVE AGENT` or `NO WORKTREE` row, any coordinator's, not held by an agent of yours in flight or waiting on you: adopt it, re-dispatch it or release it by its `->` route. `IDLE` (quiet past the 4 h bar: no commit, file change, process, lock or queued verdict): `--reason "quiet past the 4 h bar"`. `NO LIVE AGENT` (its tree is dead): `--reason "no live agent"`. `NO WORKTREE`: `--reason "no worktree; quiet past the 4 h bar"`, refused unless quiet. None: say nothing."
10. Day's first start: daily prune; weekly: tool-set report (skill coordinator-dispatch, Upkeep).

## Checkpoint (the old session)

1. No dispatch, submit; submitted landings finish alone.
2. State note (coordinator: `<agent temp>/<repo slug>-coordinator/state-<session>.md`, outside repo; else profile's path). Open items, facts apart from assumptions: brief, scope, running work, branches, worktrees, hashes, jobs, logs, held locks/ports/resources, LAND verdicts (branch, tip, reviewer, range), landings needing action, open pulls (id, branch, `pulled_session`), owner items, blockers, next step, detached run ids (lock runs, landings, containers). Event log on: only `judgments-<session>.md` (what render lacks; per pull with a running agent, `<ID>: agent <name/id>`: the note's Open pulls lists every pull, and one with no agent line has no known agent), then `python <kit>/tools/coord_state.py -C <repo> show`.
3. Name running agents' branches, worktrees.
4. Ready record, on the hub only: `hub_handoff_ready` (kind `handoff`: the hub's checkpoint; `restart`: context spent, same account; `stop`: nothing startable, all LAND landed, queue clear, no agent running or gating; state_path; from your key) or `python <kit>/tools/hub.py handoffs add --kind <kind> --state <state file path> --from <key>`. The hub acts on `restart` and `stop` itself (coord-restart's ready records), unless it holds (`<kit>/docs/launcher.md` "Hub restart", Ready records): no to-do, no launch.py command of yours. A hub that cannot post it: say so, no retry.
5. Idle, land nothing, send nothing more (a write after the record makes it stale). `handoff`: the hub stops you once your successor has checked in. `restart`: the hub recycles you on your own account, then stops you once your successor has checked in. `stop`: the hub stops you; new startable work or an owner answer starts you again.

## Never

- Gone session record = ended process.
- Saved note = permission beyond what it authorises.

Details: `<kit>/docs/launcher.md`; `<kit>/docs/coord-state.md`.
