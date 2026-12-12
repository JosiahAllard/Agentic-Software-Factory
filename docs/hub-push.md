# Action Hub: push notifications and store upkeep

### Push notifications

When the owner answers a question or marks a to-do done, the server tells the session that asked, so
it does not have to be waiting, or, when that session is not running, a live stand-in that takes
it up: its `by` coordinator, else its repository's live coordinator ("Who hears")
(`kitlib/hubsite/push.py` docstring is the source). It is not the
store's git push (the `push` setting).

- Who runs it: `hub.py serve` on the live store asks the host adapter for its delivery (`push(settings)`;
  on Claude Code `hosts/claude/adapter/peer.py` `HubPush`) and the launcher's `state_dir` (`tools/hub.py`
  `_push_delivery`). One `PushWorker` thread per server (`kitlib/hubsite/serve.py` `build`) then watches
  the store's events. A scratch store (`serve --store`), a host with no delivery or an unset
  `launcher.state_dir` serves without it, with one note line: `push notifications off: <why>`. A worker
  that fails to start leaves the server serving (`push notifications did not start: ...`).
- What fires: a question answered (or answered again; `answered`: not bound to a record, its filing
  failed, or filed with no `filed_as`), a bound question's answer filed into its record (`filed`, nothing
  while the filing is under way), a bound question the hub closed because its record ended (`ended`, once, below), an answer already given made a standing rule (`standing`, to its asker:
  docs/hub-questions.md "A standing rule"), a to-do done (or done again), a done to-do reopened, a story
  the owner submitted (`submitted`, to the coordinator of the repository it names), a skill edit the owner submitted
  (`submitted`), an approval the owner approved or denied (`decided`), a file approval the hub applied, committed on its branch (`applied`, in place of `decided` when the approve applied it), an approved one the hub tried and could not apply, once per try (`unapplied`, its `apply.at`; docs/hub-approvals.md "Applying"), and an approval still approved and not
  consumed 4 hours before it expires (`expiring`, `push.EXPIRING_LEAD_S` before `approvals.expires_at`:
  30 days after the decision for a file approval, 24 hours for an op one), the one reminder. A phase
  that goes back from `expiring` to `decided` (an approval whose life grew, at a deploy) fires nothing. Each item has a fingerprint (a question's phase, `answer.at`, a digest of the
  answer and, once a standing rule, `standing.at`; a to-do's status and `done_at`; a story's status and
  `submitted_at`, and a skill edit's too; an approval's status, `decided_at` and phase, `decided`
  then `expiring`, read at the worker's clock each round, and once there is one its `commit` and its failed `apply.at`), and only a changed fingerprint fires, so
  `pm_ack` alone never does. An approval's phase ending (consumed, expired, a denial's 24 hours past)
  drops what was still owed and sends nothing.
- Who hears: the item's `from` alone. An item with none, or the owner's own, is pushed to nobody: it
  stays on the owner's hub until it is handled. The item waits for its key (owner, 2026-12-02), but
  the push of an answer (`answered`), an ended record (`ended`) or a done mark (`done`) whose creator is not running goes once
  to a stand-in: the coordinator that starts the creator (its sessions.json `by`, `Api.starter`),
  else the first live coordinator of the record's repository, then of the item's repo (`push.py`
  `_live_session`: `Api.named_keys`, then `Api.coordinator_keys`, then the name), with the entry's
  `coordinator` flag (Q-2659, owner, 2026-12-11, replacing Q-2626's "for information"). The
  stand-in takes it up: its text opens "You stand in for <from>, which is not running: this is
  yours to take up.", then the event's own sentence and its step (a filed or unbound answer: start
  <from>, or act on it yourself and tell <from> what you did when you start it; a filing the hub
  tries again: nothing to do yet, the `filed` push follows; a final filing failure: start <from>
  to handle it, or act on it yourself, only <from> marks it done `--unfiled`; an ended question:
  tell <from> when you start it and replan what waited on it; a done to-do: verify each step,
  then start <from> or take up the follow-on yourself), and ends "Never ack it, pick it up or mark
  it done: it stays <from>'s (hub view <id>)." It never says `todo ack`, `questions done` or
  `pending --for`: the item stays its creator's, and auto-done still waits for the creator's own
  read. With nobody live it goes to its creator all the same. Liveness is read once, when the
  push fires: a creator that starts after its stand-in was told reads the item at its start
  (`pending --for`); nothing re-checks. An answer whose filing failed (`filing` set, the
  `answered` event again) goes to its asker even when the asker picked the answer up while it
  was being filed (then once), naming "not filed into <repo>:<id> (<code>)": a final code
  (`api.FINAL_FILING`) says `questions done <id> --unfiled "<why>" --why "<what you did>" --from <key>
  --if-version N` (or log it `--unfiled`); any other says the hub files it again. A stand-in is
  only ever a coordinator key (never a repo name tried as it is, nor a sibling extra session), and
  its items past MAX_ITEMS are named by id ("+N more you stand in for (not running), each yours
  to take up: hub view ..."), never `pending --for` it. A repository's coordinator session is an
  agent entry of sessions.json with no `by` (`Api.coordinators`, the rule of
  `kitlib.launcher.state.repo_coordinators`): an extra session is never one. For an approval, its
  repository's coordinator (docs/hub-pm.md "Who handles a pending item"): the first live key of
  `Api.coordinator_keys` (the repository's name, then its coordinator sessions, as the kit's `kit`),
  with none live its first coordinator session, else the name (`push.py` `_coordinator`); for a story,
  the coordinator of the configured repository it names, or the kit's for the PM folder's name
  (`Api.named_keys`, the rule `pending --for` keeps too; the same walk: `push.py` `_coordinator_named`; a story naming none is pushed to nobody); for a skill
  edit, the kit's coordinator (`Api.kit_session_key`). A launcher key is resolved through
  sessions.json: its recorded `name`, else, when no live session has that name, a live session of the
  entry's own stem (`<stem>-a<N>[-r<k>]`, `kitlib.launcher.lookup` `of_stem`; the newest if several,
  logged `ambiguous`), so a successor sessions.json never recorded still hears. An outbox entry an
  older hub wrote for the key `pm` is retried under that stored key, as any other, until it gives up
  ("How it is sent on Claude Code" says how that key resolves).
