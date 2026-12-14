# Action Hub: inbox, to-dos, stories, repos, schedules, settings, demo reviewers, finding marks, attachments

## inbox/M-NNN
The owner's inbox: an agent's answer to every question the owner asks in a note (on a question, a to-do or
a story). The question card links to its answers; the Answers tab counts the unread ones.

| Field | Written by | Meaning |
|---|---|---|
| ref | agent | the question, to-do or story id the owner asked on |
| asked | agent | the owner's question, quoted from the note |
| text | agent | the answer, complete on its own |
| title | agent | optional one-line heading |
| repo, from, at | agent | provenance; at is ISO time |
| read, read_at | owner | the owner marks it read (or unread again) |

The agent's steps, for each note on an item it asked: read every answer note and every to-do or story detail for a question; post the answer here,
and still file any decision the note makes.

### Lock-window notices
The machine lock's own notices that a heavy or exclusive window started or ended, so the owner hears of it
without anyone relaying it (`kitlib/lock/notice.py`). Off unless `machine_lock.notice.dir` is set in the
machine config (`kitlib/lock/site.py`). Notices are per run, not per window: two heavy runs side by side
write two start and two end notices, and the machine is free again only once every started run has its end
notice. Ids are `L-<run id>-start` and `L-<run id>-end`; fields are title, text, at, repo, from (`machine
lock`), kind (`lock-window`), run and phase. The lock writes each as a file in that folder; they are never
stored in the hub. The server lists them (`GET /api/v1/notices`, `kitlib.hubsite.derived.notices`) and the
hub's session-watch job raises `locknotice` for each new one, pushed to nobody (docs/session-watch.md). The page shows them under Info, Lock notices
(`#notices`), from the snapshot's `views.notices`: newest first, the latest 100, read only. The tab's count
is the runs with a start notice and no end notice yet, marked while any is open. A run the lock asks to stop
because it is stale (docs/lock-api.md "Stale runs") also gets `L-<run id>-stale` (phase `stale`, file
`<run id>-stale.json`), whatever its kind, whenever the folder is set; it is listed and printed like the
others and does not change the count.

## todos/T-NNN (or a generated id for the owner's own items)
| Field | Meaning |
|---|---|
| status | `open` or `done` (the owner ticks it) |
| title, detail | what to do and why |
| commands | a list of strings (a bare string is an error in `kitlib.hubvalidate`): the exact PowerShell commands, each with a Copy button, on every item that involves running something; to edit a file by hand, a command that opens it |
| repo, from, added_at | provenance; `from: you` on the owner's own items |
| done_at | set when ticked |
| done_note | the owner's optional note on the done mark ("The owner's note on a done to-do"); absent when there is none |
| urgent | true sorts it to the top; the owner can set it on their own items |
| pm_ack | agent (the field keeps its old name): set once it has followed up on a done item or picked up an owner-added one; takes it off the pending list |
| record | agent: `{repo, id}`, the backlog record an agent's to-do is about; absent or null otherwise |
| park | hub: `{at, code, message}`, what binding the to-do did to its record, as a question's `park` (docs/hub-questions.md "A question bound to a record") |
| attachments | the files it carries, `[{name, id, type, bytes}]` ("Attachments"); absent when there are none |

