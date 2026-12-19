# The kit's tools as MCP servers

This is the design for serving the kit's own tools (backlog, ledger, worktrees, verdicts, landing, the
gate and the read tools) as MCP servers, so an agent calls a typed tool instead of a shell line.
Nothing here is built yet; the follow-up records at the end build it. A fact that
was not observed on a host is marked INFERRED and listed under "Not verified".

## Why

- The guard judges a shell line by parsing its text, and that gives false refusals. Codex sessions
  hit them on FileStream, here-strings and `--help` on an owner verb. The same class happened on
  Claude in this session: `machine_lock.py --help` was refused by rule role-lock.
- Codex cannot write the kit's bookkeeping into `.git` (refs/backlog, a linked worktree's git dir)
  from its sandbox.
- A typed tool call gives the guard structured fields instead. On Codex the server process runs
  outside the session's sandbox (observed: "Observed by the Codex canary"), so it could make the `.git`
  writes. That is also the main new risk. The owner allowed it for typed tools only, once F0
  confirmed it (Q1, decided); the condition is met: observed by the 2026-12-08 canary run on
  Windows, Linux not observed.

## Invariants

- **Identity never comes from tool arguments.** It comes only from what the host sets and the model
  cannot change: the session's launch mark (`PM_KIT_ROLE`) and session name
  (`sessionmark.SESSION_NAME_ENV`, `PM_KIT_SESSION_NAME`), both read once at server start as
  mcp/hub_server.py reads the mark, and the per-call PreToolUse payload (`agent_id`, `agent_type`).
  No tool takes a `session` or `role` argument: what `backlog.py --session` and `verdict.py --session`
  take today, a tool takes from the server's environment.
- **Parity, no escalation.** An MCP tool refuses at least what the CLI path plus the guard refuse for
  the same caller and the same operation, because it calls the same kitlib function the CLI calls
  ("The shared operation"). The one deliberate difference is Codex sandbox reach, for typed tools only
  (Q1, decided).
- **No owner-only operation is a tool**, following docs/lock-mcp.md and docs/hub-mcp.md "The owner's
  tools": owner flags (`--owner-*`), retarget and migrate, lock holds, division and game,
  `gate.py allow`, machine setup, plugin refresh and launch. No owner-level row (a row
  `policy.top_only` names) is served over MCP to anyone, the owner included: those stay CLI-only, and
  the guard and the server each refuse them. No tool writes an owner path.
- **Independent checks.** Each grant is held by checks that do not trust each other:

  | host, caller | (a) host tool list | (b) guard per call | (c) server ceiling |
  |---|---|---|---|
  | Claude session (owner or marked) | none for the kit servers: every one starts in every session (Q5, decided) | kit guard: its matcher includes `mcp__.*`, and an `mcp__` call fails closed when the kit cannot boot or import (docs/guard-hooks.md "Go-live", docs/guard-core.md "Unguarded tools") | session mark |
  | Claude subagent | its rendered `tools:` line, from its capabilities | kit guard, role from `agent_type` (`rolepolicy.role_of`) | its session's mark, not its own role |
  | Codex marked session | none per role (agent TOMLs carry no tool list); mcp.json lists the servers | `policy.screen` by tool name (`kit-records` and `kit-git` for a role whose role file lists `mcp-kit-records`, `mcp-kit-git`), then the kit guard | the mark for `kit-records` and `kit-git`, which mcp.json forwards (F7, F8; Windows only, Linux not served); `kit-coord` and `kit-land` only through the controller registry (Q2, decided) |
  | Codex unmarked chat | none | `policy.screen` | unowned: read server only |

  (b) exists only where the guard's PreToolUse entry is installed: the machine's managed settings,
  else each account's own settings (docs/guard-hooks.md "Go-live"). Where managed settings are missing
  and an account has no entry, (c) is the only server-side check, so the session ceiling never relies
  on (a) or (b). A subagent is then held by its rendered `tools:` line alone. That is where the CLI
  path stands too: under the owner ruling of 2026-12-02 a subagent's CLI writes are judged as its
  session's.
- **Fail closed.** The session role is `policy.cli_role` (kitlib/backlog/policy.py:246-249): a mark
  wins first (`roles.role_of(name, subagent)`, called with the mark and False; an unknown mark is
  unlisted); with no mark, the owner, unless
  `policy.unowned` finds a non-owner ancestor (an unmarked Codex chat, a Claude session under a Codex
  ancestor), which is unlisted. The session ceiling per role:
  - the owner: every kit server, minus the owner-level rows;
  - a role file with `capabilities: all`: every capability, every `mcp-kit-*` included;
  - any other role: the servers its capabilities list;
  - unlisted, or a capability list that cannot be read: the read server and nothing else.

  If `policy.unowned` cannot see a Codex ancestor from the server process, an unmarked Codex chat
  falls back to the owner. The F0 run saw it find `codex.exe` as the server's direct parent
  ("Observed by the Codex canary").

