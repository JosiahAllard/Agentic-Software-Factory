"""The kit's own MCP servers (docs/mcp-port.md; docs/modules/kitmcp-design.md): the kit's tools as
MCP tools, each calling the kitlib function its CLI calls, over the kitlib.mcpwire shell.

  server.py   Server(tools), the one server over a tool module: the session (and, for a write
              server, the role's ceiling) read once at start, the error results, refusal(exc),
              checkout(args) and the worktree check (linked_worktree)
  read.py     the `kit` server's read tools (F1): TOOLS and a handler per tool
  coord.py    the `kit-coord` server's coordinator tools (F3): worktree_new, worktree_remove,
              design_review_publish
  records.py  the `kit-records` server's backlog writes (F2): backlog_add, _pull, _set, _block,
              _unblock, _release, _close, _retire, through kitlib.backlog.write
  git.py      the `kit-git` server's builder writes (F8): commit and sync_base, through
              kitlib.commit.run.commit and kitlib.syncbase.sync
  land.py     the `kit-land` server's landing tools (F4): verdict_add, verdict_carry, land_submit,
              land_result, gate_run, gate_result, through kitlib.landing and kitlib.gate.detached

The server names are kitlib.host.content.KIT_SERVERS, never restated here. SERVERS maps each name
that is built to its tool module's import path; a KIT_SERVERS name it does not hold is not built
yet, and mcp/kit_server.py refuses it (exit 2). A tool's name on a host is
kitlib.lockmcp.tool_prefix(host, server=<name>) + the tool.
"""
import importlib

SERVERS = {'kit': 'kitlib.kitmcp.read', 'kit-coord': 'kitlib.kitmcp.coord',
           'kit-records': 'kitlib.kitmcp.records', 'kit-git': 'kitlib.kitmcp.git',
           'kit-land': 'kitlib.kitmcp.land'}


def tool_module(name):
    """The tool module of the built server `name`; KeyError when SERVERS has no such server."""
    return importlib.import_module(SERVERS[name])