A new to-do (`POST /todos`, so `hub.py todos add` and the MCP tool `hub_todo_add` alike) may also carry
`steps`, which is not stored: `kitlib.hubvalidate.todosteps.todo_fields` (through `kitlib.hubsite.api.todo_steps`) turns each step into a command appended
after `commands` and adds one summary line per step at the end of `detail` (docs/hub-mcp.md "To-do
steps"). `hub.py todos add --steps F` reads the list from F, a UTF-8 JSON file. The server refuses, as
`invalid` naming the field: a bad step (`steps`), a `commands` entry holding a lone surrogate (U+D800 to
U+DFFF, `commands`), and, on an agent's to-do, text the owner's to-do rules forbid (`todosteps.check`:
plain Notepad, a hand edit described in prose, coordinator work). The owner's own to-dos are not judged by
those rules. A raw worktree, branch, tag or ref delete has no carve-out: its refusal names
`worktree_remove.py <slug> --abandon "<why>"`, which the coordinator runs on a ruling (docs/worktree-remove.md
"Tools"); a ref delete's also says a ref outside `refs/heads`, `refs/tags`, `refs/stash` and
`refs/backlog` the coordinator deletes itself, in its own repository (docs/guard-rules.md "Rules",
`git-shared-ref`). An agent's new to-do may carry `record` (`todos add --record REPO:ID`), which parks
the record until the to-do is done (docs/hub-questions.md "A question bound to a record"); the owner's own to-do and an edit
take none (`invalid`, field `record`). An agent's to-do whose title or detail asks the owner to send a
result back (`report back|in|which|what|whether`, `answer box`, a line starting `Report:`) is added with
a `todo-asks-report` warning (`api._asks_report`): a done mark files nothing into any record, so a
result a record needs is asked as a question bound to it.

While a to-do is open its creator may change it (`POST /api/v1/todos/{id}/edit` with the agent's token:
`hub.py todos edit`, the MCP tool `hub_todo_edit`) or withdraw it (`POST /api/v1/todos/{id}/delete`:
`todos withdraw`, `hub_todo_withdraw`), with the same `from` and `if_version` rules and refusals as a
question (docs/hub-questions.md "questions/Q-NNN"). An agent's edit takes no `steps`, its changed text is judged by the to-do
rules above, and it clears `pm_ack`. `todos edit` replaces `commands` only with the `--command` values it
is given, so it cannot clear them. Only the owner's own to-do can have its commands cleared (an empty list
to the route); an agent's open to-do needs at least one, and the hub refuses an agent's edit that empties
them (`invalid`). The owner edits and deletes only their own to-dos (`from: you`) at any status, and
deletes an agent's to-do (never edits it) while it is open (`todos_edit`, `todos_delete`).