- **Filed answers** (`filed`): who hears depends on what the filing did to the record, the question's
  `filed_as` (docs/hub-questions.md "Filing the answer"):
  - `pulled` (someone is working on the record): its asker alone, until it picks it up.
  - `freed` (the record was parked or blocked and is now open) and `held` (the record still waits on
    more): one recipient, by who is live (the delivery's `resolve`; a delivery with no `resolve` counts
    as none live, and a key whose `resolve` raises as not live, logged; `push.py` `_live_session`): the
    asker while it is live, until it picks it up; else its `by` coordinator (`Api.starter`), then the
    coordinator of the record's repository or of the question's repo (each through the coordinator
    keys an approval's push uses, `Api.coordinator_keys`, then as it is) while one is live, sent once
    to take up ("Who hears"); else the asker all the same (it also reads it at
    its next start). Until 2026-10-27 `held` went to nobody and `freed` only to the PM (a role since retired), on the
    assumption that a live session would find the answer by itself; live coordinators did not, and owner
    answers sat unread (KIT-HUB-FILED-ANSWER-NO-PUSH).

  The phase a question goes through while it is being filed is skipped: a filed answer is judged against
  the question as it was before the answer (a first answer or a re-answer). An answer that is a standing
  rule also goes to its asker, whatever its `filed_as`, and a standing rule made of an answer already pushed
  adds the asker to the push still owed for it (`push.py` `_fire_filed`). A question with no asker (an
  older hub's, stored with no `from`) is pushed to nobody.
- What it says: a fixed header, `[hub push] <kind> <id> <status> repo:<repo> from:<from>
  route:<recipient> attempt:<k>`, and one line of what to do; never a title or an answer, since
  the session takes the message as a prompt. The one exception is the owner's note on a done to-do: one
  further line, framed as data, whitespace-collapsed, JSON-quoted and cut at 400 characters. A to-do's line is `A done mark is not proof: verify each
  step on disk, then: hub todo ack <id>`: the owner marks a to-do done even when a step inside it failed.
  A filed answer's line names the record (`<repo>:<id>`) and what to do: pick it up (`pulled`, the
  asker), and, for a standing rule, log it in the rulebook of the record's repository (skill
  ledger-ops), then `hub questions log <id> --if-version N`, which acknowledges it. A `freed` or `held` line says
  first what the filing did: `frees record <repo>:<id>` (open to take up), or `does not free record
  <repo>:<id>: the record stays as it was (still parked or blocked if it was), so do not take it up as
  freed`; then read it (`hub pending --for <asker>`, which acknowledges it), or, to a stand-in, the
  step to take it up and `hub view <id>` ("Who hears").
- **An ended record** (`ended`): the hub's refile job (docs/hub-questions.md "A question bound to a
  record") closes an open bound question whose record is completed (closed, retired or deleted): status
  `done`, `done_by` `hub-ended`. Its asker is told once, naming the record and how it ended (`Record
  <repo>:<id> ended (closed) with this question still open: ... no answer is coming. Stop waiting on
  it: hub view <id>`), or, when the asker is not running, its stand-in (its `by` coordinator, else
  the first live coordinator of the record's repository or the question's repo: `push.py`
  `_live_session`, "Who hears"), which tells the asker when it starts it and replans what waited
  on it; with nobody live it goes to the asker all the same. Only a written try acknowledges
  it. This push is the only way the asker learns of it: a done question is not pending, so it is not
  read at the asker's next start. An undelivered one is retried on the usual schedule until it gives up
  (24 hours); `hub view <id>` shows the question after that. An answer the owner gave before the hub
  saw the record end is not touched: it fails to file (`not_found`) and goes as an `answered` push
  naming the failure.
- Until when: each recipient is sent each item until it is acknowledged. The asking session acknowledges
  by picking the item up (`pending --for` or `wait --pending --for` hands it over), or by `todos ack`,
  `questions log` or `questions done`; once the asker of a filed answer has it (its pick-up, or its
  once push written), the worker marks the question done (docs/hub-questions.md "Done by the hub"); for
  a filed answer's push to a record's coordinator, by the first written try; for a standing rule, only by logging it (a standing rule is never
  marked done); for a story, any change of its status (`stories set`), for a skill edit, any change
  of its status (`skill-edit done` or `fail`, the owner's withdraw). An approval's push is sent once to each: the first written try acknowledges it.
  An item withdrawn, reopened or answered again replaces or ends its push. A session that picked up a
  first answer or done mark before the worker saw it is not sent it. A question's phase is
  `push.question_phase`: an answer to a bound question that is neither filed nor failed is `filing` and
  fires nothing, a filed one with a `filed_as` is `filed`, and one filed with no `filed_as` (its record
  could not be read) counts as `answered`: it fires one `answered` push, with `filed` in its header, and
  its asker is sent it until it picks it up, logs it or marks it done. An answer whose filing failed
  (`filing` set) is `answered` too. One message lists at most 20 items (`push.MAX_ITEMS`) and a `+N more`
  line; the rest wait for the next slot. Retries come 2, 5, 15, 30 and 60 minutes after a try, then
  hourly, and stop a day after the first try with one `gave-up` line (`push.SCHEDULE_S`,
  `push.GIVE_UP_S`). A write whose end is unknown waits for the next slot like any other outcome.
- How it is sent on Claude Code: one message is two JSON lines written once to the live session's peer
  pipe (an auth frame with that session's peer token, then a user frame wrapped as a cross-session
  message in prompting mode), by a hidden helper in a kill-on-close job
  (`hosts/claude/adapter/peer_worker.py`), so a blocked write never blocks the server. The pipe, pid and
  creation time come from the session's registry record at send time (docs/launcher.md "Pipe
  addresses"); only a record whose pid still runs with that creation time counts, because `launch.py
  stop` leaves records behind. The token is read from the key file beside the record only when sending,
  checked against the record's creation time, and never logged or stored. The hub listens nowhere, so the
  message names no sender (no `from`) and the session has no address to reply to; a made-up one failed
  the session's reply with ENOENT on Linux. A push with no `from` is taken and answered in the session,
  live on Windows and on Linux (the Linux run on Claude Code 2.1.339).
  The hub publishes no registry record of its own and gets no
  receipt: `written` means the bytes reached the pipe, not that the session read them. Two live sessions of one name: the one `pipes.json` names, else the newest, logged
  `ambiguous`. The key `pm` (an older hub's outbox entry) is no key of its own: it resolves as any
  other name (`peer.py` `HubPush.resolve`), and with no live session of that name the push is
  `no-live-session`. Whether a desktop session wakes on a push is unproven; a session also reads `pending
  --for <key>` at each start, which catches what a push missed.
- The session watch: every `push.WATCHER_POLL_S` (30 s) the worker's thread reads the health block of
  the `session-watch` job, the one session watcher (docs/session-watch.md), through `Api.jobs_seen`.
  The job is `up` while that block has fewer than 3 failures in a row and a success (`ok_at`) at most
  300 s old (`kitlib.pmwatch.session_job_healthy`), `down` while it has a block that is not, and `none`
  with no block (no such job, or a reader that raises). Nothing is pushed for it: the state is the
  snapshot's and health's `watcher` (Status, below), and the job's own health block shows its error
  and note.
- Timed jobs: each job is a module of `kitlib/hubjobs` with `make(sources)`, found there by
  `kitlib.hubjobs.makers` (pkgutil; a module named `_...` is a helper, not a job) and run by
  `kitlib.hubsite.jobs`; adding one needs no edit to a shared file (the `kitlib.hubjobs` docstring
  says how). The server never imports them: `tools/hub.py serve` builds its Sources with
  `kitlib.hubjobs.machine_sources`, which hands the makers to `servesources.machine_sources(jobs=)`. The
  machine's server runs them all, a scratch store (`--store`) none; one whose module
  will not import or whose `make` raises is a start-up note and the hub serves without it. The plugin
  refresh is one (docs/plugin-source.md "Hub refresh"), and the machine check (`machine-check`,
  "Machine check" below), whose note starts with `ok` exactly when it found nothing. The server adds one job of its own, `refile`
  (`kitlib.hubsite.refile`, every 30 s, made by `serve.build` before the makers' jobs whenever the hub has a
  backlog view), which files bound answers and parks bound asks again (docs/hub-questions.md
  "Filing the answer"). At a job's third failure in a row the job raises
  `failing`, and `recovered` at its next success (`job_event`): pushed to nobody, its health block
  shows them. `usage-crossover`, `coord-restart` and `fill-watch` list processes with a 15 s timeout
  (`coord_restart.PROC_TIMEOUT_S`; the session start keeps 4 s); a listing that still times out is a `Skip`
  (no failure counted, no push; the next run lists again). `usage-crossover` lists before it writes anything;
  `coord-restart`'s boot step (`launch.py after-reboot`, its boot record) runs first and is reported in the Skip note. A job may raise a word of its own with `ctx.event(word, detail=None)`;
  a detail is one more header field, cut to the header alphabet like every field (a sha or a count,
  never prose). Only the repository events in `push.JOB_EACH` are pushed (`unblocked`,
  `promote-red`, `promote-revert`, `promote-machine-red`, and session-watch's
  `bgfail`, `overrun`, `idle`, `stopped`), each owed once per
  detail, so two records unblocked in one round are two pushes: `[hub push] job <name> <word>
  detail:<detail> route:<key> attempt:<k>`, to the coordinator of the configured repository the
  detail's first field names (`push.py` `_job_to`: `Api.named_keys`, so never an extra session;
  the `_coordinator_named` walk, or the first live key for a `LIVE_ONLY` word). `idle` and
  `stopped` (`<repo>:<session>`) go to a live coordinator only (`push.LIVE_ONLY`): with none live, or a
  host with no key-resolving `resolve`, they are dropped at once, logged, not retried. Every
  other word, and one whose repository has no coordinator, is pushed to nobody: the job's health block
  shows it. `unblock-conditions` (`kitlib/hubjobs/unblock_conditions.py`, every 300 s) reads
  each `launcher.repos` repository's store with no fetch and, on each blocked record, each `until`
  line it may act on (docs/backlog.md "block --until"); a met condition clears that one member in one
  store commit under `Session: hub-condition` (`recordwrite.condition_met`, which re-reads the record
  and writes nothing when the line is gone) and pushes `unblocked` with detail `<repo>:<ID>`. An `owner`
  hold keeps one line per ask: a met line of several drops only that line, with no push (the note says
  `line met, still held: <repo>:<ID>`), and the last one clears the member. An `approval:A-n decided`
  line is met once the approval is approved, denied or consumed (`conditions.DECIDED`). A to-do,
  question or approval line whose ask will never be met ends the same way, with the reason
  `<why>: <condition>` (`unblock_conditions.ask_gone`): an approval that expired undecided, or an ask
  deleted from the hub store whose id the store's counter has reached (a store that never gave the id
  cannot tell); the record comes back into `next`, and an owner hold still needed is asked again. A
  to-do, question or approval is read from its hub store document on disk, a record from the named
  repository's store, a plugin folder under `pluginsource` `export_dir`. Free text, a member the
  record is not blocked on, an `owner` member on anything but a to-do, a question or an approval
  (`conditions.OWNER_KINDS`), a condition
  holding a machine path, a path that is not on a local drive after its `%VAR%` is filled (on Linux, not absolute or
  starting with `//`; a UNC path, a `..` part; never probed), and a condition that cannot be read are never acted on; a
  record counts as closed only when a commit removed it. Nothing met is a skip, and a store that
  cannot be read or a refused write is a failure once the pass has done the rest; a write whose
  commit landed with the index left stale (`IndexStale`) is an unblock, pushed and counted. A stopped coordinator learns of the
  opened record from `coord-restart`'s backlog wake. That wake reads the offer
  with session liveness as `backlog.py next` does (`coord_restart.session_liveness`, from the run's own
  sessions.json and process listing), so another session's record whose session is not running holds
  back nothing it offers.
  `demo-feedback` (`kitlib/hubjobs/demo_feedback.py`, every 300 s; made only when the hub serves a
  demo artifact store) reads each project of the store and its feedback with each entry's triage
  mark (docs/hub-mcp.md "Demo versions"), through `Sources.demo_untriaged`, which the server binds
  to `kitlib.demosite.triage.counts` on the store it opened: hubjobs never imports demosite. A project with an entry not yet marked raises one word
  `demo-feedback`, detail `<repo>:<entry count>:<project>` (the count before the project: the
  push header cuts a detail at 64 characters and writes `_` for a character outside its alphabet,
  so a long project name is what it loses, and `demo_versions` names it), `repo` the configured name of the
  repository whose origin is the project's manifest repo (the Api's own repo_name): in `JOB_EACH`,
  so it goes to that repository's coordinator, and its text gives the triage steps (a bug fixed
  without asking, a feature or gameplay change asked of the owner with no record until the
  answer, one page per version quoting each entry only by its `html`, one inbox post naming the
  page, every entry marked). A detail is raised once per job object, kept in memory only: a
  restart raises each still-untriaged project once more, and a new entry (a new count) raises
  again; a push not delivered by `push.GIVE_UP_S` is dropped and logged like any job push, and
  comes back only with a new entry or a restart. A project whose repository no configured name
  has is a note, never raised; a project whose versions' kinds are all switched off drops out of
  `Store.projects()`, so it is never pushed; a feedback file it cannot read is a failure when
  nothing was raised.
  `fill-watch` (`kitlib/hubjobs/fill_watch.py`, every 300 s, docs/hub-fill.md) sends a live coordinator
  with a free slot and startable work one `[hub push] fill: N free, M startable: <ids>` message, once per change,
  that says to pull and dispatch unless a fill hold stops new work or it is checkpointing or standing down,
  and names the auto-pull stand-down when one holds; what it told is kept in `fill-watch.json`.
  Twenty minutes into an episode with no stand-down the hub pulls up to the free count itself, each record
  on its own new worktree under Session `hub-fill`, and tells the coordinator what it pulled.
  A fill hold (`launch.py fill-hold`) or the usage stand-down (every account at its week limit) sends nothing:
  no nudge, no waits notice, no pull (docs/hub-fill.md "Fill hold and usage").
  `staging-promote` (`kitlib/hubjobs/staging_promote.py`, every 600 s; docs/modules/staging-design.md
  "The trigger") looks at each `launcher.repos` repository with staging on, with no fetch, and runs no
  gate itself: when a promotion is due, or a run left an attempt unfinished, it starts one detached
  `tools/promote.py -C <repo>`; a promotion run holding the promote lock is a skip. Each attempt that
  ended red, refused, diverged, failed or error raises one word `promote-<end>`, detail
  `<repo>:<sha10>` (pushed to nobody unless it is in `JOB_EACH`); `promote-red`: in `JOB_EACH`,
  owed once per detail, its text tells that repository's coordinator to inspect and fix first, then mark the fix (`promote.py --fixed <sha>`), and names
  `promote.py --hunt` after one failed fix or for a suspected flake; it holds for a red that
  already hunted as well. A red whose culprit hunt prepared a local revert branch is pushed as
  `promote-revert` instead, detail `<repo>:<landing sha10>`: in `JOB_EACH`, so each prepared revert
  is its own item, and its text tells that coordinator to review and land the branch. A red the machine window ended (the attempt's `machine`) is pushed as `promote-machine-red`
  instead, detail `<repo>:<sha10>`: in `JOB_EACH`, its text says to fix the machine or tool, not
  the tree (`--fixed` and `--hunt` refuse it), names `promote.py --status` for the reasons, and
  says a new staging tip clears it. A hand-run `promote.py --hunt` on a red already pushed posts no item, a culprit found
  included (docs/modules/staging-design.md "Culprit and revert").
  `session-watch` (`kitlib/hubjobs/session_watch.py`, docs/session-watch.md) runs the
  session checks every 60 s, first at 30 s. An `idle` or `stopped` of a session that is not a coordinator and names a repo, and a
  `bgfail` or `overrun` whose alert names its repo, are one event each, `<repo>:<session or run id>`, pushed to that repo's coordinator
  (above); any other event is at most one a run, pushed to nobody: its kind (`limit`, `usage`, `reset`, `locknotice`, `remote`, `error`)
  with its subject (run or notice id, check) as the detail, `usage` and `reset` with
  `<account>:<window>:<percentage now>` (`2:seven_day:96`), several as `events` with their count. The event lines are free text, so they go in its health `note` (the last 20, with
  times).
  `usage-crossover` (`kitlib/hubjobs/usage_crossover.py`, every 300 s, first at 60 s, before
  `coord-restart`'s first run) moves a session to another account as its account nears the weekly
  limit, and a launched consultant or deep-worker with no sessions.json entry through hand-off files
  (docs/launcher.md "Usage crossover"); `unmanaged`'s detail is `<name>:<reason>`. It is on `notify` until the owner sets
  the mode in the hub's Settings, or `launcher.usage_crossover` (the hub's wins; docs/hub-records.md "settings/<setting>"). Its words, pushed to nobody (its health shows them): `crossing`, `would-cross`,
  `crossed`, `cross-cleared`, `cross-failed`, `stalled`, `no-ready`, `no-checkin`, `no-room`,
  `unmanaged`. It reads the hub's own hand-off records through `Sources.handoffs`, which
  `serve.build` sets to the newest of each session. A `no-room` detail may end in `:signin:aN`
  (accounts left out for a sign-in) and `:login:aN` (a login crossing: that account's login ends
  soon). An account whose login ended or ends within 3 days, or that a `no-checkin` marked, gets one
  urgent hub to-do with its login command (`hub.py todos add --command`, from `usage-crossover`).
  `linux-vm-sweep` (`kitlib/hubjobs/linux_vm_sweep.py`, every 900 s, Windows only;
  docs/linux-support-plan.md "Running tests on the reference VM") runs `linux_vm.py sweep`, at most
  360 s: it stops the reference VM when a run that died left it on (the kit started it, no run
  holds it). A stop is a success with its line as the note; nothing to do or a busy VM lock is a
  skip; a failed Hyper-V call or queue read is a failure. It raises no words.
  `plugin-refresh` (`kitlib.hubsite.plugin_job`, docs/plugin-source.md "Hub refresh") raises
  `behind`, pushed to nobody, once for each kit main when the export is not at it and the job
  will not refresh it: detail `<main sha12>:<why>`, `why` one of `no-export` (no export yet) and
  `unmigrated` (an account folder not migrated), both fixed by `plugin_refresh.py --migrate --apply`,
  and `behind` (`plugin.auto_refresh` off), fixed by `plugin_refresh.py --apply`. Health's
  `jobs.plugin-refresh.note` gives the command for each in full.
  `hub stale-code` is not a timed job: it is the server's own event (`serve.Hub._tell_pm`, job name
  `hub`, pushed to nobody) when it will not restart itself onto the hub code now on disk.
  That is the first definite outcome of `kitlib.hubsite.selfrestart`: NOT_HERE, CHECK_FAILED,
  LAUNCH_FAILED or NOT_RESTARTED, or a self-restart look that raised (docs/hub-serving.md "Stale
  code"). It comes once per process, with no detail; the page's stale banner carries the owner's
  restart step (`kitlib.hubclient.codestale`).
- Files, in `launcher.state_dir`: `push-outbox.json` (what is still to send, rewritten after each round
  that changed it, as a temp file fsynced before its rename, so a server ended without a clean close
  loses at most that round and a crash never leaves NUL bytes; read again at start: an entry whose
  item changed while the server was down fires afresh, one whose item is gone is dropped; a file that
  is not a JSON object is moved to `launcher.state_dir/_corrupt/` (`kitlib.fs.quarantine.read_json`)
  and the worker starts empty, its status's `set_aside` naming where it went; a file that cannot be
  read or moved is left as it is and never written over while that worker runs, which then saves no
  outbox at all, `set_aside` reading `not moved: <why>; outbox not saved`) and `push-undelivered.jsonl` (one line per try not written, per `ambiguous` pick and per
  give-up, a job push as kind `job`, id its name;
  never a token or any item text; rotated
  once to `.1` past 1 MiB, `push.LOG_MAX`).
- Status: `GET /api/v1/snapshot` carries `push`, null when the server runs no worker, else
  `PushWorker.status()`: `state` (`down` until the worker's start has finished or once its thread has
  ended; else `up`), `undelivered` (outbox items some recipient has not yet had a written try of)
  and `set_aside` (null, or what the worker's start did with an outbox it could not use: the path it
  was moved to, or `not moved: <why>; outbox not saved`, `not read: ...` when it could not be read;
  it holds until the server restarts; see Files).
  A session that has ended (`no-live-session`, routine) counts in `undelivered` but never makes
  delivery `down`. An item given up
  appears only in `push-undelivered.jsonl`. A retry's outcome shows at the next change or wait timeout,
  not at once. The snapshot and `GET /api/v1/health` also carry `watcher`: null with no worker, else
  `PushWorker.watcher_status()`, `{"state": "up"|"down"|"none", "age": <seconds or null>}` at the
  worker's latest read (a status that raises is `down` with a null age); the tunnel's health leaves it
  out (docs/hub-serving.md "Serving it"). GET health (local) also carries `jobs`: null with no job, else `{<name>: {every_s,
  runs, failures, running, last_at, ok_at, note, error}}`, which `hub.py status` prints as its `jobs:`
  line. `GET /api/v1/health` also carries `push`, the snapshot's value from
  `Api.push_seen`: null with no worker, else `{"state", "undelivered", "set_aside"}`.
- Stopping: `Hub.close` tells the worker to begin no further send before the store closes and joins it
  after, for at least `push.STOP_S` (15 s), longer than a host's delivery can take (Claude:
  `peer.WRITE_TIMEOUT_S` plus the helper's reap and pump joins), so the last outbox write is not cut off.
- Known limits:
  - An answer made in the moments before the server closes that the worker had not yet seen is not pushed
    after a restart: the outbox holds only what the worker saw. Its asker's `pending --for <key>` at its
    next start still shows it.
  - An approval's 20-hour reminder (`expiring`) is not sent when the server is down across the 20-hour
    mark after its `decided` push was delivered. The approval stays pending for its coordinator until it is consumed or expires.
  - A filed answer's live check is read once, when the filing is seen: an asker that ends after it is
    still tried (and reads it at its next start), and a coordinator started after it is not told.
  - A job event that is not a repository event (session watch, usage crossover, plugin refresh, stale
    code, `failing`) reaches no session: only health and the page show it.

Tests: tests/hubsite/test_push.py, tests/host/test_claude_peer.py, tests/launcher/test_pipes.py,
tests/hubsite/test_page.py (the note beside a to-do's note box).

### Machine check

The timed job `machine-check` (`kitlib/hubjobs/machine_check.py`, every 900 s) checks this
machine's set-up, read only, and says what it found in its health block's `note` (GET /health
`jobs`; `hub status` shows it cut to `JOB_NOTE_MAX`). The hub runs these checks for every session kind, and
the coordinator start shows the note when it is not `ok`. Each run reads the
machine config of the hub's home.

- The note starts with `ok` exactly when every check passed: `ok (<n> checks)`. Otherwise it is
  `<n> problem(s): <line>; <line>`, its first word the count, cut to 1500 characters (`NOTE_MAX`).
- The coordinator start reads it (`kitlib.coordinatorstart.parts` `machine_check`, one of its
  parallel parts): a note that does not start with `ok` is one line, `machine check (hub, GET
  /health): <note>`; an `ok` note, no note yet or no such job is no line; a hub that cannot be
  reached is the part's `could not read machine check: ...` line. The `ok` prefix is the whole
  contract between the two parts; a test on each side pins it (tests/hubjobs/test_machine_check.py,
  tests/coordinatorstart/test_parts.py `MachineCheckPartTest`).
- A problem is a finding, never a job failure, so it never counts toward `failing`. A check that
  raises is the problem line `could not check <name>: <Type>: <reason>`, its reason
  `kitlib.config.types.failure_text`, which drops a rejected config value (`, not '<value>'`).
- No push, no event, no state file.
- The hub's autostart task runs in the owner's desktop session (an interactive logon,
  `kitlib.hubsite.autostart`), so the foreground lock it reads is the owner's; its `TEMP` and `TMP`
  are a snapshot from the hub's start.

The checks, in order:

- `marketplace`: the pm-kit marketplace of each migrated account folder
  (`plugins/known_marketplaces.json` `installLocation`) and the machine's managed settings
  (`extraKnownMarketplaces` source path), against the plugin export
  (`kitlib.pluginsource.state.marketplace_mismatches`): one `pm-kit marketplace ... is <path>, not
  the export <root>` line per place that points elsewhere. A missing file or entry is no line; no
  export state is no line (plugin-refresh reports that, and a folder not migrated or behind:
  docs/plugin-source.md "Behind warnings").
- `plugin_enabled`: one line naming every account folder whose `settings.json` has no
  `enabledPlugins["pm-kit@pm-kit"]`, with `python "<kit>/tools/machine_setup.py" --apply`
  (docs/machine-setup.md "Default mode"). `false` is the owner's choice and is silent; a
  `settings.json` that is not a JSON object is its own `could not check the pm-kit plugin in
  <folder>` line. Each pack plugin the export's marketplace lists (`kitlib.pluginsource.refresh`
  `pack_ids`; docs/content.md "Packs") gets a `pm-kit pack plugin <id>: not enabled in ...` line
  of its own, naming the folders whose core is enabled but whose `settings.json` has no entry for
  the pack (`false` is again silent), with the same command.
- `agent_temp`: a line for each missing part of the agents' temp folder set-up
  (docs/machine-setup.md "Extras"): `AGENT_TEMP` unset (`kitlib.config.user.agent_temp_value`: this
  process, then the user environment), no `agent_temp_sweep` in the machine config, and the
  `agent-temp-sweep` task not registered (`kitlib.schedtask.read.task_registered`). A task query
  that fails any other way (access denied, the time limit, no `schtasks`) is `could not check the
  agent temp sweep task ...`, never "not registered".
- `cdrive`: one line, `on the C: drive: <item> (<path>; <hint>), ...`, naming each folder that
  resolves to the C: drive: `TEMP`, `TMP`, the pip, npm, nuget (packages and http cache), dotnet
  CLI, gradle and uv caches (each by its variable, else its default under `%LOCALAPPDATA%` or
  `%USERPROFILE%`; the dotnet CLI home only when set), and each account folder's transcripts (its
  `projects/` folder, resolved through links, so a junction to another drive is not a hit; hint
  "move the account folder"). It reads the hub process's environment only and runs no subprocess;
  a relative path or a default whose base variable is unset is skipped.
