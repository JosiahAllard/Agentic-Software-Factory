# Installing the kit

Three steps: point the machine at its data repo, set the machine up once, then work in any repository, with nothing of the kit written into it. Three repositories land through `gate.py land` on the owner's machine: this kit and two others. The zero repo setup cycle below is proven by a test (`tests/zerosetup/test_cycle.py`).

A repository never holds a copy of the kit or stubs of its tools, and by default nothing else
either: no `.kit.json`, no ignore lines. Skills, roles and the default profile run every kit tool from the
kit's folder, as `python <kit>/tools/<name>.py -C <worktree>` (the kit header names `<kit>`, docs/content.md "Kit header").
A repository that wants its kit settings committed uses the committed setup ("Committed setup
(--repo)").

## Steps

0. **A Dev Drive** (optional, recommended; Windows only). Many agents and test suites make many
   small file writes (worktrees, test temp files, gate logs, git objects), and Defender's
   real-time scan of each can eat a large share of the CPU. A Dev Drive is a ReFS volume where
   Defender runs in performance mode, deferring each scan until after the file open. Put the kit,
   the repositories and their worktrees on it; the kit's own temp files (test runs, gate logs)
   then follow the checkout onto that drive (`kitlib/config/user.py` `work_temp`). Per Microsoft's
   Dev Drive guide (learn.microsoft.com/en-us/windows/dev-drive/):
   - Needs Windows 11 build 10.0.22621.2338 or later, local administrator rights, and at least
     50 GB. The C: drive cannot be one, and an existing volume cannot be converted.
   - Create it in Settings > System > Storage > Advanced storage settings > Disks & volumes >
     Create dev drive. `fsutil devdrv query <drive>:` shows whether it is trusted (performance
     mode needs that and real-time protection on); `fsutil devdrv trust <drive>:`, run as
     administrator, trusts it.

**Windows: apply the token-leak fix** (optional, recommended). It stops process launches slowing
down the longer the machine stays up: docs/windows-token-leak.md.

1. **The data repo and its pointer, first, once per machine.** The machine config lives in
   the data repo, never in the home folder: `<data repo>/.pm-kit/config.json` (the policy keys)
   and `<data repo>/.pm-kit/local.json` beside it (the machine-local and personal keys, the owner's
   email among them; `kitlib/config/user.py` `LOCAL_FILE_NAME`). Keep `local.json`, the hub's
   token folder `hub/` and `auto-tasks/` out of commits: the pre-push hook refuses a push that
   holds `local.json` or `hub/` (`kitlib/guard/prepush.py`), but machine setup's first key write
   adds `.pm-kit/.gitignore` when there is none; before any other write, add it with the same
   lines (`kitlib/machinesetup/machineconfig.py` `GITIGNORE`: `local.json`, `hub/`, `auto-tasks/`,
   `managed-settings.json`, `load-nodes.json`, `*.bak*`, `*.move-tmp`). The kit finds that folder through one
   machine-wide registry value, the data repo pointer (docs/kit-json.md "The data repo pointer"), so
   the pointer comes before anything that reads or writes the machine config.
   - **The data repo** can be anywhere, on any drive: the main checkout of a clone of your data
     repo, or a new one (`git init -b main <folder>`). The pointer names the top of its
     work tree, never a linked worktree; with PM data on a private branch
     (docs/pm-data-branch.md) it names that branch's work tree instead.
   - **Set the pointer**, from the kit's main checkout. Read the dry run, then run it again with
     `-Apply` from an elevated terminal:

     ```
     powershell -NoProfile -File installer\machine-setup.ps1 -PmRepo <data repo>
     ```

     `-PmRepo` passes `--pm-repo` to `tools/machine_setup.py` and is a mode of its own: it takes
     only `-Python` and `-Apply` (exit 2 otherwise). It checks the folder as the reader does, sets
     `HKLM\SOFTWARE\pm-kit` value `pm_repo` and nothing else; `-Apply` is refused when the
     terminal is not elevated (docs/machine-setup.md "Data repo pointer").
   - **Until it is set**, every tool that needs the machine config refuses rather than fall back
     to the home folder: the intended state of a new machine, not a fault. `hub.py setup` and
     `hub.py serve` (token folder `<data repo>/.pm-kit/hub`, `kitlib/hubclient/token.py` `folder`) exit
     2 with one line, `machine config: no data repo pointer is set, so the hub has no token folder:
     set it first ...`, and write nothing; machine setup (step 2) refuses to store the owner's
     email and does not ask for it.

2. **Machine setup, once per machine** (docs/machine-setup.md), after step 1, from the kit's main
   checkout, in a terminal:

   ```
   powershell -NoProfile -File installer\machine-setup.ps1 [-OwnerEmail <your commit email>]
   ```

   Read the dry run, then run it again with `-Apply`. It adds the guard's entry to each Claude
   account's `settings.json`, installs the kit plugin per account from the export of the kit's
   pushed main, stores the owner's email in the data repo's `.pm-kit/local.json` (`-OwnerEmail`;
   without it the `-Apply` run asks in the console, offering your `git config user.email`, which is
   never stored unconfirmed) and makes the agents' temp folder. It writes nothing into any
   repository but that machine config. Run it
   yourself: the guard refuses `-Apply` to agent sessions, since it stores the owner's email
   (docs/guard-owner.md "Owner machine setup"). A machine set up with the old home-folder layout follows
   "Existing installs" below as well.

   The settings every account shares (the guard's hook, the status line, the plugin's marketplace)
   can instead live once in Claude Code's machine-wide managed settings file, under
   `%ProgramFiles%\ClaudeCode`. From an elevated terminal:

   ```
   powershell -NoProfile -File installer\machine-setup.ps1 -ManagedSettings [-Apply]
   ```

   It writes that file from the kit's template `hosts/claude/managed-settings.json`, merged with
   your own lines from `managed-settings.json` in the machine config folder when that file is
   there (docs/machine-setup.md "Managed settings"). A file already there is replaced whole, so
   the run is refused when it is not JSON or has keys that neither the template nor your overlay
   holds (they are named; add them to the template). With it in place the default mode adds no
   guard entry to any account, and notes when the file is out of date.
3. **A repository** needs nothing installed: any git checkout with an `origin` remote whose
   default branch is pushed (`origin/HEAD` names main) works as it is. `<kit>/tools/new_worktree.py`
   fetches `origin` (it refuses if the fetch fails), and `<kit>/tools/preflight.py` does only with
   `--fetch` (it never refuses for a missing remote). A new repository: `git init -b main`,
   `git remote add origin <url>`, a commit, `git push -u origin main`. With no `.kit.json` the
   kit works out its settings (docs/kit-json.md "With no file"): the main branch from
   `origin/HEAD`, the repository's name from its remote or folder, the owner from the machine
   config, the safe protections on (no force push and no deletion of main). The gate detects the
   stack and runs its usual test and lint steps, labelled `source: auto` (docs/gate-run.md
   "Auto-detected gate"). The doc index and the repo profile are opt-in (docs/doc-tools.md,
   docs/agent-profile.md).
4. **Overrides, when the defaults are not enough:** a `.kit.json` with only the keys that differ
   (docs/kit-json.md), committed under the owner's identity; a gate section that lists the
   repository's checks as `gate.steps` (a start per language:
   `templates/stacks/<stack>/tools/gate.json`); where landers edit the main checkout,
   `roles.lander.edit_main_checkout: true`. `<kit>/tools/gate.py` books the machine lock itself:
   do not wrap it in `machine_lock.py run`, or it books twice. The committed setup below writes a
   starting `.kit.json` and the rest in one step. On a machine that runs the hub, a coordinator
   asks for the first `.kit.json` from a linked worktree of the new repository with `hub.py
   approvals add --onboard NAME`: the owner's approve adds `launcher.repos` NAME for the main
   checkout and commits the file on the branch, and the landing pushes it (docs/hub-approvals.md
   "Onboarding a repository").