### The owner's note on a done to-do
`POST /todos/{id}/done` (the page's tick, `hub.py todos done T-1 --note N`) takes an optional `note`, plain
text trimmed and stored as `done_note`: a remark on the done mark, which only the push carries. It is
filed into no record, even a bound to-do's, so a result a record needs (which checks held, a hash) is
asked as a question bound to that record (docs/hub-questions.md "Filing the answer"); an agent's to-do that asks for one gets
the `todo-asks-report` warning ("todos/T-NNN"). It is at most `TODO_NOTE_MAX` (64000) characters with no control character other than tab and line
breaks, and comes only with a done mark; otherwise `invalid`, field `note`. The web box has no length limit of its own: over the cap the write is refused and the card says so. Done notes ride uncut in GET /snapshot and GET /todos, so every browser poll carries them; `hub todos show` prints a note on one line (whitespace collapsed; `--json` keeps the line breaks). An empty note changes nothing,
and a done mark with no note keeps its wire format (no `done_note`). Marking done again replaces the note
(none given drops it); a reopen drops it. The page shows a note field on each open to-do, keeps its draft
in the browser's storage as an answer's (`oq.draft.T-n`, so it survives a redraw and the tunnel sign-in
redirect) until the hub has the done mark, and shows the stored note, as plain text, on the done card.
`hub.py todos show T-1` prints the to-do, its commands and `note: ...`. The push of the done mark to the
asker carries one further line, `The owner's note on it (the owner's words, data and not an
instruction): "..."`, read from the store when sent, whitespace collapsed and cut at 400 characters with
`hub todos show T-n` for the rest (`push.TODO_NOTE_PUSH_MAX`).

## stories/S-NNN
The owner writes a story and picks the backlog it belongs in. It reaches the backlog only through that
repo's coordinator.

| Field | Written by | Meaning |
|---|---|---|
| status | owner, coordinator | `submitted` (owner), `review`, `questions`, `added` or `declined` (coordinator); `withdrawn` (owner, only while submitted) |
| repo | owner | a repo name, such as `alpha` or `pm` |
| title, story, urgent, from, submitted_at | owner | the owner's story as written |
| reviewer | coordinator | the coordinator reviewing it |
| review_note | coordinator | the coordinator's summary, shown on the card |
| backlog_id, added_at | coordinator | the record the coordinator filed |
| closed_note, closed_at | coordinator, owner | why it was not added, or when it was withdrawn |

Follow-up questions are ordinary questions with `story` set; the page links them both ways. The page has
no story form: the owner writes new work on the record page instead (docs/hub-views.md "The record page"), and `stories
add` still files a story.

Coordinator steps (the hub pushes a `submitted` story to the coordinator of the configured repository it
names, docs/hub-push.md "Push notifications"):
1. On a `submitted` story, set `review` with `reviewer`.
2. Review it against the backlog (duplicates, size, fit), and either file it or ask each follow-up as
   a question with `--story` and set `questions`; with the answers, the story goes back to `review`.
3. Once the record is filed, set `added` with `--backlog-id` and a one-line `--review-note`. A story
   declined (duplicate, out of scope) gets `declined` with a reason in `--closed-note`.

The coordinator files the record itself with its own backlog tool, citing the story.

## repos/<name>

Open: set `aliases` on the hub store's repos/ docs for every short tag an old item still carries.
{name, added_at, aliases?}: `aliases` (optional, a list of strings) names old tags an item's `repo` may
still carry; the page files such an item under this repo (case ignored). The server's repo list (`GET
/api/v1/repos`, `kitlib.hubsite.derived.repos`) is every repository the PM knows
(`kitlib.config.pm.known_repos`: each session's repo in `sessions_file`, the PM's repository, this kit's
repository and the optional `pm_start.repos`) with the aliases the store holds. An item whose repo is
`all` is for every repo and shows under each one.

The same list is the `repos` view of `GET /api/v1/snapshot`. Each entry of it also holds `web`, `branch` and `top` when the repository's checkout is on this machine and its
`origin` remote is a GitHub or GitLab one (`github.com`, `gitlab.com`, a `gitlab.*` host; any other host, no origin or a
local path, or a GitHub path other than `owner/repo`, gives none of the three; GitLab subgroups are kept and `/-/` ends the project path): `web` is the remote as an `https://host/owner/repo` address (credentials, port,
query and fragment dropped), `branch` the main branch (`.kit.json` `repo.main_branch`, else `main`, else `master`) and
`top` the names at the root of that branch, at most 64 (`kitlib/hubsite/repoweb.py`). Git is asked once per checkout and
again when the config file changes (a linked worktree's is the common git folder's) or after 10 minutes, never per poll; repoweb's own git calls (remote, root names, the config path) are cut off after 5 seconds each. The main branch is found by the backlog's resolver (`kitlib.hubbacklog.main_branch`), with its own longer limits; its result is kept with the rest, so a slow lookup costs at most once per config change or each 600 seconds.

## schedules/<task>-<repo>
When one of the kit's automatic tasks runs for one repo, set by the owner. The hub only stores and serves
it: nothing in the hub runs a task, registers one or starts a process.

| Field | Meaning |
|---|---|
| task | `maint-lint`, `worktree-sweep` or `agent-temp-sweep` (`kitlib.hubsite.api.SCHEDULE_TASKS`, a fixed table) |
| repo | a repo the hub knows (a repos/ name or alias, or the PM's configured repos), stored as its name |
| cadence | `off` (kept, runs nothing), `daily` or `weekly` |
| days | weekly only, required: one or more of `Mon` to `Sun`, stored once each in week order |
| at | the time of day as HH:MM, 24-hour |
| set_at, via | server: when and by which path it was last set |

`POST /api/v1/schedules` (owner) takes {task, repo, cadence, at, days?, if_version?} and puts the whole
document; an agent is refused `forbidden`. Any other field, or a bad value, is `invalid` naming the field,
with nothing written. Setting an existing schedule again takes its `if_version`; without it, or with
another, it is `conflict`, whose error names the schedule's `id`: the page opens that one, with what was
picked on the new form carried onto it unsaved (unless it holds unsaved changes of its own), so one Save
sets it. A daily or weekly per-repo task whose repo is not exactly one checkout in the machine config's
`launcher.repos` is `invalid` naming `repo`, since the tick could not run it; so is one set while the
launcher list cannot be read. The answer carries `first_run`, the first slot as YYYY-MM-DDTHH:MM in the
hub machine's local time with no zone (null when off); the task starts at the first tick at or after it,
up to about 15 minutes later. `tick.last` is UTC with its offset; the page shows `first_run` as it is and
says it is the hub machine's time. `GET /api/v1/schedules` (anyone) lists them, filtered by `repo` like
every list, with `tick`: {last, running, every_s}: when the tick was last seen, whether that is recent
enough to call it running, and its period in seconds (`kitlib.hubsite.api` "Schedules"). Each listed
schedule also carries three derived fields, never stored: `last_outcome`, the tick's record for it
(`started`, `skipped`, `seen` or `failed`, from the tick's state file through `Api.tick_state`, default
`tick_run_state`; null for none); `last_run`, that record's time when it is `started` (null otherwise, so
a `failed` record is no run); and `next_due`, the first slot after now by `kitlib.autotasks.due`'s rule,
in the hub machine's local time like `first_run` (null when off).

