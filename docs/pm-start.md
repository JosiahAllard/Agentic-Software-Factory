# pm_start config (the retired PM checklist)

The PM role and its session-start checklist are gone (2026-12-08): the claude host has no `pm` start
part, so a session whose settings still run `boot/hook.py claude SessionStart pm` gets the hook
entry's soft failure (plain text, exit 0). What stays is the `pm_start` config key ("Config") and the
hook entry machine setup still writes ("Hook"). The checks that served every session moved:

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
  kit fetch and fast-forward (the lander fast-forwards local `main`), the shared worktree sweep
  task name line, and the PM-only checks (standing rules, hub, hand-off file, reminders due and
  coordinators not running): a coordinator restart is the hub's `coord-restart` job
  (docs/launcher.md "Hub restart").

## Config

The machine config (docs/kit-json.md "Machine config keys"), key `pm_start`. Its readers now: the
hub (`sessions_file`, `repos`, `repo_paths`; `kitlib.config.pm`, `kitlib.hubsite`,
`kitlib.hubbacklog`), the reminders job (`reminders_file`), the launcher, and the coordinator start
(`eng_review`).
`<home>`, `<data-repo>` and `<kit>` stand for absolute paths.

```json
{"pm_start": {
  "reminders_file": "<config-dir>/reminders.json",
  "sessions_file": "<launcher state_dir>/sessions.json",
  "eng_review": ["EX-API-*"]
}}
```

- `handoff_file`, `memory_dir` (retired): read by nothing since the PM checklist went; a config
  still setting them loads. The owner removes them.
- `reminders_file`: `[{"due": "YYYY-MM-DD", "text": "..."}]`. The hub server's reminders job
  (`kitlib.hubjobs.reminders`, every 300 s) reads the same file: its health note gives the due
  count and the first one's text, and it pushes one `due` job event when new reminders fall due (delivery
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
  `kitlib.hubbacklog` `repo_root`; default the data repo's sibling folder).

## Hook (settings.json)

Only in the settings file machine setup's `-PmSettings` names; the hook does not check which
session runs it, and since the PM start part went it only soft-fails (Known limit of the PM role's
removal: what machine setup writes into the owner's settings is the owner's call). It is not
in the plugin, which every session loads. Exec form, with `<pythonw>` the interpreter that
`boot/hook.py claude --settings-entry` prints (docs/guard-hooks.md "Go-live"), starts no shell. `pythonw` has no
console, so each program the checklist starts is started with a console that has no window: git
(`kitlib.git.cmd`) and the PowerShell that lists processes (`kitlib/proc/listing.py` `list_processes`) through `kitlib.proc.spawn`, `schtasks` with `CREATE_NO_WINDOW`
in `kitlib.schedtask.read.task_registered` (docs/daily-full.md "The schedule"). Put it in the data
repo's `.claude/settings.local.json`, which only that checkout loads. `tools/machine_setup.py`
otherwise reads the account config folders (`~/.claude`, `~/.claude-*`, `default_config_dirs` in
`kitlib/launcher/accounts.py`), never a repository's settings, so this file is edited by hand, except that
`machine-setup.ps1 -PmSettings <file>` (its default mode) writes the hook to the one file it names and
refuses an account's `settings.json` (docs/machine-setup.md "Default mode").

```json
{"hooks":{"SessionStart":[{"matcher":"startup|resume|compact","hooks":[{"type":"command","command":"<pythonw>","args":["<kit>/boot/hook.py","claude","SessionStart","pm"]}]}]}}
```