5. **Later:** turn on `repo.push_block` only after the repository has landed once through
   `<kit>/tools/land.py` or `gate.py land` (docs/gate-landing.md).

### Backlog records and the rulings ledger

`<kit>/tools/backlog.py -C <worktree> add` needs at least one `--scope <path>` (`none` for a record that touches no
tracked file); without one it refuses (docs/backlog.md). It also needs `--found-on <branch>` (or
`--found-on none` when found on no branch, or on one that landed and was removed) and `--why-not-folded "<reason>"` (docs/backlog.md
"The fold-in guard").

The rulings ledger is once per machine: set `ledger_dir` and `ledger_repos` (or `ledger_path` alone for one file) in
the machine config (docs/kit-json.md "Machine config keys"). The first `<kit>/tools/ledger.py add` creates the file from
`templates/common/LEDGER.md` (docs/ledger.md "A new ledger"). Every ledger write needs git to run, since it places the write lock (docs/ledger.md "Write lock").

### What first use writes

The first time the kit works in a repository (`tools/new_worktree.py`), the
first-use prep (`kitlib/worktree/prep.py`; docs/new-worktree.md "First-use prep") writes local git
settings only, never a tracked or untracked file, and nothing is committed:

- `.git/info/exclude` (in the git common folder, so every worktree shares it): one anchored line
  per agent worktree folder, `/.claude/worktrees/` and `/.codex/worktrees/` (each host's
  `worktrees_directory` in `hosts.json`, and the repository's own `worktrees_dir` when its
  `.kit.json` sets one). The worktrees then never show in the main checkout's `git status`.