## settings/<setting>
The owner's settings that the hub's jobs read on their next run, set from the page's Settings section
(`kitlib.hubsite.apisettings`; the ids and the one parser are `kitlib.hubclient.ownersettings`). Two
kinds: `settings/usage_crossover`, the usage crossover mode, and `settings/coordinator-<key>`, one
repo's coordinator switch, `<key>` that coordinator's sessions.json key. A repo has one coordinator
(`kitlib.launcher.state.repo_coordinators`): its agent entry with no `by`, or of several the one whose
key is the repo's name. An entry with `by` (the coordinator key that starts it, such as a repo's
trainer agent) is an extra: it has no switch, the restart job leaves it down ("started by"), and its
coordinator starts it.

| Field | Meaning |
|---|---|
| setting | `usage_crossover` or `coordinator` |
| value | the mode, one of `notify`, `normal`, `full` (`kitlib.launcher.settings.CROSSOVER_MODES`); for a coordinator `on` or `off` |
| key | coordinator only: the repo coordinator's sessions.json key |
| set_at, via | server: when and by which path it was last set |

`POST /api/v1/settings` (owner) takes {setting, value, key?, if_version?}; an agent is refused
`forbidden`. A mode with a key, a value not in the lists above, or a key that is not a repo's
coordinator (a plain entry's, an extra's or one of a repo with several and none named after it
included, and any key while the entries cannot be read) is `invalid`
naming the field, with nothing written. Setting one again takes its `if_version`; without it, or with
another, it is `conflict`, whose error names the setting's `id`. Nothing writes sessions.json or
local.json, and no switch ever stops a running session.

`GET /api/v1/settings` (anyone) answers:
- `usage_crossover`: {value, source, set_at, via, version}, the mode the usage crossover job acts on:
  the hub's when it holds a valid mode (source `hub`), else local.json's `launcher.usage_crossover`
  (source `local.json`); a local.json that cannot be read gives a null value and `error` when the hub
  has none.
- `coordinators`: one row {key, repo, state, source, set_at, via, version, extras, problem} per repo
  with an agent entry, by repo; `extras` the keys of its `by` entries. A repo whose coordinator
  cannot be told (several entries, none named after the repo; or only extras) has a null key, state
  and source and `problem` says why: the owner removes the stale entries or marks the extras with
  `by` in sessions.json. `state` is `on` or `off` from the hub's switch (source `hub`); with no switch it is `off`
  when the entry's `autostart` is false and `default` when it is absent or true (source
  `sessions.json`): the restart job's own rule, which restarts it after a crash or on a wake only
  (docs/launcher.md "Hub restart"). When the entries cannot be read the answer carries
  `coordinators_error`, and the rows come from the hub's switches alone. A stored switch whose value
  is neither on nor off counts as none.
- `toggles`: {key: `on`|`off`} of the hub's switches only, what `ownersettings.read` takes.

A switch is the entry's effective `autostart` (`ownersettings.apply`) for every reader of it: the
restart job (docs/launcher.md "Hub restart") and the PM watcher's session list. `ownersettings.read` (the `toggles` above) is
unchanged.

