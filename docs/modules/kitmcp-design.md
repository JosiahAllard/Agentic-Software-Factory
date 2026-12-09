# Kit MCP design

Low-level design of `kitlib/kitmcp`, the kit's own MCP servers, and their entries `mcp/kit_server.py` and `hosts/codex/shell/mcp/kit_server.py`. The high-level design is ARCHITECTURE.md ("Layers": apps) and docs/mcp-port.md, which win on a conflict.

## Contract

- **One Server, one tool module per server.** `kitmcp.SERVERS` names each built server and its tool module; `kit`, the read tools (`kitmcp.read`), `kit-coord`, the coordinator's (`kitmcp.coord`), and `kit-records`, the backlog writes (`kitmcp.records`). Every name is a `kitlib.host.content.KIT_SERVERS` name; the other write server (`kit-land`) has a capability but no module yet.
- **A tool calls what its CLI calls.** Each handler checks its arguments, then calls the kitlib function the CLI calls, with the arguments the CLI would pass, and returns that function's lines and exit code. No tool holds logic of its own; kitlib imports inside a handler stay lazy, so `initialize` and `tools/list` load almost nothing.
- **No identity argument.** The session name is read once, when the Server starts, from `kitlib.host.sessionmark.SESSION_NAME_ENV` (None when unset or empty) and handed to every handler in a `Caller(session, review, host, environ)`, `review` being the host's design review reader the entry passes in (None: the host has none), read by `design_review_publish` alone and `host` the hosts.json name of the host the entry serves (None: hosts.json's default), never read from `PM_KIT_HOST`, and `environ` the Server's own environment, where a write tool's role check reads the mark. A subagent's calls run in its session's server process (INFERRED; docs/mcp-port.md "Long runs"), so the name is the session's, never the subagent's. No schema has a `session`, `role` or `branch` property; the branch a tool looks at is `ref`.
- **Every tool takes `checkout`**: absolute, judged by its real path, a git work tree; its top level is what the handler gets (`server.checkout`). The read tools never fetch.
- **Read only.** Every `kit` tool is annotated `readOnlyHint: true`. The `kit` server is open to every caller: Claude grants it as the `mcp-kit` capability in every role file; Codex's `policy.screen` opens `mcp__kit__<tool>` for exactly the names in `read.TOOLS` (`kit_read_call`), and to a marked role whose role file lists `mcp-kit-records`, `mcp__kit-records__<tool>` for exactly the names in `records.TOOLS` (`kit_write_call`, `content.role_lists`). Neither host asks before a read: Claude's allow rule `mcp__plugin_pm-kit_kit` (machine setup's `PLUGIN_ALLOW` and the managed settings; INFERRED: it matches the `kit` server by exact name, not the write servers by prefix), and on Codex `default_tools_approval_mode = "approve"` on the `kit` entry (the owner's read-only approval decision; not verified from a plugin mcp.json). The write servers are the guard's `kit-mcp-grant` (docs/guard-rules.md): a role whose role file does not list the server's capability is refused its tools, the owner's own session excepted.
- **The session ceiling.** For a write server the Server reads the session's role once, at start (`policy.cli_role`): the owner, or a role whose role file lists the server's capability or is `capabilities: all` (`content.role_lists`), gets its tools; any other role, or an unlisted session, is listed none and every call is `refused`. It stands beside the guard's `kit-mcp-grant`, so a host with no grant check still fails closed. The read server has none.
- **`kit-coord`** (docs/mcp-port.md F3; Claude only, Q2): `worktree_new` (`new.check_args`, then `new.create` with no wait, in the folder of `Caller.host`), `worktree_remove` (`remove.remove`) and `design_review_publish` (`verdicts.publish_design`, which returns `(lines, why)`: `record` required; the branch check, then `design_said`'s judge of the review through `Caller.review`, then the backlog write `design-approve` onto `record` under `Caller.session` and `Caller.environ`, and nothing else: no file in a git dir; a refusal writes nothing, and its Instead is `verdicts.DESIGN_INSTEAD`: the design in the record's `## Design`, a fresh analyst's review published onto the record). The worktree tools take the main checkout only; a removed or published tree must be one folder directly in this host's worktree folder (`coord._slug`, on `holders.canon`): another host's folder (refused by name, with no route: those trees are the owner's), a scratch tree, the main checkout and a path below a worktree are refused; only a registered tree outside the folders gets `worktree_remove.py` as its Instead, whose own checks decide. Annotated `readOnlyHint: false, destructiveHint: true`; allowed by `mcp__plugin_pm-kit_kit-coord`; granted to the coordinator (`mcp-kit-coord`).
- **`kit-records`** (docs/mcp-port.md F2; on Codex by mark since F7, Windows only, Q2): `backlog_add`, `backlog_pull`, `backlog_set`, `backlog_block`, `backlog_unblock`, `backlog_release`, `backlog_close` and `backlog_retire`, each one backlog.py write verb, and `ledger_add`. A handler reads its params as a `policy.Request` (`policy.request_of`: `checkout` dropped, `id` the record, `backlog_set`'s `priority`, `priority_by`, `effort`, `add_scope` and `drop_scope` to its changes, each other key a word of `policy.VERB_FIELDS`), runs `write.inputs`, opens the store as backlog.py does (`opener.open_for`, fetched, the checkout's own branch, `Caller.session`, which a pull records as `pulled_session`), then `kitlib.backlog.write.run(via='mcp')`, the one write sequence the CLI runs too: the role check (`policy.check`, the mark in `Caller.environ`), the plan, the store write and the audit line with `via: mcp`. A row only the owner may take (`policy.top_only`) is refused on this path for every caller, the owner's own session included (the owner runs `backlog.py`); the guard's `kit-mcp-grant` also refuses a subagent's call whose params could take one, before it runs (`policy.top_refusal`). The result's lines are the CLI's standard output, the audit step's NOTE or WARNING last. `ledger_add` is `ledger.py add`: its role check first, the roles.py `ledger-add` row (the leads) through `policy.role_refusal`, the text `policy.check` raises, in the handler because the ledger cannot import the backlog (a roles.py without the row refuses every role); then the checkout as `here`, `views.ledger_files`, `kitlib.ledger.write.rule_change` (how the rule words pair) and `add_entry`, the commit's host `Caller.host` (Claude's entry passes none; the Codex entry passes `codex`), else PM_KIT_HOST, else the hosts.json default (`registry.choose`; a name hosts.json lacks is usage). Known limit: the role is the mark of the session that started the server, so a subagent of a coordinator session whose role lists `mcp-kit-records` (a builder, the docs writer) passes as the coordinator. Its lines are the CLI's: the id, each `warning:`, `commit <sha>`, the push line. Annotated `readOnlyHint: false, destructiveHint: true`. The allow rule `mcp__plugin_pm-kit_kit-records` lets its tools run without a prompt; the owner, a role whose capabilities list `mcp-kit-records` (the coordinator, the builders but the helper, the docs writer) and the `capabilities: all` roles get them. MCP writes are not noted in the coordinator event log.
- **The entry** boots the kit (`boot/kitboot.py`) before it imports kitlib, takes one argument, a `SERVERS` name, and refuses any other (or none) on stderr with exit 2. stdout carries only the protocol. Claude's entry hands the Server `ADAPTER.agent_review()`; the Codex entry serves the read server and `kit-records` (`ON_CODEX`, `hosts.codex.adapter.policy.KIT_SERVED`; `kit-coord` and `kit-land` only through the controller registry, Q2) and names its host, `codex`, for a write's commit. Codex's mcp.json forwards the session's mark and name to both (`KIT_ENV_VARS`), and lists `kit-records` on Windows only (docs/mcp-port.md Q1, F7).