- `core.hooksPath` (local) = `<kit>/githooks`, the kit's pre-push and pre-commit hooks, only when
  no hooks path is set at any level and the repository's own `.git/hooks` holds no hook. An
  existing value is kept.

Each step is idempotent. `tests/zerosetup/test_cycle.py` proves the whole cycle on a fresh clone
of an unrelated repository with nothing of the kit in it (its docstring lists what each platform
variant stands in for).

## Committed setup (--repo)

For a repository that wants its kit settings committed: `python <kit>/tools/machine_setup.py --repo <checkout> ...`
(`kitlib/machinesetup/repo.py`), or its PowerShell front end `installer/new-repo.ps1`, which
passes its parameters through (`-Target` is `--repo`, `-OwnerEmail` `--owner-email`, and so on).
Nothing in the kit needs it.

1. **The repository** must be a git checkout's top level, with an `origin` remote and a first
   commit (step 3 above); the setup warns, and prints the commands, when it finds no `origin`.
2. **Dry run**, from the kit checkout:

   ```
   python <kit>/tools/machine_setup.py --repo <checkout> --owner-email <owner> --agent-email <agents> [--main-branch main] [--repo-name <name>] [--stack python]
   powershell -NoProfile -File installer\new-repo.ps1 -Target <checkout> -OwnerEmail <owner> -AgentEmail <agents> [-MainBranch main] [-RepoName <name>] [-Stack python]
   ```

   It prints what it would write: `.kit.json` (`"repo".main_branch`, `"repo".name`,
   `"backlog".store` `"ref"`, `"owner".email`, `"owner".agent_emails`), `.gitignore` and
   `.gitattributes`, a starter `docs/INDEX.md`, with
   `--stack` the stack's `tools/gate.json`, and under `memory:` the `autoMemoryDirectory` key
   (`<the main checkout's drive>/Agent-memory/<repo folder name>`, `kitlib/machinesetup/memory.py`): added
   to `.claude/settings.local.json` only when neither that file nor `.claude/settings.json` has it,
   kept when either names any absolute folder, refused when the local file is not JSON it can edit or
   the key is not an absolute folder. The key is a machine path, so it goes in the git-ignored local
   file and there is nothing to commit. It never makes the folder.
   `"repo".name` is the repository's rulings-ledger column (docs/backlog.md "Owner gates"): `--repo-name`,
   else the target folder's name lower-cased; either must match `[a-z0-9][a-z0-9-]*` or it
   refuses (exit 2). Both emails are required and must differ, or an agent's commit could pass
   as the owner's.
   - `.gitignore` and `.gitattributes` start from `templates/common` (`.claude/worktrees/` and
     `.codex/worktrees/`) plus the stack's `gitignore` and `gitattributes` lists. A file already
     there is never overwritten: only the lines it lacks are appended, under `# Added by the kit
     installer`, and the dry run lists them.
   - `docs/INDEX.md` is written only when absent, and only by this setup: it opts the repository
     into the doc index check. With an index file every tracked `.md` must be named
     on an entry line of it; the starter names only itself, so the dry run and `--apply` list
     the target's tracked `.md` files it does not name (advice only, never a refusal). With no
     index file the check (run by preflight, commit and review_pack) is skipped and says so.
   - `--stack dotnet|godot|java|python` copies `templates/stacks/<stack>/tools/gate.json` to
     `tools/gate.json` (refused if one is there) and adds `"gate": "tools/gate.json"` to
     `.kit.json`, and copies the stack's other `tools/` files (dotnet: `tools/dotnet_each.py`; godot:
     `tools/godot.cmd`; python: `tools/js_tests.py`; java has none), keeping any that is there already. It also installs the stack's
     `.claude/skills/**` (`kitlib.stackskill`, as `tools/stack_skill.py install`; only Godot has one, `godot-render-check`): each `.md` has `{kit_root}`
     replaced by the kit's absolute path with forward slashes, a file already there is kept, and a
     kit root it cannot write (no `tools/machine_lock.py` under it, or a double quote, brace, `$`
     or backtick in the path) refuses the whole run before anything is written, as does a stack
     the kit has no folder for, and, for the PowerShell front end, no python on PATH. Edit the
     gate's globs and test command to the project. The python gate runs
     `unittest discover -s tests` and needs one test: its pass check wants a `Ran N tests` line
     with N of 1 or more. It runs without `-t .`, so test modules import as top-level names: a
     `tests/__init__.py` layout with relative imports breaks (use absolute imports, or change the
     command). Without `--stack` there is no gate section and `gate.py` detects the stack (step 3
     above), or write `gate.steps` yourself (docs/kit-json.md).
