# PM session-start checklist

Retired by PMSTART-SPLIT. The code is gone and the claude host has no `pm` start part, so no PM
session gets a checklist: a session whose settings still run `boot/hook.py claude SessionStart pm`
gets the hook entry's soft failure (plain text, exit 0). The checks that served every session moved:

- to the coordinator start (`kitlib/coordinatorstart`): the machine config lines (`configcheck`,
  docs/kit-json.md "Session start"), eng_review (docs/engineering-rulings.md), the rulebooks line
  (docs/ledger.md), and its own repository's memory, allow rules and worktree sweep task
  (`repochecks`; docs/allow-rules.md "Session start", docs/machine-setup.md "Extras");
- to the hub's `machine-check` job, whose note the coordinator start shows when it is not `ok`
  (docs/hub-push.md "Machine check"): the marketplace paths, plugin enabled, agent temp, C: drive,
  console tasks, foreground lock and kit currency checks (docs/pm-data-branch.md "The kit
  checkout"); the rest of the plugin export check is the plugin-refresh job's (docs/plugin-source.md
  "Behind warnings");
- deleted: repo prep (a repository is prepared at its first worktree, docs/new-worktree.md), the
  kit fetch and fast-forward (the lander fast-forwards local `main`), and the shared worktree sweep
  task name line.

What follows, down to "Config", is the PM-only part of the retired checklist, kept as the record
until PM-REMOVE-TEXT removes the PM role and this file. "Config" and "Hook" still hold: the
`pm_start` key keeps its other readers.

