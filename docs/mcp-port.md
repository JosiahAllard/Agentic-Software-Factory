# The kit's tools as MCP servers

This is the design for serving the kit's own tools (backlog, ledger, worktrees, verdicts, landing, the
gate and the read tools) as MCP servers, so an agent calls a typed tool instead of a shell line. Record
KIT-MCP-PORT-DESIGN. Nothing here is built yet; the follow-up records at the end build it. A fact that
was not observed on a host is marked INFERRED and listed under "Not verified".

## Why

- The guard judges a shell line by parsing its text, and that gives false refusals. Codex sessions
  hit them on FileStream, here-strings and `--help` on an owner verb. Claude hits the same class: a
  senior-worker's `machine_lock.py --help` was refused by rule role-lock.
- Codex cannot write the kit's bookkeeping into `.git` (refs/backlog, a linked worktree's git dir)
  from its sandbox.
- A typed tool call gives the guard structured fields instead. On Codex the server process may run
  outside the session's sandbox (INFERRED; the canary F0 settles it), so it could make the `.git`
  writes. That is also the main new risk (owner question Q1).

## Invariants

- **Identity never comes from tool arguments.** It comes only from what the host sets and the model
  cannot change: the session's launch mark (`PM_KIT_ROLE`) and session name
  (`sessionmark.SESSION_NAME_ENV`, `PM_KIT_SESSION_NAME`), both read once at server start as
  mcp/hub_server.py reads the mark, and the per-call PreToolUse payload (`agent_id`, `agent_type`).
  No tool takes a `session` or `role` argument: what `backlog.py --session` and `verdict.py --session`
  take today, a tool takes from the server's environment.
- **Parity, no escalation.** An MCP tool refuses at least what the CLI path plus the guard refuse for
  the same caller and the same operation, because it calls the same kitlib function the CLI calls
  ("The shared operation"). The one deliberate difference is Codex sandbox reach (Q1).
- **No owner-only operation is a tool**, following docs/lock-mcp.md and docs/hub-mcp.md "The owner's
  tools": owner flags (`--owner-*`), retarget and migrate, lock holds, division and game,
  `gate.py allow`, machine setup, plugin refresh and launch. No owner-level row (a row
  `policy.top_only` names) is served over MCP to anyone, the owner included: those stay CLI-only, and
  the guard and the server each refuse them. No tool writes an owner path.
- **Independent checks.** Each grant is held by checks that do not trust each other:

  | host, caller | (a) host tool list | (b) guard per call | (c) server ceiling |
  |---|---|---|---|
  | Claude session (owner or marked) | session settings: `_plugin_deny(server)` in SESSION_CUT, minus the role's capabilities; `launch.py --mcp` | kit guard: its matcher includes `mcp__.*`, and an `mcp__` call fails closed when the kit cannot boot or import (docs/guard-hooks.md "Go-live", docs/guard-core.md "Unguarded tools") | session mark |
  | Claude subagent | its rendered `tools:` line, from its capabilities | kit guard, role from `agent_type` (`rolepolicy.role_of`) | its session's mark, not its own role |
  | Codex marked session | none per role (agent TOMLs carry no tool list); mcp.json lists the servers | `policy.screen` by tool name | the mark, once F7 forwards it |
  | Codex unmarked chat | none | `policy.screen` | unowned: read server only |

  (b) exists only where the guard's PreToolUse entry is installed: the machine's managed settings,
  else each account's own settings (docs/guard-hooks.md "Go-live"). Where managed settings are missing
  and an account has no entry, (c) is the only server-side check, so the session ceiling never relies
  on (a) or (b). A subagent is then held by its rendered `tools:` line alone. That is where the CLI
  path stands too: under the owner ruling of 2026-12-02 a subagent's CLI writes are judged as its
  session's.