3. **Apply:** run it again with `--apply` (`-Apply`), then commit what it wrote. `.kit.json` and
   `tools/gate.json` are owner-only paths: commit them under the owner's identity, the rest
   (`.gitignore`, `.gitattributes`, `docs/INDEX.md`) as usual. It
   refuses before writing anything when `.kit.json` or `tools/gate.json` exists. A write that fails (a read-only file, a full disk) stops it with
   `new-repo: FAILED`, the files already written, and exit 1. Exit codes: 0 done or dry run;
   1 refused or a write failed; 2 usage.
   - **PM data on a private branch** (optional; docs/pm-data-branch.md): add
     `--pm-data <folder> [--private-remote <url>]` (`-PmData`, `-PrivateRemote`). After the files above are written, it
     runs `python <kit>/tools/pm_data.py -C <kit> init --path <folder> [--url <url>]`: the data
     branch, its locked worktree at `<folder>` and the private remote belong to the kit's own
     repository, not the target's, and `<kit>` must be the kit's main checkout (`init` refuses a
     linked worktree). The dry run prints that command and runs nothing. `--private-remote`
     without `--pm-data` is a usage error (2). It prints `pm_data.py`'s lines and exits
     with its code: 0 done; 1 refused (nothing changed in the kit); 2 a configuration it cannot
     read; 3 made locally, the push failed (its lines say how to recover); 4 stopped part-way
     (rerun with `--adopt`); 5 crashed (what it made is not known; rerun with `--adopt` to
     check); 130 Ctrl+C. On a non-zero code the target's files stay written and it prints the
     command to run again on its own, quoted to paste into PowerShell. Ctrl+C may end the setup
     before its summary: then run `pm_data.py init --adopt` with the same `--path` to check what
     was made. The PowerShell front end takes a relative `-Target` or `-PmData` from the
     PowerShell location, and refuses a `"` in either (usage, 2). A repository already set up
     (its `.kit.json` makes the setup refuse) runs that command directly.
4. **An existing repository with its own copies of the tools** skips the setup. It needs a
   `.kit.json` only when it wants more than the defaults (docs/kit-json.md), and one that
   writes backlog records names its store there (`"backlog": {"store": "ref"}` or a folder:
   the default store alone is read-only, docs/backlog.md "Stores"); its
   own copies are then removed, since agents run the kit's tools from `<kit>`.
5. **Git hooks:** the first-use prep sets them ("What first use writes"); by hand,
   `git -C <repo> config core.hooksPath <kit>/githooks`. This installs `pre-push` and
   `pre-commit`; `pre-commit` is inert unless the repository opts in (docs/ledger.md "Pre-commit check").

### Group template

A repository group (docs/hub-approvals.md "Group rules") keeps one template of each member's
CLAUDE.md, `docs/agent-profile.md` and `.kit.json` in the data repo, at
`.pm-kit/groups/<group>/repo/` (`kitlib.config.user` TEMPLATE_DIR), a tree that mirrors the member's.
`kitlib.machinesetup.repo` `render_template` fills it, and the owner approves the result:
`hub.py approvals add --checkout <member's linked worktree> --title T --from-template <group> [--field K=V ...]`.
It reads nothing but git and writes nothing into the member or the data repo.

- A slot is `{{name}}`, lower-case letters and `_`; there is no logic and no escape. A slot with no
  value, a `{{` that is not a slot, a `--field` no file uses, and a repeated or mis-spelled field
  each refuse the request. In `.kit.json` a value is JSON-escaped.
- The built-in fields come from the member's own `.kit.json` (never the folder name: a linked
  worktree's is its slug): `owner_email` (`owner.email`), `agent_email` (the first `owner.agent_emails`),
  `main_branch` (`repo.main_branch`) and `repo_name` (`repo.name`), each checked as the setup checks its
  flag. A template holds `{{owner_email}}`, never an address. Any other field is a `--field K=V`.
- Only the files `git ls-files` lists in the template folder are rendered, and each must pass the
  owner-commit check (`kitlib.ownerfiles.committed`, the hub asked as the coordinator start asks): an
  untracked, changed or someone else's file refuses the request.