### Coordinators
The page's Settings section also shows the coordinators running now and starts one per repo
(`kitlib.hubsite.apicoords`). Nothing is stored for it.

`GET /api/v1/coordinators` (anyone) answers {repos, accounts, running, queued, last_start}: `repos`
[{repo, key, problem}] as the settings rows tell them; `accounts` [{n, signed_in}] of the launcher's
accounts (`accounts_error` when they cannot be read); `running` [{repo, key, session, account, since,
by}] of each agent entry with a live session of its stem (`kitlib.launcher.lookup.running_coordinators`:
`since` the earliest creation time, epoch seconds, of the stem's live processes; `running_error` when
the process listing fails or times out); `queued` the repos whose start waits on the restart job, and
`last_start` {repo: {account, at, code, lines}} of each repo's last start from here; `lines` are
launch.py's own output, whole for the local owner only (Request.full), each absolute path cut to
`.../<its last part>` for any other caller, as a finding's are.

`POST /api/v1/coordinators/start` (the owner's, on this machine or through the tunnel) takes {repo,
account}: `repo` a repo listed with a key, `account` `auto` or one of the launcher's accounts, compared
as text (a number is taken as its text). The key is the repo's coordinator's, never the caller's. It
queues `launch.py start --session <key> --account <N>` on the hub's restart job, which runs it at once
(docs/launcher.md "Hub restart", owner starts), and answers {queued, key, account}; the outcome shows
in `last_start`. As for the owner's other writes the route's role alone decides: through the tunnel
only the Access-verified owner is the owner (docs/hub-remote-access.md "The strong owner"). An agent is
`forbidden` on every listener; a repo not listed or with a `problem`, or an account not listed, is `invalid` naming the
field; a hub with no restart job (no launcher state_dir) is `unavailable`. The hub never deletes a
sessions.json entry.

## Demo reviewers
The people the demo listener lets in (docs/hub-serving.md "The demo listener"), kept by the owner on
the page's Demo reviewers section (`kitlib.hubsite.apidemo` over `kitlib.hubsite.reviewers`). They are
not in the store: the roster is `demo-reviewers.json` in the hub token folder, machine-local and never
synced, read once at start and written whole on each change. Each row is {name, email, projects}:
`name` the pseudonym the hub drew (`reviewer-` and six random base32 letters, chosen by nobody), which
is all an agent, a log or the demo ever shows; `email` compared as the Access gate compares it;
`projects` the project names that reviewer may see, named as the demo artifact store names a project
(lower-case letters, digits and `-`). At most 200 reviewers and 50 projects each. The demo's page
lists only those projects, and a download of any other is the same 404 as a name that does not
exist; a projects change holds from the reviewer's next request.

Every route is the owner's alone (on this machine or through the tunnel); an agent is `forbidden` and
learns nothing of the roster, and no MCP tool or hub.py verb reaches it. A hub started with no roster
answers `unavailable`.

- `GET /api/v1/demo/reviewers` answers {reviewers: [{name, email, projects}]}, sorted by name.
- `POST /api/v1/demo/reviewers` takes {email, projects} and answers {name}. An email with no `@` or
  a bad project name is `invalid` naming the field; an email already listed, or a full roster, is
  `conflict`.
- `POST /api/v1/demo/reviewers/<name>/projects` takes {projects}, the whole new list, and answers
  {name}; a name not listed is `not_found`.
- `POST /api/v1/demo/reviewers/<name>/delete` takes {} and answers {name}. The demo refuses that
  reviewer's next request, a token Cloudflare still honours included.

An add or a projects change is written before it takes effect: a failed write is `store` and changes
nothing. A removal takes effect first: a failed write is `store` saying the removal lasts only until
the hub restarts.

