# Kit MCP design

Low-level design of `kitlib/kitmcp`, the kit's own MCP servers, and their entries `mcp/kit_server.py` and `hosts/codex/shell/mcp/kit_server.py`. The high-level design is ARCHITECTURE.md ("Layers": apps) and docs/mcp-port.md, which win on a conflict.

## Contract

- **One Server, one tool module per server.** `kitmcp.SERVERS` names each built server and its tool module; today only `kit`, the read tools (`kitmcp.read`). Every name is a `kitlib.host.content.KIT_SERVERS` name; the write servers (`kit-records`, `kit-coord`, `kit-land`) have capabilities but no module yet.
- **A tool calls what its CLI calls.** Each handler checks its arguments, then calls the kitlib function the CLI calls, with the arguments the CLI would pass, and returns that function's lines and exit code. No tool holds logic of its own; kitlib imports inside a handler stay lazy, so `initialize` and `tools/list` load almost nothing.
- **No identity argument.** The session name is read once, when the Server starts, from `kitlib.host.sessionmark.SESSION_NAME_ENV` (None when unset or empty) and handed to every handler. A subagent's calls run in its session's server process (INFERRED; docs/mcp-port.md "Long runs"), so the name is the session's, never the subagent's. No schema has a `session`, `role` or `branch` property; the branch a tool looks at is `ref`.
- **Every tool takes `checkout`**: absolute, judged by its real path, a git work tree; its top level is what the handler gets (`server.checkout`). The read tools never fetch.
- **Read only.** Every `kit` tool is annotated `readOnlyHint: true`. The `kit` server is open to every caller: Claude grants it as the `mcp-kit` capability in every role file; Codex's `policy.screen` opens `mcp__kit__<tool>` for exactly the names in `read.TOOLS` (`kit_read_call`). Neither host asks before a read: Claude's allow rule `mcp__plugin_pm-kit_kit` (machine setup's `PLUGIN_ALLOW` and the managed settings; INFERRED: it matches the `kit` server by exact name, not the write servers by prefix), and on Codex `default_tools_approval_mode = "approve"` on the `kit` entry (the owner's read-only approval decision; not verified from a plugin mcp.json). The write servers are the guard's `kit-mcp-grant` (docs/guard-rules.md): a role whose role file does not list the server's capability is refused its tools, the owner's own session excepted.
- **The entry** boots the kit (`boot/kitboot.py`) before it imports kitlib, takes one argument, a `SERVERS` name, and refuses any other (or none) on stderr with exit 2. stdout carries only the protocol.

## Packages and files

| Path | Holds |
|---|---|
| `kitmcp/__init__.py` | `SERVERS`, `tool_module(name)` |
| `kitmcp/server.py` | `Server` (tool list, `call`, `handle` over `mcpwire.dispatch`), `checkout`, `result`, `refusal`, `tool_error`, `split_instead` |
| `kitmcp/read.py` | The 18 read tools: `TOOLS` (description and schema each), `READ_ONLY`, `INSTRUCTIONS`, one `t_<name>(args, session)` each |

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

`tests/kitmcp` (each tool's call and error result, the server contract, the entry as a process); `tests/codex/test_content.py`, `test_entries.py` and `test_guard.py` (the Codex manifest, entry and screen).

## Reference

docs/mcp-port.md ("Servers and tools", "Shared wiring and results", F1), docs/modules/base-design.md (the wire, `mcpwire`).
