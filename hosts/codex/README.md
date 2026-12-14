# Codex host

Codex's slot in the multi-host kit (docs/new-host.md): the Codex
companion plugin's behaviour on the host contract. **Live parity with the default host is not
verified.** The package passes the conformance suite on payloads in the branch's recorded shapes; no
installed Codex client has run it. Once the owner has installed the plugin, each kit version reaches
Codex through `plugin_refresh.py --apply` (by hand or the hub's refresh job): the plugin, its hooks
plugin and the agent roles (docs/plugin-source.md "Codex").

## What is here

| Part | Where | State |
|---|---|---|
| Registry entry | `hosts.json` `codex` | Windows and Linux; hooks PreToolUse, SessionStart, PostCompact, SubagentStart; no ask; no subagent identity in hooks; MCP; skills; TOML agents |
| Hook entry | the plugin `pm-kit-hooks` (`shell/hooks-plugin/`, fixed bytes, not rendered): its stub `pm_kit_hook.py` runs `boot/hook.py codex <event>`, the kit's one entry, from the `pm-kit` export Codex installed beside it (docs/plugin-source.md "Codex hooks plugin") | no call passes before boot (`fast_path: none`: a Codex chat is never the owner, so even a tool `hosts.json` `hook.guarded_tools` leaves out goes to the guard); every PreToolUse goes through `kitlib.hookrun.main` (`ADAPTER.DEADLINE`, 7 s for the whole call, boot included) with Codex's parse, screen and render; a start event adds the kit header (and a coordinator's start checks, `ADAPTER.start_text`) |
| Hook policy | `adapter/policy.py` | a marked session: unknown tools, other MCP servers' tools (`kit-records`' and `kit-git`'s are open to a role whose role file lists `mcp-kit-records`, `mcp-kit-git`), `apply_patch` through the shell, calls the guard cannot fully judge (a named cmd.exe or unreadable shell, a TTY, fed input) and a read, test or lander role's edits in its own checkout refused; a call that names no shell is read in each shell it may run in ("Shell readings") |
| Agents | `shell/agents/kit-<role>.toml` | every role, rendered from `content/` (`python tools/render_content.py`), each agent file opening with the generated-file line; the skills are not copied: Codex loads `content/skills/` and each `content/packs/<pack>/skills/` from the export; the guard refuses a hand edit (docs/guard-jail-roles.md "Generated files"); a plugin cannot carry them, so the Codex refresh step copies them into `<CODEX_HOME>\agents` when `pm-kit` is current or added, and removes a retired role it wrote, never touching another file there (`adapter/plugin_install.py` `install_agents`) |
| Manifests | `shell/plugin.json`, `shell/mcp.json`; the hooks plugin's `shell/hooks-plugin/hooks/hooks.json` | `plugin.json` and `mcp.json` rendered from `kit.json`; the plugin export places `shell/plugin.json` at `.codex-plugin/plugin.json`, stamped, and its paths (`./content/skills/`, each pack's `./content/packs/<pack>/skills/` that holds a skill, `mcp.json`) are from the export folder's root (docs/plugin-source.md "Codex"); it names no hooks. The hooks plugin is written by hand and pinned, held equal to the renderer's `hooks()` (tests/pluginsource/test_codex_hooks.py) |
| Lock MCP | `shell/mcp/lock_server.py` | the lock's read tools, server `machine-lock`, run without an approval prompt (`default_tools_approval_mode = "approve"`, in mcp.json and the launcher's override; not verified from mcp.json, docs/mcp-port.md "Not verified"); the lock server has no write tools on any host (docs/lock-mcp.md "No write tools"), and `adapter/lock.py` lists and answers nothing else |
| Hub MCP | `shell/mcp/hub_server.py` | the hub's tools (docs/hub-mcp.md), server `hub`; a marked session is refused them by `adapter/policy.py` |
| Kit MCP | `shell/mcp/kit_server.py kit`, `kit_server.py kit-records`, `kit_server.py kit-git` | the kit's read tools (docs/modules/kitmcp-design.md), server `kit`, approved as the lock's (`default_tools_approval_mode`, not verified); `adapter/policy.py` opens exactly those tools to a marked session (`kit_read_call`). The record writes, server `kit-records`, Windows only (not in `mcp.linux.json`: docs/mcp-port.md Q1), with no approval mode; `adapter/policy.py` opens its tools to a marked role whose role file lists `mcp-kit-records` (`kit_write_call`), then the guard's MCP grant rule (kit-mcp-grant, docs/guard-rules.md) and the server's ceiling judge it. A builder's commit and sync_base, server `kit-git` (docs/mcp-port.md F8), are served the same way: Windows only, no approval mode, opened to a marked role whose role file lists `mcp-kit-git`, then the grant rule's kit-git arm (a linked worktree of the session's repository only). The entries forward `PM_KIT_ROLE` and `PM_KIT_SESSION_NAME`; `kit-coord` and `kit-land` are not served on Codex (docs/mcp-port.md Q2) |
| Sessions | `adapter/sessions.py` | read-only app-server reads (`ADAPTER.sessions()`) |
| Design review reader | `adapter/rollouts.py` | `ADAPTER.agent_review()`, read only by the design review publish (`verdict.py design`, `kitlib.landing.verdicts.publish_design`; docs/gate-landing-policy.md "Strict paths"), which judges the review with it before it writes the approval onto the record; the guard's `design-first` and `verdict.py add` read the record, not this reader: the thread's rollout under `<CODEX_HOME>/sessions/` (`.jsonl` or `.jsonl.zst`), its kit role from a spawned child's `agent_role` (checked against its spawn record), its final report the last turn's `last_agent_message`. A hand-started session records no role, so its review is refused; so is a rollout that cannot be read (no `compression.zstd`, a partial frame while the thread runs) |
| Code review reader | `adapter/rollouts.py` | `ADAPTER.agent_code_review()`: one snapshot per reviewer thread, read once, that `verdict.py add` checks the reviewer's model (`agent_models`) and final `Verdict:` line (`agent_verdict`, the shared `kitlib.landing.verdicts.report_verdict`) from (docs/gate-landing-policy.md "Strict paths"). Verified only for the observed shape: one unarchived paginated analyst rollout with no fork, a header of known keys and a non-empty `cli_version`, a finished last turn, and a file that does not change while read. Any other link, fork, header key, unfinished turn or changing file is unverifiable, and an unverifiable review is refused |
| Runtime broker | `adapter/runtime.py`, `dispatch.py`, `controller.py`, `launcher.py`, `workflow.py` | runs kit tools in a bound native thread's sandbox, every call held as an agent of the bound role with the role policy on; launch, controller and landing execution refuse |
| Native checks | `shell/scripts/runtime_probe.py`, `command_canary.py`, `permissions_canary.py`, `workflow_canary.py`, `mcp_canary.py` (the MCP server facts, docs/mcp-port.md F0) | run by hand against an installed `codex.exe`; none runs in the gate |

The `pm-kit` plugin root is the export folder, which holds `boot/` and `hosts.json`, so nothing is
copied for Codex. Its hooks are a second plugin because Codex's hook trust covers the plugin's whole
cache folder: in `pm-kit` they would ask the owner again at every refresh, while `pm-kit-hooks`
never changes, so the owner trusts its four hooks once and each new kit version runs without asking.

## How a session is held

Codex's hooks carry no child identity: a child's payload names its parent's session, and a child
inherits the parent's `PM_KIT_ROLE`. So the kit holds every edit, shell and MCP call of a **marked**
session as an agent of its mark's role (`kitlib.hookrun.main`, agent `unidentified`): the
main-checkout rule and the write jail apply to it as to a subagent on any host, and the role policy
by its mode. A Codex coordinator therefore cannot edit the main checkout or land from it:
stricter than the default host, where a launched lead's main session may. Its refusals' tag reads
`role=subagent` (the tag names a main session or an agent, not the kit role); the role policy
judges it with agent role `coordinator`. Its `kit-records` calls, like its `backlog.py` runs, are
left to the tool's own role check by its mark, against the record it reads (docs/guard-rules.md,
the kit-mcp-grant row; a row only the owner may take is refused there for everyone). A real child passes
as its session's mark there: under a coordinator's mark it reaches `set-price`, `set-other` for
`priority_by` on a record the owner did not price, `set-price-over-owner` (a move of the owner's
price that names `priority_by`, on a record not blocked on the owner), `unblock` without `on` of a
record not blocked on the owner, and `close` and `retire` of any record not blocked on the owner;
under a marked builder session whose role lists `mcp-kit-records` (deep-worker,
topic, worker, weak-worker, senior-worker, strong-worker; topic within its batch only), `unblock`
without `on` of its own pulled record not blocked on the owner. An **unmarked** chat, the one no launcher started,
skips the hook policy but not the shared rules, and the guard holds it two ways (docs/guard-fallback.md
"Session mark"):