## Servers and tools

| server | tier | tools (initial) | granted to (roles.py groups, as capabilities) |
|---|---|---|---|
| `kit` | read | doc_find, doc_section, doc_tools, codemap, module_map_scope, ledger_rules, ledger_list, ledger_show, backlog_next, backlog_show, backlog_find, backlog_list, preflight, landed, review_pack, branch_overlap, worktree_paths, land_queue | `mcp-kit`: every role file. Open to every caller, an unlisted one too, as the lock's read tools are |
| `kit-records` | bookkeeping | backlog_add, backlog_pull, backlog_set, backlog_block, backlog_unblock, backlog_release, backlog_close, backlog_retire; ledger_add (lead row) | `mcp-kit-records`: lead, builder, docs |
| `kit-coord` | lead | worktree_new, worktree_remove, design_review_publish (checked with `verdicts.design_said` first; then the approval onto the required `record`, and nothing else) | `mcp-kit-coord`: lead |
| `kit-land` | landing | verdict_add, verdict_carry (lead row), land_submit, land_result, gate_run, gate_result | `mcp-kit-land`: lead, lander |
| `kit-git` | builder | commit, sync_base (F8; sync_base never waits for a landing in flight, as `--no-wait`) | `mcp-kit-git`: builder |
| `machine-lock` | read | unchanged: read-only (Q3, decided) | all |
| `hub`, `blender`, `comfy` | as today | unchanged; `comfy` is kitlib/comfymcp (the comfy work, F6), which runs optional/comfy/comfy_gen.py as a child process that books the lock | their capabilities; `mcp-comfy` goes to mcp-blender's roles, and role-blender's write refusal covers comfy |

- Landing has its own server, apart from the lead's worktree tools: the lander needs it and must not
  get worktree tools, and it is the highest-risk path.
- No lock writes are added: the lock server stays read-only, and the gate and landing tools book the
  lock inside (Q3, decided).
- **Why a grant is per server.** The mechanisms observed today act on a whole server. Claude:
  SESSION_CUT can hold `_plugin_deny(server)` (hosts/claude/adapter/content.py), `launch.py --mcp`
  turns a cut server on, and a capability renders as `mcp__plugin_<plugin>_<server>__*` (mcp-blender),
  where `<plugin>` is `pm-kit`, or for blender and comfy the creative pack's plugin `pm-kit-creative`.
  The kit servers use only the last for subagents: Q5 decided that sessions start all of them. Codex:
  `policy.screen` judges by tool name; a per-server enable in Codex's own config is INFERRED. A
  per-tool grant is INFERRED on both hosts (a Claude `tools:` entry naming one MCP tool, a Codex
  per-tool list), so the design does not rely on it. One server per tool would also mean about 40
  processes. The cost of four servers is four more Python processes per session, so kitlib imports
  stay lazy.
- Rows inside a server (ledger_add, verdict_carry) are roles.py rows, not checked by the grant. A
  backlog tool's row is checked by the shared kitlib function. ledger_add's row (`ledger-add`, the
  leads) is checked in its kitmcp handler (`server.row_refusal`: `policy.role_refusal`, the text
  `policy.check` raises), not in the shared ledger function: the ledger (services) cannot import
  the backlog (work), and the ledger CLI checks no role. verdict_add and verdict_carry's row
  (`verdict-queue`, the leads) is checked the same way, in their kitmcp handler through
  `server.row_refusal`, since verdict.py checks no role either.

## Caller identity per host

- **Claude.** Session role is `policy.cli_role` on the server's environment. Subagent role is the
  PreToolUse `agent_type` (`agentname.bare`, as `rolepolicy.role_of` already resolves it for MCP
  calls). The server sees only the session and the guard sees the subagent, so per-subagent grants
  live in the tool list and the guard, and the server enforces the session ceiling.
- **Codex.** The hooks carry no child identity, and children inherit the mark. A marked session cannot
  spawn agents (hosts/codex/adapter/policy.py), so the mark is the caller. A Codex server sees only
  what its `env_vars` forwards (observed: "Observed by the Codex canary"). The kit servers' entries
  in `hosts/codex/shell/mcp.json` forward `PM_KIT_ROOT`, `PM_KIT_ROLE` and `PM_KIT_SESSION_NAME`
  (F7; `hosts/codex/adapter/content.py`, `KIT_ENV_VARS`); every other server forwards no mark or
  session name (`PM_KIT_ROOT`, and `PM_KIT_BLENDER` to the blender server), so the Codex hub server's
  `marked` check is still dead. A session name reaches the server only when the launch sets one:
  the interactive root (`launch.py start --host codex`, kitlib/launcher/window.py) does;
  `launcher.plan` (`codex exec`) does not. An unmarked chat under Codex is unowned, so unlisted, so
  read server only.