Checks it printed: standing rules, the hub (with the hub's session watch), the hand-off file ("Hand-off file"), reminders due, and coordinators not running (no host session process, the images `hosts.json` names, with the exact, case-sensitive `--remote-control` name, as `kitlib/launcher/lookup.py`); each coordinator line named the
`launch.py start --session <key> --account <n>` that starts it (docs/launcher.md). A repository in sessions.json with no live `consultant-<repo>` session (and no consultant entry of its own) gets one `consultant-<repo> is not running: launch.py consultant --repo <repo> --repo-path <folder>` line, the folder from the machine config's `launcher.repos` or `<its checkout>` when it is not there (no config switch). `<n>` is the account
this PM session runs on, not the entry's stored one, so the PM
launches every coordinator, the kit's included, from whatever account it started on; when that
account cannot be identified the line says `--account auto` (pick-account's choice). A coordinator the PM stopped on its `ready to stop:`
reply (skill session-handoff) is listed too; the PM starts it only when its repo gets startable
work, an owner answer or an approval, adding a `--prompt` that names the reply's note.

A PM that still runs but has lost its Remote Control link (an outage; the web app no longer lists it) is relaunched with `launch.py pm-relaunch --name <new>`: a fork of its conversation under the new name, the old session told to stand down, its window closed by the owner (docs/launcher.md "PM relaunch"). After a relaunch the PM runs under that new name, which coordinators.json's `pm_name` holds: every session the launcher starts afterwards is told that name first in its first message (`start.pm_ref`), and the roles message the PM session their start context names, else `Project Manager` or `pm-session`. A session started before the relaunch keeps the old names: the owner tells a long-running coordinator the new name, or recycles it. The hub's PM delivery finds the fork by its session id.

A PM run in the desktop app (not started by `launch.py`) is reached by hub push only when its session name is `Project Manager` (any case) or `pm-session`; under any other name its pushes end `no-live-session` until the session is renamed (docs/hub-push.md "Push notifications").

Hub (docs/action-hub.md): the
lines read the machine config's `hub` key (`kitlib.hubclient.settings`), or every default (port 8790)
when there is no `hub` key. The check only asks the loopback server on `hub.port`, through
`kitlib.hubclient.client`; it starts no process and never starts the server, and it imports
no server module (`kitlib/hubsite/`). Each ask (`GET /api/v1/health`,
then `GET /api/v1/pending?for=pm`, then the filed answers' two, "Filed answers") waits at most `HUB_SITE_TIMEOUT_S` (1.5 seconds). The pending
ask is the PM's items only, the list `hub.py pending --for pm` prints: an item routed to a creator
that can still be reached is that session's to ack, and a PM ack would hide it from the creator's
wait. The lines:
`hub: server up on port <n>, <k> pending for the PM` (`<k>` is 0 when the answer's `items` is not a
list); a `hub: WARN this hub server is running older code than the hub code now on disk. Owner step:
restart the Action Hub: python "<hub.py>" restart ...` line when the server's health `code` says
so (docs/hub-serving.md "Stale code"; none from a hub that gives no `code`); when `<k>` is above 0, a line to process the items (`hub.py pending --for pm`); then the push line
from the health answer's `push` (docs/hub-push.md
"Push notifications") and its `jobs` block of the `session-watch` job (docs/session-watch.md). No session runs a background `hub.py wait`: each reads `hub.py pending`
once at start, and the hub pushes every answer and done to-do to the session that owns it. The
push line is `hub: push up (last delivery to the PM: <last>, <n> undelivered); session watch
<state>` while push is up; `hub: WARN push down (...); ...` when it is down, and `hub:
WARN push notifications are off on this server, ...` when the hub runs no push worker (`push`
null), each naming `hub.py pending --for pm` to read by hand. `<last>` is `none yet` before the
first delivery. The session watch part is one of:
`session watch up (last success <s>s ago)` while the job is healthy (`kitlib.pmwatch`
`session_job_healthy`: fewer than 3 failures in a row and a success at most 300 s old);
`session watch starting (no run yet)` while its block shows no finished run and no failure (the
first 30 s after the hub starts); `session watch down (last success <s>s ago): read hub health
jobs.session-watch (its error and note); a hub restart starts it again: python "<hub.py>"
restart` otherwise; and `session watch none (...)` when health names no `session-watch` job. Up
and starting keep the line plain while push is up; down and none make it `hub: WARN`. A
`starting` that never ends (a first run that hangs) is not bounded: health gives no uptime
(docs/session-watch.md "Limits"). The health answer's `watcher` field is not read.
Every value is checked against the states the hub gives (`?` otherwise), so no server text
reaches the line. The `wait` verb stays for a caller that wants it. Failures, each one line:
- Nothing listens: `hub: hub server down (nothing listens on port <n>): start it with python
  "<kit>/tools/hub.py" serve`.
- No PM repository pointer in the machine config, so the hub has no token folder: `hub: no PM repo
  pointer is set, so the hub has no token folder: set it with tools/machine_setup.py --pm-repo <PM
  repository> (an elevated owner step)`.
- No token file (neither the agent's nor the owner's can be read): `hub: no hub token file is there
  to read: run python "<kit>/tools/hub.py" setup`.
- `GET /api/v1/health` answered, but not ok: `hub: server did not answer as the hub does (health not ok)`.
- Any other failure of `GET /api/v1/health` (a timeout, a refusal, an answer that is not the hub's): `hub:
  server did not answer as the hub does (<exception class>)`; the class is all it names.
- `GET /api/v1/pending?for=pm` fails after `GET /api/v1/health` answered: `hub: server up on port <n>, pending not asked
  (<exception class>)`.
- The `hub` key is there and cannot be used (the machine config check refuses it, or the hub
  settings do): `hub: the hub key of the machine config cannot be used: <the configuration error's
  own text>`, on one line and cut at `HUB_ERROR_MAX` (400) characters. The text names the key and
  the rule it broke, never the rejected value (`_without_values` strips the `, not '<value>'`
  part); the `hub` key holds no token.
- A machine config that cannot be read at all, or whose check fails with no `hub` key in it: `hub:
  the machine config could not be read (<exception class>)`.
No token or server message reaches a line. No check looks for a watcher process: the hub's
session-watch job is the one session watcher (docs/session-watch.md).

## Filed answers

When the hub is up and its pending ask answered, the hub lines end, before the push line, with at
most one line counting the owner's answers the hub filed into their records since the last PM
start that are still `filed`, waiting for their askers, or that the hub marked done once their
askers had them (`done_by` `hub`; docs/hub-questions.md "Filing
the answer"). An answer its asker has logged or marked done itself since is not counted, and one
answered again counts only once it is filed again, by that filing's time.
A filed answer that changed nothing for the PM to do (`filed_as` `held`, or `pulled` with a
worker on the record) is pushed to its asker, or the record's coordinator, not to the PM
(docs/hub-push.md "Push notifications"), so this line is where the PM sees the ones still unread. It is information,
not a step.
- The stamp: `pm-start-last.json`, `{"at": <ISO time with its offset>}`, in the folder of the
  session watch's state file (the `pm_watch` config's `state_file`, else
  `kitlib.pmwatch.default_state_file`; `filed_stamp_file`). The path is worked out only when the
  hub is up. A stamp that is missing, unreadable or holds a time with no offset counts as
  24 hours before now (`FILED_FALLBACK`).
- The asks: `GET /api/v1/questions?status=filed&since=<T>`, then the same with `status=done`,
  each at most `HUB_SITE_TIMEOUT_S` (1.5 seconds), the third and fourth asks of the check. The
  route keeps the questions written (`updated_at`) at or after T; the line counts those whose
  `filed_at` is at or after T, of the done ones only those with `done_by` `hub`.
- The line: `hub: <k> answer(s) filed into records since <T>, for your information: python
  "<kit>/tools/hub.py" questions --status filed --since <T>`, then, when the hub marked `<d>` of
  them done, `; <d> of them marked done by the hub once their asker had them (done_by hub):
  python "<kit>/tools/hub.py" questions --status done --since <T>`; no line when `<k>` is 0.
  Those commands list them: `hub.py questions --since ISO` passes the route's `since` (it lists the
  questions written at or after it, with or without `--status`).
- The stamp is rewritten with now (whole file, through a `.tmp` and a replace) once the hub has
  answered both asks, line or no line, so the next start counts from this one; a stamp that cannot be
  written is not reported, and the next start counts again from the old time.
- Failures, each one line, and the stamp left as it was: the stamp's path cannot be worked out
  (`hub: answers filed since the last start not counted (<exception class>)`, and no ask), or the
  ask or the done ask fails (`hub: answers filed since <T> not asked (<exception class>)`). A hub that is down, or
  whose pending ask failed, gets no digest and its stamp is neither read nor written.

## Hand-off file

The PM keeps one hand-off file in the PM repository and edits it in place, never a dated copy. The check read
only the file `pm_start.handoff_file` names and prints `read first: <file>`, or `no hand-off file
<file>: create it ...` when it is not there. When `pm_start.memory_dir` is set and holds any
`pm-handoff*.md`, one more line says `hand-off notes belong in <file>: merge and delete <those files>`.
A relative `handoff_file` with no PM repository found (no readable `sessions_file`) is one `could not
check handoff` line.

## Config

The machine config (docs/kit-json.md "Machine config keys"), key `pm_start`. Its readers now: the
hub (`sessions_file`, `repos`, `repo_paths`; `kitlib.config.pm`, `kitlib.hubsite`,
`kitlib.hubbacklog`), the reminders job (`reminders_file`), the launcher, and the coordinator start
(`eng_review`).
`<home>`, `<pm-repo>` and `<kit>` stand for absolute paths.

```json
{"pm_start": {
  "memory_dir": "<repo drive>/Agent-memory/<pm-repo>",
  "handoff_file": "HANDOFF.md",
  "reminders_file": "<config-dir>/reminders.json",
  "sessions_file": "<launcher state_dir>/sessions.json",
  "eng_review": ["EX-API-*"]
}}
```

- `handoff_file` (optional): the PM's one hand-off file, default `HANDOFF.md` in the PM repository's
  work tree (the repository holding `sessions_file`); an absolute
  path is used as is. See "Hand-off file".
- `reminders_file`: `[{"due": "YYYY-MM-DD", "text": "..."}]`. The hub server's reminders job
  (`kitlib.hubjobs.reminders`, every 300 s) reads the same file: its health note gives the due
  count and the first one's text, and it hands the PM one push when new reminders fall due (delivery
  is best effort: the push worker is in memory and a restart drops pushes still owed, so the health
  note stays the lasting record; the keys already handed over are in `reminders-pushed.json` next to
  the file). It never removes a reminder; a malformed entry is skipped and counted as a job failure,
  and until the file is fixed the new reminders are handed over again each run.
- `sessions_file`: `{"<key>": {"name": "<remote-control name>", "repo": "<repo>"}}`. An agent
  entry is checked by its effective switch: the hub's Settings `on` or `off` when set
  (docs/hub-records.md "settings/<setting>"), else its `autostart`; one that is off is not checked.
  When the hub's settings cannot be read the check uses sessions.json alone and prints
  `coordinator lines use sessions.json autostart: hub settings not read (<reason>)`.
- `pm_watch_cmd` (retired): the standalone watcher is gone; a config still setting the key is
  ignored without a word. The owner removes it.
- `eng_review` (optional, list of strings): the owner's design-review flags
  (docs/engineering-rulings.md), printed at each coordinator start (`kitlib.coordinatorstart`
  `eng_review`) so matching ENG questions go to the hub. Empty or absent prints nothing; a value that is not
  a list of non-empty strings prints "could not check eng_review".
- Optional too: `standing` (strings, each printed as "standing rule:"), `repos` (more repo names
  for the hub's menus) and `repo_paths` ({repo: folder} for the hub's backlog view,
  `kitlib.hubbacklog` `repo_root`; default the PM repository's sibling folder).

## Hook (settings.json)

Only in settings the PM session loads; the hook does not check which session runs it. It is not
in the plugin, which every session loads. Exec form, with `<pythonw>` the interpreter that
`boot/hook.py claude --settings-entry` prints (docs/guard-hooks.md "Go-live"), starts no shell. `pythonw` has no
console, so each program the checklist starts is started with a console that has no window: git
(`kitlib.git.cmd`) and the PowerShell that lists processes (`kitlib/proc/listing.py` `list_processes`) through `kitlib.proc.spawn`, `schtasks` with `CREATE_NO_WINDOW`
in `kitlib.schedtask.read.task_registered` (docs/daily-full.md "The schedule"). Put it in the PM
repo's `.claude/settings.local.json`, which only that checkout loads. `tools/machine_setup.py`
otherwise reads the account config folders (`~/.claude`, `~/.claude-*`, `default_config_dirs` in
`kitlib/launcher/accounts.py`), never a repository's settings, so this file is edited by hand, except that
`machine-setup.ps1 -PmSettings <file>` (its default mode) writes the hook to the one file it names and
refuses an account's `settings.json` (docs/machine-setup.md "Default mode").

```json
{"hooks":{"SessionStart":[{"matcher":"startup|resume|compact","hooks":[{"type":"command","command":"<pythonw>","args":["<kit>/boot/hook.py","claude","SessionStart","pm"]}]}]}}
```