- **Fail closed.** The session role is `policy.cli_role` (kitlib/backlog/policy.py:246-249): a mark
  wins first (`roles.role_of(mark)`; an unknown mark is unlisted); with no mark, the owner, unless
  `policy.unowned` finds a non-owner ancestor (an unmarked Codex chat, a Claude session under a Codex
  ancestor), which is unlisted. The session ceiling per role:
  - the owner: every kit server, minus the owner-level rows;
  - a role file with `capabilities: all`: every capability, every `mcp-kit-*` included;
  - any other role: the servers its capabilities list;
  - unlisted, or a capability list that cannot be read: the read server and nothing else.

  If `policy.unowned` cannot see a Codex ancestor from the server process, an unmarked Codex chat
  falls back to the owner. That risk is not observed either way; F0 checks it.

## Servers and tools

| server | tier | tools (initial) | granted to (roles.py groups, as capabilities) |
|---|---|---|---|
| `kit` | read | doc_find, doc_section, doc_tools, codemap, module_map_scope, ledger_rules, ledger_list, ledger_show, backlog_next, backlog_show, backlog_find, backlog_list, preflight, landed, review_pack, branch_overlap, worktree_paths, land_queue | `mcp-kit`: every role file. Open to every caller, an unlisted one too, as the lock's read tools are |
| `kit-records` | bookkeeping | backlog_add, backlog_pull, backlog_set, backlog_block, backlog_unblock, backlog_release, backlog_close, backlog_retire; ledger_add (lead row) | `mcp-kit-records`: lead, builder, docs |
| `kit-coord` | lead | worktree_new, worktree_remove, design_review_publish (the pointer only, checked with `verdicts.design_go` first) | `mcp-kit-coord`: lead |
| `kit-land` | landing | verdict_add, verdict_carry (lead row), land_submit, land_result, gate_run, gate_result | `mcp-kit-land`: lead, lander |
| `machine-lock` | read | unchanged: read-only (Q3) | all |
| `hub`, `blender`, `comfy` | as today | unchanged; `comfy` is kitlib/comfymcp (KIT-MCP-COMFY), which runs optional/comfy/comfy_gen.py as a child process that books the lock | their capabilities; `mcp-comfy` goes to mcp-blender's roles, and role-blender's write refusal covers comfy |

- Landing has its own server, apart from the lead's worktree tools: the lander needs it and must not
  get worktree tools, and it is the highest-risk path.
- No lock writes are added (Q3).
- **Why a grant is per server.** The mechanisms observed today act on a whole server. Claude:
  SESSION_CUT holds `_plugin_deny(server)` (hosts/claude/adapter/content.py), `launch.py --mcp` turns
  a server on, and a capability renders as `mcp__plugin_pm-kit_<server>__*` (mcp-blender). Codex:
  `policy.screen` judges by tool name; a per-server enable in Codex's own config is INFERRED. A
  per-tool grant is INFERRED on both hosts (a Claude `tools:` entry naming one MCP tool, a Codex
  per-tool list), so the design does not rely on it. One server per tool would also mean about 40
  processes. The cost of four servers is four more Python processes per session, so kitlib imports
  stay lazy.
- Rows inside a server (ledger_add, verdict_carry) are roles.py rows, checked by the shared kitlib
  function, not by the grant.

## Caller identity per host

- **Claude.** Session role is `policy.cli_role` on the server's environment. Subagent role is the
  PreToolUse `agent_type` (`agentname.bare`, as `rolepolicy.role_of` already resolves it for MCP
  calls). The server sees only the session and the guard sees the subagent, so per-subagent grants
  live in the tool list and the guard, and the server enforces the session ceiling.
- **Codex.** The hooks carry no child identity, and children inherit the mark. A marked session cannot
  spawn agents (hosts/codex/adapter/policy.py), so the mark is the caller. Today
  `hosts/codex/shell/mcp.json` forwards only `PM_KIT_ROOT` (`env_vars`), so the Codex servers see no
  mark and no session name (INFERRED: the Codex hub server's `marked` check is then dead; F0 checks
  it). An unmarked chat under Codex is unowned, so unlisted, so read server only.
