---
name: land-branch
description: Use as a coordinator or lander before queueing a branch for landing and after every landing. Covers verdict.py add and carry, <kit>/tools/land.py --submit, batches and folding, the RESULT verdicts and what to do on each, verifying the push, closing records, after-landing notices and cleanup. The one copy of the landing procedure.
---

# Land a branch

Submit each LAND at once. A session with the kit-land tools uses each tool first, the CLI as fallback: same checks, lines and exit codes. `verdict_add` and `verdict_carry` are the coordinator's only (the verdict-queue row refuses a lander); a lander uses land_submit, land_result, gate_run and gate_result. `checkout` is the main checkout (gate_run: a linked worktree); the session is the server's, never an argument.

## 1. Queue the verdict

- `python <kit>/tools/verdict.py add -C <main checkout> --branch <branch> --tip <full sha> --verdict LAND --risk <Low|Medium|High> --reviewer <type> --reviewer-model <model> --reviewer-id <id> --author "<commit author> / <author agent type>" --range <base>..<tip> --session <session> [--follow-up <ID>]` (`<kit>/docs/gate-landing-policy.md` "Strict paths"). Refuses: own review at any risk; sub-strong reviewer at High; LAND over `Verdict: SEND BACK`; reviewer's report not naming `--tip`; no full `Checks:` line; plain LAND over UNMET Done-when; `--follow-up` with no open record, or naming a record the branch holds pulled that its landing closes (no `Part-of: <ID>` line); new non-test source file/class, and no approving design review: a record the branch holds pulled carrying `design_by` while its `## Design` is unchanged (skill branch-review, A.2). Tool: `verdict_add` (the same fields; `records`, `follow_ups` arrays).
- `--author`: never an approval or ruling; hub commit: `PM kit hub / hub`; the landing reads the Owner-Approval trailer.
- Main merged into reviewed branch: `python <kit>/tools/verdict.py carry -C <main checkout> --branch <branch>`. `CARRIED`: clean merge, verdict moves. `NOT CARRIED`: re-review, re-queue. Tool: `verdict_carry`.
- Needs its gate green on that tip (author's `gate.py -C <worktree>`, or `gate.py external -C <worktree>` once the coordinator pushes the reviewed tip of a kit/ branch, only to run `gate.py external`, never force, never main, only where the base has the workflow); `land.py` says what it lacks (`<kit>/docs/gate-run.md` "The final gate"). Accepted scoped gate: never bounce.

## 2. Submit

Main checkout; one bare background call; flags before `--submit`:

`python <kit>/tools/land.py -C <main checkout> <branch> --expect-tip <reviewed tip> --reviewed-by <reviewer id> --wait-result --submit`

- Tool: `land_submit` (`branches`, `expect_tips`, `reviewed_by` arrays, same order; never waits), then `land_result` with `SUBMITTED`'s run id, again while `PENDING` (code 7, at most 10 s a call). Gate: `gate_run` (`checkout` a linked worktree), then `gate_result` likewise.
- `--reviewed-by`: verdict's `reviewer_id` (Medium+: analyst's; never your own session). Batch: `--expect-tip` + `--reviewed-by` per branch, same order; miscount: USAGE + `Instead:`; no verdict: REFUSED.
- Prints `REVIEW` lines, `SUBMITTED ... wait: ...` (missing: report), `RESULT`, JSON per branch; exit = landing's. Wait for host exit notice; no poll, sleep, Monitor (`<kit>/docs/gate-landing.md` "Submitting a landing", "Waiting in the same call").
- Killed before `RESULT`: background `gate.py wait-result <branch> --tip <sha> --kind land -C <main checkout>` from `SUBMITTED`. Queue: `python <kit>/tools/land.py -C <main checkout> --queue` (tool `land_queue` first; CLI fallback).
- **Batches.** Queued submissions fold up to `"landing".batch_max` (default 5; 1: off); `FOLDED: ...`; may reorder. Profile **Landing** allows: several verdicts, same-tests or nested-tests branches only (`<kit>/docs/gate-landing.md` "Batch"); all or nothing. Strict, `.kit.json` branches: alone (`land.py --check-strict`).

## 3. Read the RESULT

Last line: `RESULT <verdict> land <branch> at <tip>: <line> (<log>)`. `pass` with `(pushed and verified on ...)` or `(already on ...)`: no re-check. Other verdicts: confirm main untouched, read-only: `git ls-remote origin <main>`; `git merge-base --is-ancestor <tip> origin/<main>`.