- `console_tasks`: one line for each action of a kit scheduled task whose program is a console
  program (`python.exe`, `py.exe`, `powershell.exe`, `pwsh.exe`, `cmd.exe`, `bash.exe`;
  `kitlib/hubjobs/_consoletasks.py` `CONSOLE`): such a task opens a window each time it runs, and
  its program should be `pythonw.exe` with the carrier `tools\no_window.py` (docs/daily-full.md
  "The schedule"). The actions come from `schtasks /Query /XML ONE`. A kit task is one with a name
  the kit registers (the launcher's sign-in task, `agent-temp-sweep`, a name ending
  `-worktree-sweep` or `-daily-full`) or an action with a word that is an absolute path inside a
  kit folder (`is_kit`, `kit_roots`: this kit, the live checkout an export runs for, and the folder
  that holds every export). A `pythonw.exe` program is never flagged. `schtasks` output is read as
  bytes: UTF-16 goes to the XML parser as is; single-byte text is read in the OEM code page, its
  declaration dropped unless it names a single-byte encoding (`xml_input`). Windows only.
- `foreground_lock`: one line while the live foreground lock timeout is not 0, with the command
  the owner runs in their own PowerShell window (docs/windows-token-leak.md "Keep it after every
  logon"). Windows only.
- `kit_currency`: one line when the kit checkout is not current (docs/pm-data-branch.md "The kit
  checkout"). Check only: no fetch and no merge.

Tests: tests/hubjobs/test_machine_check.py, tests/hubjobs/test_consoletasks.py.

### Store upkeep

Kit git calls through `kitlib.git.cmd` run with `maintenance.auto=false` and `gc.auto=0`
(`AUTO_MAINTENANCE_OFF`). Git for Windows runs the auto maintenance a commit or fetch starts in the
foreground, so it ran under the call's 30 s timeout, and a gc killed there left
`objects/maintenance.lock` behind. With that lock present git skips maintenance without a word,
and loose objects pile up. So the hub packs the store itself. The `store-upkeep` job
(`kitlib/hubjobs/store_upkeep.py`) runs every 24 h, first 15 min after the hub starts, on the git
common dir of the PM data worktree only:

1. It writes the commit graph with Bloom filters (`commit-graph write --reachable --changed-paths
   --split`), with no timeout.
2. It runs `gc` only when `count-objects -v` counts 6700 loose objects or more. That is git's own
   `gc.auto` default, not measured for this store. The command is `-c gc.writeCommitGraph=false -c
   gc.packRefs=false -c pack.threads=2 gc --quiet`, with no timeout. It runs in the job of a
   machine-lock slot (kind `build`, 2 cores, slug `store-upkeep`) that holds that common dir's
   landing resource, so no landing runs beside it: the gc ends with the slot, also when the hub
   ends. When the lock gives no slot within 10 min, or an owner or game hold is in place, the gc
   waits for the next pass.

Inside the same slot, before the gc, each pass deletes a `.pack` with no `.idx` that is more than a day old, not kept by a `.keep` and not named by a multi-pack-index, together with its `.rev`, `.mtimes` and `.bitmap`, and a delete refused because the file is in use is a note, retried next pass. An old `.idx`-less pack still there after the pass (one a `.keep` holds, a multi-pack-index names, or whose delete was refused) is a finding:
each pass names it in its health note. The pass raises `findings` (pushed to nobody) with their count as the detail
only when the count differs from the one last pushed, or when that push is a day old (`REPUSH_S`).
The last pushed state is kept in `store-upkeep-pushed.json` in the git common dir, so a hub restart
does not push it again, and an event the pass no longer finds is forgotten, so it pushes again when
it returns. The pushes are made at the end of the pass, after the commit-graph and gc steps, also
when a step failed or the pass was stopped.

A `maintenance.lock` more than 12 h old is the sign the fault came back. When no git process that
could hold it is alive (a git whose command line names `maintenance` or `gc`, or one whose command
line cannot be read and which is still listed a moment later), each pass names it in its note and
raises the job event `stale-lock` (detail `<hours>h`, pushed to nobody), once and then a day later
while the lock stays (the age changes every hour and is no change; the same state file holds it). It is never removed by the hub: moving it aside is a planned window's work. With such a git
alive the pass only names it in its note. When the processes cannot be listed, it still pushes.

A failed git step or another lock refusal is a job failure; the other step still runs.