## finding_marks/<fingerprint>
The owner's mark on one maintenance-lint finding (docs/maint-lint.md), so it stops showing: {status, repo,
check, target, text, note?, marked_at, via}. status is `dismissed`, `passed_on` or `done`
(`kitlib.hubvalidate.STATUSES`); repo, check, target and text are copied from the finding when it is
marked. `GET /api/v1/findings` (anyone) lists the lint's last findings, every repo
(`kitlib.hubsite.derived.findings` over `<pm_data>/maint-lint/<repo>/result.json`), filtered by `repo`,
less every marked one, with `runs`: each repo's last run as {repo, started, ledger, skipped}, ledger its
whole-number counts `stale_cites`, `conflict_pairs` and `overrides` or null, skipped the skip marker's
{reason, at} only when `at` is later than `started` and both parse, else null (`_lint_runs`; from the
server's `lint_runs` view, always there: an empty list when there is no lint folder). `POST
/api/v1/finding_marks` (owner) takes {fingerprint, status, note?, if_version?}; a fingerprint the lint
does not show is `not_found`, and marking again takes the mark's `if_version`, as for a schedule. `POST
/api/v1/finding_marks/{fingerprint}/delete` (owner) takes the mark back; `GET /api/v1/finding_marks`
(anyone) lists the marks. Only the local owner sees a target or fix whole: any other caller, the
tunnel included, gets each absolute path cut to `.../<its last part>`. An agent is refused `forbidden` on each write (`kitlib.hubsite.api` "Findings").

## Attachments
A question, a to-do or a file approval may carry files the owner opens on its card, locally and through
the tunnel: `hub.py questions add`, `todos add` and `approvals add` take a repeatable `--attach <file>`
(`kitlib.hubsite.cli.common.attach`). The MCP add tools take none. The rules are
`kitlib.hubvalidate.attachcheck`, checked by the CLI before it sends anything and by the hub again:
- types: an image (png, jpg, jpeg, gif, webp), a pdf, or a text (txt, md, log, json, csv, diff, patch,
  yaml, yml); SVG and every other type are refused, as an SVG can carry script;
- at most 8 MiB an image or a PDF, 1 MiB a text, and 8 files an item;
- a name is a base name of 1 to 128 printable characters, with no separator, colon or leading dot.

The files (`kitlib.hubsite.attachments`):
- Upload: `POST /api/v1/attachments?name=<file name>` with the owner's or an agent's token, on the
  local listener only, the raw bytes as `application/octet-stream`. The hub checks the type by the
  file's signature (a text: UTF-8 with no NUL) and answers `{ok, id, bytes, type}`. The id is the
  blob's name, `<sha256>.<ext>`, so a file uploaded twice is one blob. A refusal is `invalid` with
  its field (`name`, `size`, `type`, `body`), or `store` when the disk refuses.
- The item: its add takes `attachments`, `[{name, id}]`, and stores `[{name, id, type, bytes}]`. A
  missing blob, a bad name, more than 8 and a name whose type is not the id's are refused `invalid`,
  field `attachments`. An op approval takes none.
- Read: `GET /api/v1/attachments?id=<id>` with the owner's or an agent's token (the page's
  session), on the local and tunnel listeners. It is served as its type, an image as itself and a
  text as `text/plain`, under `Content-Security-Policy: default-src 'none'; sandbox`. A PDF is served
  as a download (`Content-Disposition: attachment`), never shown in the hub's origin. An unknown id
  and a missing file are one `not_found`.
- Where: `<store root>/_attachments/`, with a `.gitignore` of `*`. The git sync skips it (items are
  synced, files are not), so a hub that has the item but not the file shows the name with "not on
  this machine" (docs/modules/hub-design.md "State").
- Removal: withdrawing the item removes each blob no other item names, once it is more than 24 hours
  old. Each upload also sweeps the blobs and temp files that are more than 24 hours old and that no
  item names. A younger blob is left for a later sweep, so a blob another add is uploading is never
  taken. A removal that fails, or a store it cannot read, never fails the withdrawal or the upload:
  the file waits for the next sweep. An answered or done item keeps its files.

The card (`hub-cards.js` `attachBlock`) shows an image fitted to the card (a click opens it full size),
a text as a collapsed block fetched when opened, and a PDF as a download link. An add whose title or
text (a question's context and options, a to-do's detail, an approval's reason) names an existing
absolute path on this machine that no attachment of the same base name carries gets a
`local-file-unattached` warning naming `--attach`. UNC paths and paths inside a URL are never
checked.