| Verdict | Means | Do |
|---|---|---|
| `pass`, `LANDED ...` | landed, on hub feed | records, notices; feed `WARNING`: stays in `coord_state.py show` until handled |
| `fail`, `CONFLICT ...: the author merges main` | no change | author merges main (skill branch-sync), re-review, gate, resubmit |
| `fail`, `NOT LANDED: ...` | red gate/refused push; main untouched | send back with failing lines; main stray: `python <kit>/tools/stray_restore.py -C <main checkout>` |
| `refused`, `busy`, `not-run`, `usage` | line says why | fix; a hub to-do only if owner must act |
| `stuck`, `STUCK: ...` | lock held for owner | hub to-do (skill hub-ops step 3) with the lines verbatim in `--detail`, `left:` too; do nothing else |
| `error` | exception/dead process | `land.py --queue` (tool `land_queue` first; CLI fallback) + log; then as `refused` |

## 4. After a landing

- Records: last commit `Closes: <ID>` (slice: `Part-of: <ID>`); `land.py` closes/releases. First: owner decisions (quoted, dated) to decisions log; constraints beside code. Still open on main: coordinator closes (skill backlog-ops); lander reports.
- Notices: `<merge>` from `LANDED <branch> on <main> at <merge>`, `<base>` from JSON `"base"`. Tell workstream `<W>` only if `git diff --name-only --no-renames <merge>...<W>` and `git diff --name-only --no-renames <base> <merge>` share a file; name the merge (skill branch-sync).
- Cleanup: `land.py` removes branch, worktree, remote branch. `kept` lines, push verified: repo command (`--find cleanup`), else `python <kit>/tools/worktree_remove.py -C <main checkout> <worktree>`. "Filename too long"/"Permission denied": leave, report. Absolute paths only.
- Test pinning files outside its module: map in gate selector (`--find gate`), else next landing reds.
- Red promotion (hub `promote-red`) or daily run: fix first; fix landed: `<kit>/tools/promote.py -C <main checkout> --fixed <sha>`; one failed fix: `--hunt` (daily: `daily_full.py --bisect`); `<kit>/docs/modules/staging-design.md` "Culprit and revert". Hub `promote-machine-red`: fix the machine or tool, not the tree (no `--fixed`, no `--hunt`).
- Pin bumps: `pin-bump:` lines say what the landing filed in grouped repos' stores; a `WARNING` one: run the `backlog.py ... add` it names (`<kit>/docs/pin-bump.md`).
- New session: `land.py --queue` (tool `land_queue` first; CLI fallback), record land results (skill session-handoff); never resubmit queued.

## Lander

Optional: sections 2-3 for its branch/batch; section 4 is coordinator's (lander reports open records, `kept` lines). Not landed: report; coordinator re-queues.
- Inputs (missing: say so, stop): branch; reviewed full sha; verdict (LAND; LAND WITH FOLLOW-UP + where recorded; GO); extra gate + resources.
- Main checkout, main branch, `git status` clean; never inside the worktree being removed.
- Docs touched both sides: merged lines = main's + branch net (`git diff --numstat <merge-base> <branch> -- <path>`) ±1, else stop, report.
- Extra gate: profile **Shared resources** lock, run (test-runner), release before submit (else deadlock).
- Pre-submit: `python <kit>/tools/backlog.py -C <main checkout> landable <branch>`. 0 LANDABLE, `closes <ID>`/`releases <ID>` per pull (`a slice branch needs a Part-of: <ID> line`: report, don't submit); 2 NOT LANDABLE, 1 CANNOT TELL: report. Never widen scope.
- One rerun, known flake only (`--find flakes`). Temp: `<scratchpad>\lander\`.
- Report: branch; old/new main; merge commit; test counts; extra gate; pushed + hashes; worktree removed; open records; follow-up location; judged lines.

## Never

- Force-push; push other than main via landing; `git add -A`, `git commit -a`, others' changes; hand-close/amend records; `reset --hard`; `branch -D`/`--force`; `git worktree remove`/`git branch -d` from a worktree; land without verdict or on moved tip (unless `verdict.py carry`); jump queue, break a lock; `head` on native output.
- Lander also never: edits code, scenes, tests, CI; resolves conflicts; judges readiness; removes unnamed worktrees/files; adds unbriefed flags, modules, cleanup.

Details: `<kit>/docs/gate-run.md`, `<kit>/docs/gate-landing.md`, `<kit>/docs/gate-landing-policy.md`; `<kit>/docs/worktree-remove.md`.
