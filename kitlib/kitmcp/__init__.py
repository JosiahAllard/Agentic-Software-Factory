"""The kit's own MCP servers (docs/mcp-port.md; docs/modules/kitmcp-design.md): the kit's tools as
MCP tools, each calling the kitlib function its CLI calls, over the kitlib.mcpwire shell.

  server.py   Server(tools), the one server over a tool module: the session read once at start,
              the error results, refusal(exc) and checkout(args)
  read.py     the `kit` server's read tools (F1): TOOLS and a handler per tool

The server names are kitlib.host.content.KIT_SERVERS, never restated here. SERVERS maps each name
that is built to its tool module's import path; a KIT_SERVERS name it does not hold is not built
yet, and mcp/kit_server.py refuses it (exit 2). A tool's name on a host is
kitlib.lockmcp.tool_prefix(host, server=<name>) + the tool.
"""
import importlib

SERVERS = {'kit': 'kitlib.kitmcp.read'}


def tool_module(name):
    """The tool module of the built server `name`; KeyError when SERVERS has no such server."""
    return importlib.import_module(SERVERS[name])