- **The Codex controller work.** On main, `RoleBindings` (hosts/codex/adapter/runtime.py) binds a
  role from native app-server metadata, and `SessionRegistry` (hosts/codex/adapter/session_registry.py)
  admits sessions. The Codex controller-authority work, in flight, keys calls by thread, turn
  and generation, and its design says marks grant no authority. An MCP `tools/call` carries no thread
  id, so the registry cannot authenticate an MCP call. So the tool table stays transport-neutral
  (`kitlib/kitmcp`): the Codex runtime broker can later expose the same tools as dynamic tools (in
  place of `pmkit_run`'s argv form), with the registry binding as the caller. Decided (Q2,
  Split): on Codex, `kit-records` goes by mark (backlog.py already trusts the mark there), and
  `kit-coord` and `kit-land` only through the registry once that work ships.
- **Rejected.** A role in the tool arguments (identity invariant). Per-role hub tokens (a credentials
  matter, and the hub is not the kit's authority). Stamping the role through the hook's
  `updatedInput` (Claude only, and a field the model can also send). A per-call `_meta` (not observed
  on either host).

## Grants and the shared operation

- **One grant route: capabilities.** `kitlib.host.content.CAPABILITIES` gains `mcp-kit`,
  `mcp-kit-records`, `mcp-kit-coord` and `mcp-kit-land`. Each host maps them to its server pattern as
  it maps mcp-blender, and role files list them in `capabilities:`. There is no separate grant file;
  the role files are not owner paths (kitlib/backlog/roles.py; docs/content.md). Three readers read
  the capabilities through `kitlib.content`:
  - (a) the renderers: Claude's `tools:` line for subagents. Sessions start every kit server (Q5),
    so SESSION_CUT does not hold them. Codex has no per-role list.
  - (b) a new guard rule, `kit-mcp-grant`, always on (not behind `guard.role_policy`). The `kit` read
    server is open to every caller, as `lock_read_call` is; the capability check covers only the
    three write servers. For those it takes the role as `rolepolicy.role_of` does and refuses a server
    the role's capabilities do not list. It also refuses a `kit-records` `backlog_*` call by a subagent the host
    tells apart whose params could take a row `policy.top_only` names, sorted without the record
    (`policy.top_refusal`; docs/guard-rules.md); a main session's call, and one Codex cannot tell
    apart (`kitlib.hookrun.main.UNIDENTIFIED`), is left to the server. Codex's `policy.screen` keeps the lock's read tools open, opens the `kit`
    read tools the same way, and applies the same capability check to the write servers Codex
    serves (`kit_write_call`, `kitlib.content.role_lists`); `kit-mcp-grant` then judges the call as
    on any host.
  - (c) each server hides and refuses the tools above its session ceiling ("Fail closed").
- **Owner-level rows, refused twice.** The shared write (`kitlib.backlog.write.run`, `via='mcp'`)
  refuses every row `policy.top_only` names, after the real sort with the record read, for every
  caller over MCP, the owner's own session included: the owner runs `backlog.py`. `policy.check` lets
  the owner through those rows, so without this an owner session with no guard entry could take one
  over MCP. The guard rule refuses a subagent's such call before it runs.
- **The shared operation.** Every port first moves its CLI's check, plan, write and audit sequence into
  one kitlib function with typed parameters, which both the CLI and the tool call. The CLI keeps only
  argument parsing and printing. The first case is tools/backlog.py: its plan (`policy.check`, then
  the planner), the store write and the audit step are `kitlib.backlog.write.run(ctx, req, *, via,
  environ, tree)` over a typed `policy.Request`, with `write.inputs` before the store is opened and
  `write.catch_up` for catch-up's check and commit; `policy.check` takes the Request, not an argparse
  namespace. `run` returns `Outcome(lines, change, tip, rows, said)`: `lines` what the CLI prints,
  `said` the audit step's (NOTE or WARNING, text), or None. The records tool calls it with
  `via='mcp'`, the server's session and the Server's own environment (`Caller.environ`) for the role
  check, and appends `said` to its lines; the CLI passes `via='cli'` and this process's environment. The owner ruling of
  2026-12-02 (a subagent is judged as its session, except for owner-level rows) holds (Q7).

## Shared wiring and results

- **The wire.** `kitlib/mcpwire` is on main already (`serve`, `ok`, `err`), and hubmcp, lockmcp and
  blendermcp use it, each still holding its own `ToolError`, `_args` and `handle`. The comfy work (F6) adds
  `ToolError`, `check_args(schema, args)` and `dispatch(server, msg, info)` (initialize, ping,
  tools/list and tools/call), hoisted from blendermcp, and moves the servers' shells onto them. The
  kit servers are built on that shell and nothing else. The session-ceiling filter is policy, so it lives in `kitlib/kitmcp`, not in
  the wire (docs/modules/base-design.md).
- **The package.** New apps package `kitlib/kitmcp`: one `Server` and one tool module per server, each
  a mcpwire server. Each tool is a schema and a handler that calls the shared kitlib function and
  raises mcpwire's `ToolError`. One entry, `mcp/kit_server.py <server>` (and its Codex copy), is named
  once per server in each manifest.
- **Results.** JSON text, and the same object as `structuredContent`. A refusal is
  `{ok: false, error: {code: 'refused', message, instead}}`, carrying the CLI's REFUSED and Instead
  text, so the refusal rule of skill backlog-ops still applies.
- **Audit.** `kitlib.backlog.audit.FIELDS` (verb, id, role, session, utc, store_sha, via): `via` is
  `cli` or `mcp`, a line with none the CLI's. `audit_check` reads it, counts the `via mcp` lines in
  its header and flags an `mcp` line with no session (SESSIONLESS). The session is `SESSION_NAME_ENV` from the server's environment, never an argument. The
  other writes (verdicts, ledger) carry the same field where they keep an audit.
- **Long runs.** `mcpwire.serve` handles one message at a time, and on Claude a session and its
  subagents share each server process (INFERRED). A long wait inside a call would block every other
  call to that server. So `gate_run` and `land_submit` return an id at once, and `gate_result` and
  `land_result` wait at most 10 s, then return `pending` for the caller to poll again. Not the hub's
  55 s `WAIT_MAX_S`: a gate or a landing takes minutes, so a short poll costs little, while a 55 s
  wait would stall a lead's or lander's other kit-land calls. 10 s also stays well under Codex's tool
  timeout (no limit observed at 90 s: "Observed by the Codex canary").
- **Checkouts in arguments.** Absolute, judged by real path; a write server's in the session's own repository:

  | tool | allowed checkout |
  |---|---|
  | read tools | any git work tree (not checked by the guard) |
  | kit-records | any work tree of the session's repository (the store is a ref in its common git dir) |
  | ledger_add | any work tree of the session's repository: it writes the ledger files the machine config names for it, and a repo's own rulings/ only in a linked worktree of that repo |
  | worktree_new | the main checkout only; for a session marked `coordinator`, also the main checkout of a pack its repository writes true (`.kit.json` `packs`, the machine config's `plugin_packs`), with a new `pack/<slug>` branch only |
  | worktree_remove | the main checkout; the target must resolve inside the repository's worktrees folder |
  | design_review_publish | a worktree inside the worktrees folder, never the main checkout |
  | commit, sync_base | a linked worktree directly in this host's worktrees folder; the main checkout gets the CLI's own main-checkout refusal (`gitcheckout.main_refusal`), and the guard's kit-git arm also refuses any checkout outside the session's repository, its group and the linked worktrees of a pack it writes true |
  | land_submit, verdict_add, verdict_carry | the main checkout only (`server.main_checkout`); the guard's kit-land row also refuses any checkout outside the session's repository |
  | gate_run | a linked worktree directly in this host's worktrees folder (`server.linked_worktree`); the main checkout gets `gitcheckout.main_refusal` with gate.py's name, and the guard holds it to a linked worktree of the session's repository or its group, never a pack's |
  | land_result, gate_result | none: `run_id` only, which the shared function checks (`result.RUN_ID`; a malformed, unknown or pruned id is its USAGE result) |

  The guard's `kit-mcp-grant` holds a write server's `checkout` to the session's own repository, by
  its common git dir, and the repositories the machine config's `guard_repo_groups` groups with it
  (`kitlib/guard/mcpcheckout.py`, `refusal`; docs/guard-rules.md; docs/guard-jail-roles.md "Write
  jail", repo groups): `kit-records` and `kit-coord` take its main checkout, a linked worktree or its
  PM data worktree, and a grouped repository's linked worktree, or its main checkout for a session
  marked `coordinator` (`jail.reach`); `kit-git` a linked worktree only, of either (`jail.sibling`);
  another repository's checkout, a relative one and none are refused. `kit-land` is held by its row:
  land_submit, verdict_add and verdict_carry as `kit-records` (`jail.reach`), gate_run a linked
  worktree (`jail.sibling`), land_result and gate_result not checked (they take no checkout). A pack
  the repository's `.kit.json` writes true (`packs`, its main checkout from the machine config's
  `plugin_packs`; docs/guard-jail-roles.md "Write jail", pack repos) adds less: `kit-git` takes its
  linked worktrees (`jail.sibling` with `packs`), and `worktree_new` its main checkout for a
  `coordinator` with a new `pack/<slug>` branch and no `existing` (`mcpcheckout.NEW_WORKTREE`,
  `jail.pack_top`); no other tool takes a pack checkout. The read tools are not checked there;
  each server's own checks above still hold.

## Each CLI tool

A ported CLI changes: its check, plan, write and audit move into the shared kitlib function, and the
CLI keeps argument parsing and printing. Its shell-text guard rules keep guarding the CLI path. After
each port, the skills name the tool first. One row per tools/*.py:

| tool | fate |
|---|---|
| _host | not a command (the host adapter edge) |
| _hub_args | not a command (hub.py's parser) |
| account_inventory | owner and machine tool, never ported |
| agent_roster | check runner, not ported now |
| agent_temp_init | owner and machine tool, never ported |
| agent_view | check runner, not ported now |
| allow_rules | owner and machine tool, never ported |
| auto_tasks | owner and machine tool, never ported |
| backlog | read verbs in `kit` (F1); write verbs in `kit-records` (F2); owner verbs stay CLI |
| backlog_audit | check runner, not ported now |
| branch_overlap | `kit` (F1) |
| checkout_guard | check runner, not ported now |
| ci_ratchet | dev runner, not ported |
| codemap | `kit` (F1) |
| commit | `kit-git` (F8): commit; the identity flags (`--owner-authored`, `--owner-approved`, `--lander-main-checkout`) and `--body-file` stay CLI |
| coord_state | coordinator tool (its event log and state note, docs/coord-state.md), not ported now |
| daily_full | dev runner, not ported |
| delegated | owner and machine tool, never ported |
| doc_budget | check runner, not ported now |
| doc_index | `kit` (F1): doc_find, doc_section, doc_tools |
| forbidden | check runner, not ported now |
| gate | `kit-land` (F4): gate_run, gate_result; `allow` stays CLI (owner) |
| hub | already MCP: the `hub` server has the agent verbs; the owner's stay CLI |
| kit | not a command for MCP (runs a kit tool of the current export) |
| kit_stubs | owner and machine tool, never ported |
| kit_tests | dev runner, not ported |
| land | queue read in `kit` (F1); submit and result in `kit-land` (F4) |
| landed | `kit` (F1) |
| launch | owner and machine tool, never ported |
| ledger | read verbs in `kit` (F1); add in `kit-records` (F2) |
| linux_vm | dev runner, not ported |
| lock_release_check | owner and machine tool, never ported |
| machine_lock | already MCP: the `machine-lock` server's read tools; writes stay off MCP (Q3) |
| machine_paths | check runner, not ported now |
| machine_setup | owner and machine tool, never ported |
| maint_lint | check runner, not ported now |
| module_map | `kit` (F1): module_map_scope |
| new_worktree | `kit-coord` (F3): worktree_new |
| no_window | not a command for MCP (starts a program with no console window) |
| node | owner and machine tool, never ported |
| pending | owner and machine tool, never ported |
| pieces | check runner, not ported now |
| plugin_refresh | owner and machine tool, never ported |
| pm_data | owner and machine tool, never ported |
| preflight | `kit` (F1) |
| promote | owner and machine tool, never ported |
| pytests | dev runner, not ported |
| quality_scorecard | check runner, not ported now |
| redfirst | dev runner, not ported |
| render_content | dev runner, not ported |
| review_pack | `kit` (F1) |
| stack_skill | owner and machine tool, never ported |
| stray_restore | owner and machine tool, never ported |
| sync_base | `kit-git` (F8): sync_base, always `--no-wait` (a wait can pass Codex's tool timeout) |
| tool_deps | check runner, not ported now |
| trailers | check runner, not ported now |
| verdict | design review publish in `kit-coord` (F3); add and carry in `kit-land` (F4) |
| worktree_paths | `kit` (F1) |
| worktree_remove | `kit-coord` (F3) |
| worktree_sweep_task | owner and machine tool, never ported |

## Observed by the Codex canary

The F0 canary (`hosts/codex/shell/scripts/mcp_canary.py`) first ran on 2026-12-08 against
codex-cli 0.167.0-alpha.4.1 on Windows (`windows.sandbox=unelevated`), with a private provider, a
throwaway `CODEX_HOME` and no inference. The live re-runs (T-725 on 2026-12-11, T-746, T-749 on
2026-12-12) follow the first run's list below. Codex on Linux is not observed.

- **Sandbox.** A Codex MCP server runs outside the session's sandbox: a shell write outside the
  writable roots was denied (that control ran in an app-server thread only), while the server's
  write to the same folder succeeded, from both a `codex exec` launch and two app-server threads.
- **Environment.** Of `PM_KIT_ROLE`, `PM_KIT_SESSION_NAME` and `PM_KIT_ROOT`, a server sees only
  those its `env_vars` forwards. The lock server, with the
  launcher's `env_vars` (`PM_KIT_ROOT` only), saw `PM_KIT_ROOT` and no `PM_KIT_ROLE` or
  `PM_KIT_SESSION_NAME`; a server forwarding all three saw all three. So with the mcp.json of that
  run, which forwarded `PM_KIT_ROOT` alone, the Codex servers saw no mark and no session name; F7
  forwards both to the kit servers. (The canary set `PM_KIT_SESSION_NAME` in the launch environment:
  its marked launch is `launcher.plan`'s `codex exec`, which sets none.)
- **Process per session.** Two threads of one app server each got their own server process (two
  pids, both children of the app server).
- **Tool timeout.** Not 60 s: a 90 s tool call, measured under `codex exec` only, answered after
  90 s with no cut-off. The real limit, if any, is above 90 s and was not measured; the app-server
  timeout was not measured.
- **unowned.** Inside each server, `policy.unowned()` found `codex.exe` as the direct parent (depth
  0) and `policy.cli_role()` was None, in both scenarios. Only `codex.exe` as the server's direct
  parent was seen.

Re-run on Windows with the F7 wiring (T-725, T-746, T-749):

- `fwd` (T-725 command 1) showed `PM_KIT_ROLE` and `PM_KIT_SESSION_NAME` set, and the kit servers
  ran outside the Codex sandbox. This answers whether the server writes outside the sandbox.
- A marked Codex coordinator from `launch.py start --host codex` widened a record's scope through
  `kit-records` `backlog_set` and got SET (T-749, 2026-12-12; T-749's data commit, its Session
  trailer naming the codex coordinator). The earlier refusal of an owner-only price change (T-746)
  also showed role `coordinator`.
- The Linux canary has not run (owner-run). `kit-records` is served on Linux only if it shows the
  server outside the sandbox.

## Not verified

- A Claude session and its subagents share each plugin server process.
- A per-server enable in Codex's config, and per-tool grants on either host.
- Codex reads `default_tools_approval_mode` from a plugin's mcp.json server entry, as it does from
  the launcher's `-c` override for the lock server (the owner's read-only approval decision), and
  so whether the Codex helper's kit read calls run without an approval prompt.
- Claude's allow rule `mcp__plugin_pm-kit_kit` matches the `kit` server's tools by exact server
  name, not `kit-records` and the other write servers by prefix (Q5).

## Owner decisions

The owner answered Q1, Q2, Q3, Q5 and Q6 on the hub, bound to this design's record and, for Q3, to
the lock-writes follow-up. Every asked question is decided. Q4 and Q7 were not asked.

- **Q1 Codex sandbox reach: decided, typed tools only.** Only the kit's write servers may
  write outside a Codex session's sandbox, one typed tool per operation. Each tool re-checks the
  role, the checkout and the CLI's rules, and records `via: mcp`. Shell commands stay sandboxed. It
  takes effect only after the canary F0 confirms that a Codex MCP server runs outside the sandbox;
  the condition is met: observed by the 2026-12-08 canary run on Windows, Linux not observed. So
  Linux is not served: `kit-records` is in the Windows mcp.json only, never mcp.linux.json
  (`hosts/codex/adapter/content.py`, `WINDOWS_ONLY`), until a canary run observes Codex on Linux.
  The options not taken were widening Codex's writable roots to `.git`, and
  writing only through the controller broker.
- **Q2 Codex identity for write tools: decided, split.** `kit-records` trusts the launch
  mark, which gives it no more authority than backlog.py has there. `kit-coord` and `kit-land` act
  on Codex only through the controller registry, once the Codex controller-authority work ships. The
  options not taken were the mark for every tier, and the registry only.
- **Q3 Lock writes: decided, keep read-only and retire the record.** The lock server stays
  read-only, and the gate and landing tools book the lock inside. The lock-writes follow-up (F5) is
  retired.
  The owner's ruling that the lock MCP ships read-only stands.
- **Q4** is decided by precedent and was not asked: the grants are capabilities in role files, which
  are not owner paths.
- **Q5 Claude permissions and settings: decided, start all and allow by stage.** Every kit
  server starts in every session. The read server gets an allow rule for every role. Each write
  server's tools get their allow rules in the follow-up that builds them, as allow_rules does for
  landing. No kit server is cut in session settings. Codex has no allow rule: its form is
  `default_tools_approval_mode = "approve"` on the lock and kit read servers' entries (the owner's
  read-only approval decision), and a write server gets it, if at all, in its own follow-up.
- **Q6 The auto-mode classifier: decided, do nothing.** The kit adds no classifier guidance,
  and the classifier judges each kit tool call itself. A refusal, if one comes, goes to the owner
  with the exact call.
- **Q7 The 2026-12-02 ruling over MCP**: no question unless tightening is proposed. The ruling (a
  subagent is judged as its session, except for owner-level rows) applies over MCP unchanged, because
  the tool calls the same shared function the CLI does. Judging a subagent by its own role, which the
  hook knows exactly, would change the ruling. That would be the owner's call, and it would be one
  change to both paths.

## Follow-up records

The coordinator narrows and unblocks each. Every port's Done-when includes: the CLI's check, plan,
write and audit live in one kitlib function that the CLI and the tool both call, and the CLI keeps
only parsing and printing.

- **F0 The Codex canary** (first; Q1's decision takes effect only once it confirms
  the servers run outside the sandbox, a condition now met: observed by the 2026-12-08 canary run on
  Windows, Linux not observed): a canary on Codex that
  observes whether an MCP server process is sandboxed; which environment reaches it (`PM_KIT_ROLE`,
  `PM_KIT_SESSION_NAME`, with and without `env_vars`); whether there is one server process per session;
  the tool timeout; and whether `policy.unowned` finds the Codex ancestor from the server process (if
  not, an unmarked chat is judged the owner). Observation only; it changes no host config. Codex area,
  sequenced with the Codex records in flight.
  Built: the canary (hosts/codex/adapter/mcp_canary.py, its shell script and
  tests/codex/test_mcp_canary.py, the merge of kit/mcp-codex-canary on 2026-12-07); run once on
  2026-12-08, codex-cli 0.167.0-alpha.4.1 ("Observed by the Codex canary").
- **F1 The read tools** (after the comfy work, F6, lands): kitlib/kitmcp on mcpwire's shell (it does not
  touch kitlib/mcpwire); the `kit` server and its entry; the four capabilities and their render; the
  `kit-mcp-grant` guard skeleton; the read tools; skill pointers (not hub-ops while Codex works it);
  the ARCHITECTURE.md Apps row for kitmcp, its docs/module-map.json entry, and a new
  docs/modules/kitmcp-design.md with its row in ARCHITECTURE.md's design-docs table; the read
  server's allow rule for every role (Q5). The Codex manifest names only `kit`; `kit-records` joins
  it in F7, and `kit-coord` and `kit-land` join only after the Codex controller-authority work,
  through the registry (Q2).
  Built: the `kit` server, its two entries, the four capabilities and their render, the read tools
  and the Codex screen's opening for them (docs/modules/kitmcp-design.md); `kit-mcp-grant`
  (`rolepolicy.kit_grant`, the capability check for the three write servers; the top_only rows are
  F2's); the read server's allow rule (machine setup's `PLUGIN_ALLOW`, and the managed settings
  line through the owner's hub approval); on Codex, `default_tools_approval_mode = "approve"` for the
  lock and kit read servers (the owner's read-only approval decision); the helper role's read
  brief may use the kit read tools.
  Built: the skill pointers in every skill but hub-ops; hub-ops left while the Codex records hold it.
- **F2 The record writes** (after F1): `kit-records`; the backlog shared operation; owner-level rows
  refused over MCP, tested in both places (the shared function, for an owner session with no guard,
  and `kit-mcp-grant`); the owner and `all` ceilings; the ledger_add lead row; the `via` audit field
  and `audit_check`; parity tests against every backlog.py REFUSED case; allow rules for its tools
  (Q5). On Codex, by mark (Q2), after F7. Two facts from F1 bind it: a subagent's call runs in its
  session's server process (INFERRED, "Long runs"), so a write's audit session is the parent
  session's; and `rules.is_owner_session` is never true on Codex, so `kit-mcp-grant` judges the
  owner's unmarked Codex chat as `main` and refuses it the write servers until F7 settles Codex's
  owner.
  Built: the `kit-records` server with 8 tools (`backlog_add`, `_pull`, `_set`, `_block`, `_unblock`,
  `_release`, `_close`, `_retire`; `backlog_set` takes `priority_by` and `effort` beside `priority`,
  since a price needs its `priority_by`), on Claude (on Codex since F7, Windows only); the shared write `kitlib.backlog.write`
  (`inputs`, `run`, `catch_up`) and its ledger counterpart `kitlib.ledger.write.add_entry`; the top_only
  refusal over MCP for every caller and in `kit-mcp-grant` for a subagent the host tells apart; the `via` field and
  SESSIONLESS; the parity tests (tests/backlog/test_policy.py: the tool's request against the
  CLI's, and each roles.py row of the 8 verbs). Then `ledger_add` (`ledger.py add` through
  `kitlib.ledger.write.rule_change` and `add_entry`, the CLI's shared pair; no `when` or host; the
  roles.py `ledger-add` row, the leads, checked in the handler; a roles.py without the row refuses
  every role), the allow rule `mcp__plugin_pm-kit_kit-records` (machine setup's `PLUGIN_ALLOW` and
  the managed settings) and the `mcp-kit-records` grant in the coordinator, worker, weak-worker,
  senior-worker, strong-worker and docs-writer role files; the helper has none. The `capabilities:
  all` roles (deep-worker, topic, consultant) get the tools by the ceiling, and roles.py
  still refuses a write their role may not take.
- **F3 The coordinator tools** (after F1): `kit-coord`; checkouts as above; the design review
  publish onto the record; main-checkout and jail parity; allow rules for its tools (Q5).
  Claude first; on Codex only through the controller registry (Q2), after the Codex
  controller-authority work.
  Built (Claude): `kit-coord` with worktree_new, worktree_remove and design_review_publish
  (kitlib/kitmcp/coord.py); the server's own role ceiling for a write server; the main checkout
  only for the worktree tools, a target or published tree one folder in this host's worktree
  folder; the publish through verdicts.publish_design, which writes the design approval onto
  the required `record` and nothing else (the `design-approve` write, under the server's
  session and environment; docs/backlog.md "Design pulls"); the allow rule in machine setup's
  PLUGIN_ALLOW and the managed settings; the coordinator's `mcp-kit-coord`; the module map's
  kitmcp -> content edge. The Codex entry serves the read server and, since F7, `kit-records`
  (ON_CODEX, `hosts.codex.adapter.policy.KIT_SERVED`); never `kit-coord`.
- **F4 The landing tools** (after F1 and F2): `kit-land`; verdict lead rows with the session from the
  environment; submit and poll (10 s) for land and gate; lander check parity; every RESULT verdict;
  allow rules for its tools (Q5). On Codex as F3 (Q2).
  Built (Claude): `kit-land` with verdict_add, verdict_carry, land_submit, land_result, gate_run
  and gate_result (kitlib/kitmcp/land.py), each through the one kitlib function its CLI calls
  (`queueing.queue` and `carry`, `submit.submit_landing` then `coordlog.note_submit`,
  `submit.result_of`, `detached.start_gate`, `detached.gate_result_of`); the verdict tools'
  `verdict-queue` row through `server.row_refusal` and the server's session, never an argument;
  the review host's readers made once by `queueing.host_readers`, shared with verdict.py, and
  loaded at a verdict call's first ask, so a broken adapter answers that call NOT DONE and never
  stops the server's start; checkouts as above, held by the guard's kit-land row
  (kitlib/guard/mcpcheckout.py); the allow rule `mcp__plugin_pm-kit_kit-land` in machine setup's
  PLUGIN_ALLOW and the managed settings; `mcp-kit-land` in the coordinator and lander role files.
  The Codex entry still refuses `kit-land`.
- **F5 Lock writes**: retired (Q3). The lock server stays read-only.
- **F6 The comfy work**: in flight and not blocked here; this design takes it as given (the shared
  shell's new parts, the servers moved onto it, kitlib/comfymcp, the `mcp-comfy` capability).
- **F7 The Codex wiring** (Codex area, after F0, F2 and the Codex records in flight): forward
  `PM_KIT_ROLE` and `PM_KIT_SESSION_NAME` in Codex mcp.json `env_vars`; add `kit-records` to the
  Codex manifest (`kit-coord` and `kit-land` join only after the Codex controller-authority work,
  through the registry, per Q2); `policy.screen` uses the capability check.
  Built: the kit servers' mcp.json entries forward `PM_KIT_ROOT`, `PM_KIT_ROLE` and
  `PM_KIT_SESSION_NAME` (`hosts/codex/adapter/content.py`, `KIT_ENV_VARS`, `kit_server`);
  `kit-records` is in the Windows mcp.json, with no `default_tools_approval_mode` (the owner's
  read-only approval decision), and Linux is not served (Q1; `WINDOWS_ONLY`); the Codex entry serves
  it (`policy.KIT_SERVED`, with host `codex` for a write's commit); `policy.screen` opens
  `kit-records`' tools to a marked role whose role file lists `mcp-kit-records`
  (`kit_write_call`), and `kit-mcp-grant` and the server's ceiling judge the call after it; an
  unmarked chat keeps the read server only. The canary's forwarding server forwards the manifest's
  `kit-records` list (`mcp_canary.FWD_ENV_VARS`), so a re-run checks it (tests/codex/test_guard.py
  `Tools`, test_content.py, test_mcp_canary.py). Observed live on Windows ("Observed by the Codex
  canary", re-run).
- **F8 Builder git tools** (after F0 confirms Q1's condition and after F7, the Codex wiring): commit
  and sync_base as typed tools for Codex builders.
  Built: the `kit-git` server (kitlib/kitmcp/git.py) with `commit` and `sync_base`, each the CLI's
  one kitlib call (`kitlib.commit.run.commit`, `kitlib.syncbase.sync`), so a tool and its CLI give
  the same code and lines (tests/kitmcp/test_git.py); the checkout through
  `server.linked_worktree`; the `mcp-kit-git` grant in the worker, weak-worker, senior-worker and
  strong-worker role files; the guard's kit-git arm in `kit_grant` (`rolepolicy._git_grant`: a
  no-edit mode is refused, read from the roles table and the role file whether or not role_policy
  is on; the checkout arm, `mcpcheckout.refusal`, holds `checkout` to a linked worktree of the
  session's repository, `jail.sibling`); the
  allow rule `mcp__plugin_pm-kit_kit-git` (`PLUGIN_ALLOW`; the managed settings line by owner
  approval); on Codex, `kit-git` in `policy.KIT_SERVED` and the Windows mcp.json only. Not yet
  observed: a live Codex session's `kit-git` call.