- It is an agent session (`rules_base.agent_session`): the rules only agents are held to (kit-json,
  the write jail, kill by name, lock state) refuse it as they refuse a subagent.
- It is never the owner (an owner answer; `rules_base.is_owner_session` is false for every Codex
  chat): every owner-only check refuses it. Those are machine config writes (`.pm-kit`), a commit
  under the owner's identity, the owner's tools and delegation list, the hub's secrets and owner
  verbs, the backlog's raw writes, the lock MCP's owner tool names and `gate.py allow`. Owner
  actions are done from the owner's chat on the default host, or by hand. Its refusals call the
  session "an unmarked Codex chat, never the owner".

Both read `hosts.json` `capabilities.subagent_identity_in_hooks` (false for Codex), not the host's
name. The runtime broker binds a role from native metadata, not the mark (`adapter/runtime.py`).

Codex agent files carry no tool list, so the hook policy holds a read, test or lander role (its role
file's `mode`) to no edits in its own checkout (`host-role-edit`) whatever the repository's
`guard.role_policy` says. Files its role file's `writes` names,
and temp and scratch folders under the write jail, stay open to it.

What an unmarked chat leaves unjudged (a trade-off: the chat keeps an interactive shell):

- A call with a TTY, input fed to a command, and text sent to a running process (`write_stdin`).
  The guard sees the command that starts a process, never what is typed into it later. A marked
  session refuses all three.
- A cmd.exe call's text is judged in the guard's cmd.exe dialect (handed over as one PowerShell
  literal, `cmd /c '<text>'`, so no PowerShell comment or quote hides part of it), and the shared
  git rules (reset --hard, a force push or a push to main, commit -a, clean, checkout -- .) apply
  to it. A command built from a variable (`call %G% ...`) or words joined by a caret are not
  modelled, as with `cmd /c` on the default host. A marked session refuses a call that names cmd.exe.
- A call that names no shell is judged in each reading below, marked or not; a program named as the
  command (python.exe, node, wsl) runs its own text, which no reading judges, as on every host.

## Shell readings

Codex's PreToolUse payload does not carry the shell the model named (observed, "Not verified"), so
`adapter/events.py` reads a shell call that names none in each shell it may run in, the host's
default first: on Windows PowerShell, bash (Git Bash) and cmd.exe, whose reading is the text's
first line only (all `cmd /c` runs: measured on Windows 11, a caret does not join lines and a quote
does not span them), judged as `cmd /c '<line>'`; on Linux bash, then PowerShell. Each reading is
judged in full (`kitlib.hookrun.main`) and any reading's deny refuses the call, saying `Read as
<reading>` and that reading's Instead hint. A later reading gives no `unreadable` or `unplaced`
result (another dialect's parser noise), whatever their mode; its other warnings reach the agent,
saying which reading. The refusal log records the reading that refused. Three readings take about
0.02-0.13 s a call against the hook's 7 s.

What a reading refuses that its own shell would run, and the ordinary form that passes:

- bash: a PowerShell here-string assigned to a variable (`$t = @'...'@`), whose body bash reads as
  commands. Instead: pipe the here-string into its cmdlet (`@'...'@ | Set-Content ...`), or
  apply_patch.
- cmd.exe: `& | < >` inside single quotes on the first line (cmd has no single quote, so
  `'a > b'` is a redirect). Instead: double quotes.
- PowerShell: a Git Bash heredoc, whose body PowerShell reads as commands. Instead: a PowerShell
  here-string piped into its cmdlet, or apply_patch (on Linux: apply_patch, or on Windows the
  here-string).

## Not verified

- **Hook payloads.** The shapes come from the Codex hooks documentation and the branch's tests. One
  live fact is observed (T-719, 2026-12-09, CLI 0.167.0-alpha.4.1): a shell call reaches PreToolUse
  as tool `Bash` with no `shell`, so the old "names no shell" refusal met every marked call ("Shell
  readings"); the exact `tool_input` keys are inferred. The MCP tool names are observed on the same
  CLI as `mcp__<server>__<tool>` with the server's `-` written `_` (hosts.json `mcp_server_rewrite`):
  `mcp__machine_lock__lock_snapshot` (2026-12-09) and `mcp__kit_records__backlog_set` (2026-12-11),
  in the kit's refusal log. No full payload was captured; the session variable (`CODEX_THREAD_ID`) and the tool names the rendered roles show
  (`adapter/content.py` `TOOLS`) are inferred. Agent spawning and messaging are refused in a marked
  session; the rendered roles say so where they name them. `adapter/evidence.py` checks a captured
  payload against a binding.
- **Plugin loading.** Installed from the plugin export in a private `CODEX_HOME` on 0.165.0-alpha.1.2
  (2026-10-29, docs/plugin-source.md "Codex"): the export's `.codex-plugin/plugin.json` gives the
  skills of the export's `content/skills/` and both MCP servers, which start, all from the plugin
  cache. With the hooks in `pm-kit`, each new version showed the four hooks as modified; with them in
  `pm-kit-hooks` (2026-10-31), they stayed trusted across a new version with a changed
  `boot/hook.py`. Not yet seen: a hook running in a model turn, and the owner's desktop install
  loading the export.
- **Skills from outside the plugin folder.** Settled by the export: the Codex plugin root is now the
  export folder, so `./content/skills/` is inside it and a cache copy carries it. The old
  `shell/skills/` and `shell/boot/` copies are retired (`adapter/content.py` `retired()`).
- **Runtime.** The branch's canaries passed on that binary against fixtures; the native local Git
  preparation stayed refused (`workflow_canary` reports `complete=false`). Rerun them for any new
  binary. Live controller, store and lock contention, and landing are not accepted. A read or lander
  role the kit launches (`adapter/launcher.py`) never gets a writable sandbox on Codex, whatever its
  role file says for another host. An analyst spawned inside a Codex session instead inherits that
  session's sandbox (Code reviews).
- **Code reviews.** The code review reader is checked against fixtures cut from real CLI
  0.167.0-alpha.4.1 analyst rollouts; 0.173.0-alpha.4.1 writes the same shape. `codex exec`
  0.174.0-alpha.17 (run T-720, originator `codex_exec`, not Desktop) writes it for a fork-none
  analyst, which verifies; a fork-all child inherits its parent's history and is refused at its
  header. An analyst runs its parent's sandbox and approval, whatever its role file says: the Codex
  Subagents documentation says `sandbox_mode` and `approval_policy` in an agent file "don't override
  the parent configuration" and subagents "inherit the parent turn's current sandbox and approval
  settings". So a review verifies only under a read-only, approval-never parent. Deployed run 3
  (2026-12-12; codex-cli 0.177.3), whose thread ids and tip are in the backlog record
  for this review proof, reviewed a docs-path tip from a vscode-source parent
  session, read-only with approval never; how that mode was set was not recorded. The Codex cache
  plugin.json read 0.4.0-main.8560, which the owner's refresh output matched to main. Both
  analysts (A, which said LAND, and B, which gave a genuine SEND BACK) had no fork keys in
  session_meta, depth 1, the registered kit-analyst role on gpt-6.2-astra, read-only, approval
  never. `verdict.py add --risk High` under `PM_KIT_HOST=codex` printed "reviewer A said LAND" and
  queued A's review with no NOTE, through the installed reader's checks; the branch was a docs
  path, not a strict-path landing. B's add was REFUSED ("B said SEND BACK", exit 2) and the queue
  stayed empty. `--reviewer-model gpt-6-luna` printed "REFUSED:
  --reviewer-model gpt-6-luna, but the reviewer A ran on gpt-6.2-astra (its transcript)", a model
  mismatch, not a tier refusal; refusing a matching but non-strong model (`tier_why`) was not run.
  A High-risk or strict-path branch lands only on a review whose model is a strong tier's in
  `hosts.json` "tiers".
- **The supported review route: a `codex exec` parent.** Observed (2026-12-04, -08 and -09, CLI
  0.167 to 0.174, checkouts on Z:): a parent started by `codex exec`, run read-only with approval
  never, spawned fork-none kit-analyst children that ran their sandboxed commands and verified. The
  recommended prompt (inferred from those runs, not a tested recipe): an unmarked session (no
  `PM_KIT_ROLE`; a marked session refuses agent spawning) whose prompt only spawns the analysts with
  `spawn_agent`, `fork_turns` none, each message naming skill `specialty-review`, the tip and the
  brief, then waits. Also inferred, as no rollout records the command
  line: the command was `codex exec --cd <checkout> --sandbox read-only "<that prompt>"`, with
  approval never as `codex exec`'s own setting (the rollouts show approval never; no flag is
  recorded). `verdict.py add` then takes each analyst's thread id as the reviewer.
- **Codex Desktop reviews (blocked).** No Desktop analyst has written a rollout the bridge accepts,
  unless run 3's parent (see Code reviews) was the Desktop client, which was not recorded.
  Desktop has no built-in preset that is read-only with approval never (Codex Permission modes:
  Ask for approval and Approve for me both run workspace-write), and its analysts in the owner's
  proof (2026-12-11, 0.174.0-alpha.17) ran workspace-write and on-request, inherited, so
  `rollouts.py` refused them. Desktop's own read-only, approval-never threads (its auto-review
  threads) write an 18-entry permission profile (workspace roots, temp folders, `.git`), not the
  root-only profile the reader accepts; that an analyst under a read-only Desktop parent would be
  refused for it is inferred, as no such rollout is known (unless run 3's
  parent was the Desktop client, which was not recorded). On this machine every sandboxed command in
  every Desktop thread seen before run 3 fails at start, whatever its sandbox: `MXC launcher: ...
  CreateProcessSecurityEnvironment failed (HRESULT = 0x8007000F)` (ERROR_INVALID_DRIVE; seen
  2026-12-02 to -11, CLI 0.173 and 0.174). Codex's Windows sandbox page says Desktop prefers its
  MXC backend; `codex exec` sessions on the same Z: checkouts ran sandboxed commands without the
  failure. Z: is a fixed local ReFS volume; every Desktop thread seen had its working folder on Z:,
  so whether the drive causes the MXC failure is open. It stays open as untried experiments, the
  owner's alone (agents never change Codex config): a Desktop thread on a C: checkout,
  `windows.sandbox = "elevated"`, and the Custom (config.toml) mode with
  `default_permissions = ":read-only"`. Until one succeeds, a deployed review proof runs by the
  `codex exec` route (run 3, under a vscode-source parent, did not use the `codex exec` route; see
  Code reviews). Run 3's parent was vscode-source, set read-only with approval never; whether that
  was the Desktop client, and how the mode was set, was not recorded, so the findings above, which
  predate it and for which no retest is recorded, neither cover nor explain it.
- **Models.** Each tier and the analyst run the model hosts.json names for them, and a tier also
  differs by reasoning effort (docs/ROSTER.md).
- **The coordinator root's mark (partly observed).**
  `launch.py start --host codex` (docs/launcher.md "Another host") opens a window that sets `PM_KIT_ROLE=coordinator` and `PM_KIT_HOST=codex` and
  runs `codex` with hooks on and both set again by `shell_environment_policy.set`
  (`adapter/launcher.py` `root_command`). Observed live (T-719, 2026-12-09, CLI 0.167.0-alpha.4.1):
  the mark reaches the SessionStart and PreToolUse hooks, and PreToolUse judged the session as
  marked. The MCP canary on Windows (T-725, T-746, T-749; docs/mcp-port.md "Observed by the Codex
  canary") showed the kit servers see `PM_KIT_ROLE` and `PM_KIT_SESSION_NAME` and run outside the
  sandbox, and a marked Codex coordinator's `kit-records` `backlog_set` widened a record's scope
  (T-749's data commit, Session trailer naming the codex coordinator); an owner-only price change
  was refused with role `coordinator`. The Linux canary has not run (owner-run). On Windows PowerShell 5.1 the `-c` values'
  inner double quotes may reach `codex` stripped; Codex then reads the bare value as a string,
  which is the same value.

## Known limits

- **One analyst's review (run 3, analyst A in Code reviews) accepted under a vscode-source parent;
  its cause is not established.** The `codex exec` route stays the documented
  supported route; the outcomes are in "Code reviews", and what is known about why Desktop fails,
  with the untried owner experiments, is in "Not verified", "Codex Desktop reviews (blocked)".
- **No header-follow on Codex.** No `headers/` record is written for a Codex session and no header-update line is given (the adapter has no `tool_context`; docs/plugin-source.md "Layout"). Observed (2026-12-11, CLI 0.167): a stray `headers/` folder in `<CODEX_HOME>\plugins\cache\pm-kit\pm-kit\`, which holds no plugin.json, made Codex load no pm-kit plugin (no kit MCP servers, no kit skills); removing the folder restores loading.
- **Agent spawning and messaging are refused in marked sessions.** The launcher can plan a launch,
  and managed launcher, controller and landing execution stay disabled. The rendered coordinator
  guidance applies where the host exposes and permits native collaboration with its own kit workers.
- `python <kit>/tools/plugin_refresh.py --apply`, from the owner's session, installs the export into Codex with `codex plugin add pm-kit@pm-kit`, then `codex plugin add pm-kit-hooks@pm-kit` when Codex does not hold its bytes, once config.toml names the export's `pm-kit` marketplace; it prints the switch steps while it names only the old `pm-kit-local` copy. That old copy is no longer refreshed (`adapter/plugin_copy.py`, the step `ADAPTER.plugin_copy` hands it; docs/plugin-source.md "Host plugin copies"). The same run then writes the `kit-<role>.toml` agent roles into `<CODEX_HOME>\agents`; a role file Codex holds open is deferred like an add. Not verified: whether a running Codex loads a new role before it restarts. The owner trusts the four `pm-kit-hooks` hooks once; a new kit version asks nothing, and only a change to the hooks plugin's bytes asks again.
- A main checkout with no `.kit.json` lets a force push to main through, as the shared guard does
  on every host today (baseline behaviour, not this host's). The runtime broker refuses every call
  while a `.kit.json` exists but does not load (`host-runtime-error`).

## Not ported, with no replacement

From the branch's `codex/` tree. Each is open work before activation.

- `pmkit_codex/diagnostics.py` and `scripts/check.py`: the package and readiness checks (`--ready`
  activation blockers). The conformance suite and `render_content --check` cover the package shape
  only, not readiness.
- `pmkit_codex/installation.py`: package plan, disposable apply, rollback and relocated-cache
  validation of a reviewed export.
- `pmkit_codex/install_acceptance.py`: native marketplace registration in a private `CODEX_HOME`,
  cached skill, hook and MCP discovery, read-only MCP start.
- `scripts/package.py` and `scripts/shared_release.py`: the command lines over those and over
  a pinned release store; the kit ships no pinned release (ARCHITECTURE.md "Packaging").

## Checks

    python tools/render_content.py --check
    python -m unittest tests.host.test_conformance_codex
    python -m unittest discover -s tests/codex -t .