## Packages and files

| Path | Holds |
|---|---|
| `kitmcp/__init__.py` | `SERVERS`, `tool_module(name)` |
| `kitmcp/server.py` | `Server` (tool list, `call`, `handle` over `mcpwire.dispatch`), `Caller`, `ceiling`, `checkout`, `result`, `refusal`, `tool_error`, `split_instead` |
| `kitmcp/read.py` | The 18 read tools: `TOOLS` (description and schema each), `READ_ONLY`, `INSTRUCTIONS`, one `t_<name>(args, caller)` each |
| `kitmcp/coord.py` | The 3 coordinator tools (F3), `_main` and `_slug` |
| `kitmcp/records.py` | The 8 backlog write tools (F2), their schemas from `policy.VERB_FIELDS`, `_write`; `ledger_add` and its role check `_ledger_refusal` |

## Results and errors

An ok result is `{ok: true, code, lines}`: the CLI's exit code and its output lines, a non-zero code included (`landed`'s NOT LANDED, `worktree_paths`' REFUSED lines with code 2). An error is `{ok: false, error: {code, message, field, instead}}` with `isError` true; `instead` is the text after the source's `Instead:`, '' when it has none.

| Source | Code |
|---|---|
| argument types and enums (`mcpwire.check_args`), array items | `invalid` |
| a bad or missing `checkout` | `bad-checkout` |
| a bad rev, a usage error of the shared function; backlog Usage, ledger Usage | `usage` |
| backlog NotFound | `not-found` |
| backlog Failure, ledger Failed (its warnings first), modulemap MapError ("NOT CHECKED: ...") | `failed` |
| any other backlog Refusal, ledger Refused, kitlib.config ConfigError ("kit configuration: ..."), `land_queue`'s REFUSED outcome | `refused` |
| offer.PartitionError | `partition` |
| an unknown tool | `unknown_tool` |
| anything else (with a short trace) | `internal` |

backlog Ended is no error: the result is ok, its last line `ENDED: ...`, as the CLI prints it. `call` never raises.

## Adding to it

A new tool: a `TOOLS` row and a `t_<name>` handler over an existing kitlib function (move the CLI's logic into kitlib first). A new server: a `SERVERS` row naming its module, a `KIT_SERVERS` capability, and each host's manifest and grant.

## Tests

`tests/kitmcp` (each tool's call and error result, the server contract, the ceiling, `kit-coord`'s refusals, `kit-records`' writes on a temp store and its owner-row refusal, the entries as processes); `tests/backlog/test_write.py` and `test_policy.py` (the shared write and the request mapping); `tests/codex/test_content.py`, `test_entries.py` and `test_guard.py` (the Codex manifest, entry and screen).

## Reference

docs/mcp-port.md ("Servers and tools", "Shared wiring and results", F1, F2, F3), docs/modules/base-design.md (the wire, `mcpwire`).