- **The Codex controller work.** On main, `RoleBindings` (hosts/codex/adapter/runtime.py) binds a
  role from native app-server metadata, and `SessionRegistry` (hosts/codex/adapter/session_registry.py)
  admits sessions. The record KIT-CODEX-CONTROLLER-AUTHORITY, in flight, keys calls by thread, turn
  and generation, and its design says marks grant no authority. An MCP `tools/call` carries no thread
  id, so the registry cannot authenticate an MCP call. So the tool table stays transport-neutral
  (`kitlib/kitmcp`): the Codex runtime broker can later expose the same tools as dynamic tools (in
  place of `pmkit_run`'s argv form), with the registry binding as the caller. On Codex,
  `kit-records` goes by mark (backlog.py already trusts the mark there), and `kit-coord` and
  `kit-land` only through the registry once that record ships. Owner question Q2 decides.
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
  - (a) the renderers: Claude's `tools:` line and SESSION_CUT. Codex has no per-role list.
  - (b) a new guard rule, `kit-mcp-grant`, always on (not behind `guard.role_policy`). The `kit` read
    server is open to every caller, as `lock_read_call` is; the capability check covers only the
    three write servers. For those it takes the role as `rolepolicy.role_of` does and refuses a server
    the role's capabilities do not list. It also refuses any structured records call whose rows
    `policy.top_only` names. Codex's `policy.screen` keeps the lock's read tools open, opens the `kit`
    read tools the same way, and applies the same capability check to the write servers.
  - (c) each server hides and refuses the tools above its session ceiling ("Fail closed").
- **Owner-level rows, refused twice.** The shared records function refuses every row
  `policy.top_only` names whenever it is called from MCP, the owner included. `policy.check` lets the
  owner through those rows, so without this an owner session with no guard entry could take one over
  MCP. The guard rule refuses them too.
- **The shared operation.** Every port first moves its CLI's check, plan, write and audit sequence into
  one kitlib function with typed parameters, which both the CLI and the tool call. The CLI keeps only
  argument parsing and printing. The first case is tools/backlog.py: `do_write`'s plan
  (`policy.check`, then the planner), the `policy.by_design_refusal` call in `main`, and catch-up's
  `policy.check` move into kitlib/backlog, and `policy.check` stops taking an argparse namespace. The
  records tool calls that function with the session's role and `via='mcp'`. The owner ruling of
  2026-12-02 (a subagent is judged as its session, except for owner-level rows) holds (Q7).

## Shared wiring and results

- **The wire.** KIT-MCP-COMFY moves blendermcp's generic server shell into `kitlib/mcpwire`
  (`ToolError`, `check_args(schema, args)`, and `dispatch(server, msg, info)` for initialize, ping,
  tools/list and tools/call), and moves hubmcp and lockmcp onto it. The kit servers are built on that
  shell and nothing else. The session-ceiling filter is policy, so it lives in `kitlib/kitmcp`, not in
  the wire (docs/modules/base-design.md).
- **The package.** New apps package `kitlib/kitmcp`: one `Server` and one tool module per server, each
  a mcpwire server. Each tool is a schema and a handler that calls the shared kitlib function and
  raises mcpwire's `ToolError`. One entry, `mcp/kit_server.py <server>` (and its Codex copy), is named
  once per server in each manifest.
- **Results.** JSON text, and the same object as `structuredContent`. A refusal is
  `{ok: false, error: {code: 'refused', message, instead}}`, carrying the CLI's REFUSED and Instead
  text, so the refusal rule of skill backlog-ops still applies.
- **Audit.** `kitlib.backlog.audit.FIELDS` (verb, id, role, session, utc, store_sha) gains `via`
  (`cli` or `mcp`). `audit_check` reads it, reports the MCP share and flags an `mcp` line with no
  session. The session is `SESSION_NAME_ENV` from the server's environment, never an argument. The
  other writes (verdicts, ledger) carry the same field where they keep an audit.
- **Long runs.** `mcpwire.serve` handles one message at a time, and on Claude a session and its
  subagents share each server process (INFERRED). A long wait inside a call would block every other
  call to that server. So `gate_run` and `land_submit` return an id at once, and `gate_result` and
  `land_result` wait at most 10 s, then return `pending` for the caller to poll again. Not the hub's
  55 s `WAIT_MAX_S`: a gate or a landing takes minutes, so a short poll costs little, while a 55 s
  wait would stall a lead's or lander's other kit-land calls. 10 s also stays well under Codex's tool
  timeout (60 s, INFERRED).
- **Checkouts in arguments.** Absolute, judged by real path, in a known repository:

  | tool | allowed checkout |
  |---|---|
  | read tools, kit-records | any work tree of the repository (the store is a ref in its common git dir) |
  | ledger_add | none (it writes the configured ledger_dir) |
  | worktree_new, land_submit | the main checkout only |
  | worktree_remove | the main checkout; the target must resolve inside the repository's worktrees folder |
  | design_review_publish, gate_run | a worktree inside the worktrees folder, never the main checkout |
  | verdict_add, verdict_carry | the main checkout |
  | land_result, gate_result | none (by id) |

  Never a token folder, a store or an owner path (the hub `_readable` precedent). The guard applies
  the write jail to the structured `checkout` field.

## Each CLI tool

A ported CLI changes: its check, plan, write and audit move into the shared kitlib function, and the
CLI keeps argument parsing and printing. Its shell-text guard rules keep guarding the CLI path. After
each port, the skills name the tool first. Every tools/*.py is named once:

| fate | tools |
|---|---|
| `kit` read tools (F1) | doc_index, codemap, module_map (scope), ledger (read verbs), backlog (read verbs), preflight, landed, review_pack, branch_overlap, worktree_paths, land (queue) |
| `kit-records` (F2) | backlog (write verbs), ledger (add) |
| `kit-coord` (F3) | new_worktree, worktree_remove, verdict (design-review pointer) |
| `kit-land` (F4) | verdict (add, carry), land (submit, result), gate (run, result) |
| already MCP | machine_lock (read tools; writes per Q3), hub (agent verbs; the owner's stay CLI) |
| candidate F8 | commit, sync_base |
| owner and machine tools, never ported | machine_setup, plugin_refresh, launch, pm_data, delegated, allow_rules, account_inventory, agent_temp_init, kit_stubs, stack_skill, worktree_sweep_task, lock_release_check, promote, pending, node, auto_tasks, stray_restore |
| dev, test and check runners, not ported now | kit_tests, pytests, redfirst, daily_full, ci_ratchet, render_content, doc_budget, forbidden, machine_paths, maint_lint, trailers, tool_deps, quality_scorecard, agent_roster, agent_view, pieces, checkout_guard, backlog_audit, coord_state |
| not commands | _host, _hub_args, kit, no_window |

## Not verified

- A Codex MCP server runs outside the session's sandbox (F0).
- Codex servers see no `PM_KIT_ROLE` or `PM_KIT_SESSION_NAME`, since mcp.json forwards only
  `PM_KIT_ROOT` (F0).
- `policy.unowned` finds the Codex ancestor from a Codex server process (F0).
- One server process per Codex session, and Codex's 60 s tool timeout (F0).
- A Claude session and its subagents share each plugin server process.
- A per-server enable in Codex's config, and per-tool grants on either host.

## Open owner questions

Q1, Q2, Q3, Q5 and Q6 go to the owner on the hub with their options, bound to KIT-MCP-PORT-DESIGN;
none is decided here. Q4 and Q7 are not asked.

- **Q1 Codex sandbox reach.** It is INFERRED that a Codex MCP server runs outside the session's
  sandbox; F0 settles that first. If it does: may kit servers write outside a Codex session's sandbox
  on its behalf? a) yes, only these typed tools, each re-checking; b) no, widen Codex's writable roots
  instead; c) no, only through the controller broker. Recommended: a.
- **Q2 Codex identity for write tools.** a) the launch mark for every tier; b) the controller registry
  only (wait for it); c) kit-records by mark (no authority beyond backlog.py's), kit-coord and kit-land
  by the registry only. Recommended: c.
- **Q3 KIT-MCP-LOCK-WRITES against "the lock MCP ships read-only".** a) keep it read-only and retire
  the record, with gate and land booking the lock inside; b) add booking-only agent verbs (hold agent,
  end); c) add run and background, which execute a command with no guard and outside the sandbox.
  Recommended: a; never c.
- **Q4** is decided by precedent and not asked: the grants are capabilities in role files, which are
  not owner paths.
- **Q5 Claude permissions and settings.** a) all servers start in every session, the read server gets
  an allow rule for every role, and write tools get allow rules per follow-up (as allow_rules does for
  land); b) cut the write servers in session settings and turn them on with `launch.py --mcp`.
  Recommended: a.
- **Q6 The auto-mode classifier.** a) no kit guidance, it judges each call; b) the owner adds guidance
  naming the kit tools. Recommended: a, until a refusal is observed.
- **Q7 The 2026-12-02 ruling over MCP**: no question unless tightening is proposed. The ruling (a
  subagent is judged as its session, except for owner-level rows) applies over MCP unchanged, because
  the tool calls the same shared function the CLI does. Judging a subagent by its own role, which the
  hook knows exactly, would change the ruling. That would be the owner's call, and it would be one
  change to both paths.

## Follow-up records

The coordinator narrows and unblocks each. Every port's Done-when includes: the CLI's check, plan,
write and audit live in one kitlib function that the CLI and the tool both call, and the CLI keeps
only parsing and printing.

- **F0 KIT-MCP-CODEX-CANARY** (proposed new; first, before Q1 is decided): a canary on Codex that
  observes whether an MCP server process is sandboxed; which environment reaches it (`PM_KIT_ROLE`,
  `PM_KIT_SESSION_NAME`, with and without `env_vars`); whether there is one server process per session;
  the tool timeout; and whether `policy.unowned` finds the Codex ancestor from the server process (if
  not, an unmarked chat is judged the owner). Observation only; it changes no host config. Codex area,
  sequenced with the Codex records in flight.
- **F1 KIT-MCP-READ-TOOLS** (after KIT-MCP-COMFY lands): kitlib/kitmcp on mcpwire's shell (it does not
  touch kitlib/mcpwire); the `kit` server and its entry; the four capabilities and their render; the
  `kit-mcp-grant` guard skeleton; the read tools; skill pointers (not hub-ops while Codex works it);
  the ARCHITECTURE.md Apps row for kitmcp, its docs/module-map.json entry, and a new
  docs/modules/kitmcp-design.md with its row in ARCHITECTURE.md's design-docs table. The Codex
  manifest names only `kit`; the three write servers join it in F7, after F0.
- **F2 KIT-MCP-RECORD-WRITES** (after F1): `kit-records`; the backlog shared operation; owner-level rows
  refused over MCP, tested in both places (the shared function, for an owner session with no guard,
  and `kit-mcp-grant`); the owner and `all` ceilings; the ledger_add lead row; the `via` audit field
  and `audit_check`; parity tests against every backlog.py REFUSED case. Codex after Q2 and F7.
- **F3 KIT-MCP-COORDINATOR-TOOLS** (after F1): `kit-coord`; checkouts as above; the pointer publish
  (one token, never kit-design-pass); main-checkout and jail parity. Claude first; Codex per Q2.
- **F4 KIT-MCP-LANDING** (after F1 and F2): `kit-land`; verdict lead rows with the session from the
  environment; submit and poll (10 s) for land and gate; lander check parity; every RESULT verdict.
- **F5 KIT-MCP-LOCK-WRITES**: per Q3. Its scope cites `kitlib/mcpwire/lock-mcp.md`, which does not
  exist (the doc is docs/lock-mcp.md).
- **F6 KIT-MCP-COMFY**: in flight and not blocked here; this design takes it as given (the shared
  shell, hubmcp and lockmcp moved onto it, kitlib/comfymcp, the `mcp-comfy` capability).
- **F7 KIT-MCP-CODEX-WIRING** (proposed new; Codex area, after F0 and the Codex records in flight):
  forward `PM_KIT_ROLE` and `PM_KIT_SESSION_NAME` in Codex mcp.json `env_vars`; add the three write
  servers to the Codex manifest; `policy.screen` uses the capability check.
- **F8 KIT-MCP-BUILDER-GIT** (proposed; after Q1): commit and sync_base as tools for Codex builders.
  Which server holds them is settled when the record is filed.