- The rendered `.kit.json` must load as the kit reads one (`kitlib.config.load` on a temp folder); a
  section it names by file path (`"gate": "tools/gate.json"`) is taken from the template, else from
  the member at `--head`, else refused.
- The template's CLAUDE.md carries only each member's own lines: the shared text is the group's
  `rules.md`.

### New repo setup

One flow for a new repository that joins a group. The kit has no org access, so the owner runs step 1;
the coordinator does the rest.

1. **The owner's hub to-do** holds these commands (`<org>`, `<name>`, `<owner>`, `<agent>` and `<checkout>` are filled in):

   ```
   gh repo create <org>/<name> --private --add-readme
   gh api -X PUT repos/<org>/<name>/actions/permissions -F enabled=false
   git clone <url of the repo> <checkout>
   python <kit>/tools/machine_setup.py --repo <checkout> --owner-email <owner> --agent-email <agent> --repo-name <name> --apply
   ```

   The last is "Committed setup (--repo)" above. The owner then commits what it wrote (the seed
   `.kit.json` under the owner's identity, the rest as usual) and pushes main; only then does the owner run
   `python <kit>/tools/new_worktree.py -C <checkout> kit/setup`. `--add-readme` gives the first commit
   the setup needs. No data-root folder is made: `kitlib/guard/jail.py` `judge` never counts a group
   data root (a PEER root) as an allow.
2. **The coordinator's onboarding approval**, from the `kit/setup` worktree: `hub.py approvals add
   --checkout <that worktree> --title T --from-template <group> [--field K=V ...] --onboard <name>`
   carries the rendered CLAUDE.md, profile and `.kit.json` ("Group template" above; docs/hub-approvals.md
   "Onboarding a repository"). It reads the built-in fields from the seed `.kit.json`; without the
   seed it refuses with `owner.email '' is not an email address`. The group's template must already
   be owner-committed in the data repo. A rendered file equal to the seed refuses the whole request
   (`kitlib/ownerfiles/request.py`: "the content is the file at head"), so the template's `.kit.json`
   must differ from the seed. The group change is a second card, a file approval on the data
   worktree adding the repository to `guard_repo_groups` (docs/hub-approvals.md "Changing a repo
   group").
3. **The setup branch lands** as any branch does, after the owner approves both cards.

### What the committed setup does not install

- The stack's `templates/stacks/<stack>/.github/workflows/{quick,full}.yml` (owner-only paths; copy them by hand).
- `templates/common/AGENTS.md` (with `templates/common/CLAUDE.md`, the one line `@AGENTS.md`) and the two profile templates (`agent-profile.TEMPLATE.md`,
  `coordinator-profile.TEMPLATE.md`): the repository's rules file and profiles are drafted from
  them with the `<PLACEHOLDER>` slots filled (docs/shipping.md "Stack templates"); their default
  rule lines (the owner's go list, the creative limits) stay unless the owner deletes one. Both profiles
  are optional: with no agent profile, every role reads the kit's `content/default-profile.md`
  plus the repository's README and instructions file (docs/agent-profile.md).
- `.claude/settings.json`: the kit ships none ("Open switches" below); the
  setup adds only its `autoMemoryDirectory` key, to the ignored `.claude/settings.local.json`.
- Anything outside the repository: the ledger, the lock and the user config are per machine.

### Plugin install (local marketplace)

Each account folder installs the plugin from the kit's export of pushed main, not from the
checkout (docs/plugin-source.md). `python tools/plugin_refresh.py --migrate --apply` adds the
export root as the marketplace `pm-kit` and installs `pm-kit@pm-kit`, and each pack's plugin
(`pm-kit-creative@pm-kit`, docs/content.md "Packs") unless the folder's `settings.json` turns it
off, in every account folder; after
each kit landing `python tools/plugin_refresh.py --apply` refreshes them. Each is a dry run without
`--apply`. Migrate one folder first (`--folder DIR`, repeatable), check a session there, then the
rest; `--apply` refuses a folder that is not migrated (docs/plugin-source.md "Migrating"). The
`claude plugin` subcommands these run are inferences except `plugin update`, and Claude Code
copies the plugin into its cache (observed; docs/plugin-source.md
"Open questions"). Either way `${CLAUDE_PLUGIN_ROOT}` holds pushed kit main, not the live checkout:
the skills and agents write every kit path as `<kit>/<path>` (tests/skills and
tests/content/test_skill_commands.py check it); the kit header hook tells each session and
subagent the folder `<kit>` stands for (docs/content.md "Kit header"). `${CLAUDE_PLUGIN_ROOT}` is
substituted in a plugin skill's text with the plugin's own root folder, in forward slashes (verified
on the owner's machine: a probe plugin run with `claude --plugin-dir <probe> -p` printed its root);
agent text was not tested, so no kit agent or skill uses it, and the kit's skills carry no such
text. On the same machine `installed_plugins.json` names `pm-kit@pm-kit`.

Verified on the owner's machine:
- The Claude Desktop app picks up the managed plugin: its `pm-kit:` skills are listed and the
  session header names the `<kit>` plugin folder.
- With `CLAUDE_CONFIG_DIR` set to a non-default account folder, `claude plugin list` shows
  `pm-kit@pm-kit`, scope `managed`, enabled.
- With `CLAUDE_CODE_PLUGIN_DIRS` also set, the list is the same plus a "Session-only plugins" line
  saying the `--plugin-dir` copy of pm-kit is ignored because the plugin is locked by managed
  settings. A plugin-dir copy cannot override the managed install.

The kit loads itself through neither `--plugin-dir` nor `CLAUDE_CODE_PLUGIN_DIRS`.

A checkout install (`claude plugin marketplace add <checkout>`, the checkout's own
`.claude-plugin/marketplace.json`) has no pack: that marketplace lists the core plugin alone, and a
pack's skills reach their plugin root only in an export, which places them there
(docs/plugin-source.md "Layout").

The plugin root is the whole kit (export), and `.claude-plugin/plugin.json` stays at its root: the
hooks and the MCP servers run kitlib and tools beside them. plugin.json, marketplace.json and the
hooks file `hosts/claude/shell/hooks/hooks.json` (named by `"hooks"` in plugin.json) are rendered
from `kit.json` and content/ (docs/content.md "Manifests"). The plugin's hooks file carries three
entries, each run as `pythonw` on Windows (`/bin/sh` + `python3` on Linux) with the kit's one hook entry,
`${CLAUDE_PLUGIN_ROOT}/boot/hook.py claude <event>`: the kit header on SessionStart (matcher
`startup|resume|clear|compact`) and on SubagentStart, and the coordinator SessionStart hook
(`boot/hook.py claude SessionStart coordinator`, matcher `startup|resume|compact`). The guard
(`boot/hook.py claude PreToolUse`) stays in each account's settings (or the managed settings file)
and is never in the plugin (docs/guard-hooks.md "Go-live"). An account whose settings still run the
coordinator hook runs it twice with the plugin: remove the settings entry (`tools/machine_setup.py`
notes it, docs/machine-setup.md "Settings").

Machine setup (`machine-setup.ps1 -Apply`, its default mode) does the same migrate for each account folder
whose plugin is not enabled from the export: it makes the export, then runs the migrate steps for
that folder through the same code (docs/machine-setup.md "Default mode"). The CLI also
rewrites other keys of that `settings.json`, so the step backs the file up first.

## Open switches

Per repository and per machine; each is the owner's to switch.

- Repo switch-overs to the kit gate, lock and guard: each repository and the data repo.
- Retirements: the per-repo test-runner wrapper scripts (the plugin's test-runner agent type stays), and heavy_run. The global `reserve_ui.pyw` is replaced by the kit window `reserve_ui.pyw` at the kit root, which stays.
- `.claude/settings.json` for a new repository: the installer does not write one, and the kit ships no template. Open: whether `templates/common` carries one (hooks, permissions) and what it holds; until then the owner writes each repository's by hand.
- Stack runners: `dotnet_each.py` and `js_tests.py` ship in the stack templates; `check.py` stays a repo's own gate hook pending an owner answer.
- Specialty cutover, for each downstream repository (status unknown): the `.kit.json` `doc_index.roles` keys and the profile lines naming a retired agent type (docs/content.md "Specialty skills").
- The hub aliases, the Action Hub site and the backlog store per repository are in docs/hub-records.md "repos/<name>", docs/hub-serving.md "Serving it" and docs/backlog-store.md "Open".

### Per Claude account

Owner-run, once reviewed:
1. Skills: enable the plugin so skills load from `content/skills` ("Plugin install (local marketplace)"; machine setup does it for every account). Remove each leftover per-skill link ("Existing installs"). Check with `ListSkills` that the skill names in docs/shipping.md appear once each.
2. Statusline: point `statusLine.command` at `optional/usage/statusline-usage.ps1` in the kit checkout, and any scheduled call of `write-usage-status.ps1` at the kit's copy. Machine setup plans the re-point when the path names the older clone (`--old-kit`) or runs through a `tools` link (docs/machine-setup.md "Settings"). Confirm the line renders.
3. Optional tools: point comfy, procwatch and usage entry points (shortcuts, scheduled tasks) at `optional/<name>` in the kit. Set env `PROCWATCH_PROTECT` for any extra processes procwatch must spare (the repo's live servers) and `KIT_MACHINE_LOCK` only if the lock tool is not the plugin's (`-OldKit` sets it; the default mode does not).
4. Knowledge: an account's own asset-generation folder is noted and left (docs/machine-setup.md "Links"). Its LOG.md and samples are not in the kit, so move what is worth keeping before removing it.
5. Repo-local skills (a model training skill, worktree-start) stay in their repo's `.claude/skills`.

### Ported repo tools

Each repo reaches the kit's tools as `python <kit>/tools/<x>.py -C <checkout>`, with no copy or stub in the repo. A new repo needs nothing; a repo that wants its kit settings committed runs the committed setup ("Committed setup (--repo)"). Per repo:

- An existing repo's old stubs or tool copies can be deleted once its own scripts and docs name the kit form; the kit writes and checks none.
- Owner identity: `.kit.json` "owner".email in each repo. commit.py `--owner-authored` and review_pack's owner-authored label need it; the PM kit's doc_budget.json identities are not read.
- machine_paths: the PM kit's built-in allow entries are gone; a repo adds `machine_paths.allow`/`fixtures` entries. A non-empty `machine_paths.piece_fixtures` is refused (docs/commit.md).
- pieces: a repo with a pieces table adds `"pieces": "tools/pieces.json"` to `.kit.json`; the file alone is not read.
- forbidden: create the store (`{}` when `.kit.json` names one), add tokens with `forbidden.py -C <repo> --add` (token on stdin), then a gate step (docs/repo-checks.md).
- trailers: add the `trailers.py` step with `merged_args` `--merged` and set `.kit.json` "owner".email in the same change (docs/repo-checks.md "trailers").
- pytests, tool_deps and kitlib.platform.windows.shield: a repo adopts pytests through a gate step; `python_tests` is no gate key (docs/test-tools.md).
- The kitlib names in any doc, such as `kitlib.platform.windows.shield`, are the surface consumer repos import.
  tests/content/test_doc_kitlib_names.py checks they exist, so a move with no forwarder shows up there first.
- Data repo: its kit/tools copies of the ported tools are dropped.
- PM record tools: the data repo's ledger tool's `check` and `hooks/pre-commit` retire once its callers point at the kit: for the hook set `"ledger": {"pre_commit_check": true}` in its `.kit.json` and its `core.hooksPath` to `<kit>/githooks` (docs/ledger.md "Pre-commit check"). A kit older than this port refuses a `.kit.json` holding a `ledger` section (unknown sections are refused), so add it only once every kit checkout that reads that repo has the port.
- The doc tools (tools/doc_budget.py, doc_index.py, codemap.py; docs/doc-tools.md): a repo's doc settings move from tools/doc_budget.json to `.kit.json` "doc_budget"/"doc_index", and doc_budget.json leaves the default owner paths. A repo needs no gate step for the index listing check; `.kit.json` "doc_index".enabled false skips it.

## Existing installs: a machine with the old home-folder layout

A new machine skips this section. A machine an older machine setup ran on can hold leftovers of
the old layout; each is cleared once, after step 1:

- **An older kit clone:** run machine setup with `-OldKit <that clone>` instead of the default
  mode (docs/machine-setup.md).
- **A machine config in the home folder** (`~/.pm-kit`): with the pointer set (step 1), move it
  into the data repo by hand (docs/kit-json.md "A machine config in the home folder").
  Until it is moved, the kit reads neither copy: a leftover home config is refused, naming that
  section
  (`kitlib/config/user.py` `UNMOVED`), the Action Hub's tools included (`kitlib/hubsite/auth.py`
  `folder`).
- **Links under `~/.claude`** (junctions an earlier setup made): each is reported, with the line
  that removes it, by machine setup (docs/machine-setup.md "Links").

## Agent memory folder: tools/kit_stubs.py memory

```
python <kit>/tools/kit_stubs.py memory [-C DIR] [--apply]
```

It prints the `autoMemoryDirectory` that `.claude/settings.local.json` (git-ignored; the value is
a machine path) would get (dry run), and with `--apply` adds it when neither that file nor
`.claude/settings.json` has the key. Exit 1 when either file cannot be read as a JSON object, 2 on
usage or a host registry it cannot read. The command it prints names the kit's main checkout, also
when it runs from the plugin's export (`kitlib.machinesetup.outcome.kit_root`: the checkout the export's marker
names, docs/plugin-source.md "Layout"). Logic: `kitlib/machinesetup/memory.py`; the coordinator
start shows the same line for its own repository (`kitlib.coordinatorstart.repochecks` `memory`).

## Moving the repo to another owner or org

The kit repo and the PM (data) repo move in this order. Every owner step waits for the owner's
typed go; an agent never changes a setting or a secret. In order:

1. **The owner transfers the repo** on GitHub.
2. **The owner runs `git remote set-url origin <new url>`** in each checkout of the repo, the
   kit export included (the plugin's export, docs/plugin-source.md "Layout").
3. **The coordinator verifies each remote** with `git ls-remote origin`, which must list the
   branches from the new location.
4. **The coordinator re-posts every open hub approval.** The hub has no repo-id aliasing, so an
   approval posted under the old id is not found under the new one. Read pending before the
   move to know whether any exist.
5. **Sessions on an old plugin copy are restarted, keeping their key.**

The repo name keys (the checkout folder names the machine config and ledger use) do not change
with the owner, so no config edit is needed.

## Moving the creative pack to its own repository

The creative pack (docs/content.md "Packs") moves to a repository of its own in the org, at the
kit's paths, and the machine's creative library to a Git LFS asset repository. The kit keeps
`content/packs.json`, the pack's `interface.json` and the rendered pack plugin; the plugin export
lays the pack's pushed main over pushed kit main (docs/plugin-source.md "Packs from their own
repository"). Every owner step waits for the owner's typed go; no agent creates a repository or
changes an account, org or machine setting. The coordinator holds the pack's paths in the kit from
step 3 until the kit stops carrying the pack's files. In order, after the kit release that knows
`plugin_packs` lands:

1. **The owner creates the empty pack repository and the empty asset repository** in the org (no
   README or licence), and checks the org's LFS storage and bandwidth allowance.
2. **The owner runs `git lfs install`** on each machine that will hold assets.
3. **The owner names the durable path of the pack's main checkout**, beside the other repository
   checkouts and never in a temp folder, and runs the export script into it, or tells an agent to:
   creating that clone is the owner's step. The script records the kit commit of the pack's tip
   in its `Kit-commit` trailer.
4. **In the pack clone the owner runs `git remote add origin <url>`, then `git push -u origin
   main`.** An agent then checks `git ls-remote origin` (read only).
5. **The kit is installed in the pack repository** ("Steps") and its `.kit.json` committed with
   the gate step; an agent's first pack branch adds the test runner and profile, and its gate
   passes.
6. **The owner answers who reviews pack landings.** With the key set, the pack's pushed main runs
   in every session on the machine (its MCP servers, scripts and skills) from the next refresh,
   as kit main does. Recommended: the kit coordinator coordinates the pack repository too, with
   the kit's review rules on every pack landing.
7. **The owner sets the key.** First, checks:
   - `git diff <Kit-commit>..origin/main -- <pack paths>` in the kit is empty;
   - no copy in use predates the key: `python <kit>/tools/hub.py setup --check` finds every copy
     ready for `plugin_packs`, the Codex cache version (`<CODEX_HOME>/plugins/cache/pm-kit/pm-kit/<version>`)
     is at or past the release that knows it, and a day has passed since the first refresh to that
     release (prune keeps the replaced exports that long);
   - the hub is restarted onto an export that knows it.

   Then set `plugin_packs.creative` in the PM repository's `.pm-kit/local.json` to step 3's path,
   and run `python <kit>/tools/plugin_refresh.py --apply`. Check: the export's marker names
   `packs.creative`, a new session lists the pm-kit-creative skills, the blender and comfy servers
   connect, and Codex lists the skills. The way back: remove `plugin_packs` from `local.json` and
   refresh; that also lets a copy that predates the key read the config again. Try it once now:
   the version drops from `main.<n>.<m>` to `main.<n>` once (a host may keep the pack's copy
   until the next kit landing), then set the key again.
8. **The asset repository.** The owner clones it at the library's path (or moves the library into
   a clone), commits its `.gitattributes` before the first `git add` of any asset, then commits
   and pushes the library. A moved path changes each repository's `.kit.json` `guard.data_roots`
   entry. Agents still only add files; the owner commits and pushes. This step does not wait on
   the others.
9. **After the kit stops carrying the pack's files**, sessions on an old plugin copy are restarted,
   keeping their key. Each other machine clones the pack and sets its own `plugin_packs`, or
   stays without the pack.
