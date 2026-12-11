"""The lock MCP server's logic (ARCHITECTURE.md, Scheduler UI): MCP tools over kitlib.lock.api.
docs/lock-mcp.md is the contract; mcp/lock_server.py is the stdio entry point.

SERVER_NAME and OWNER_ONLY (the retired owner writes) live in kitlib.lock.names, where the guard
reads them, and the kit plugin's name in the host registry; they are re-exported here for the
server and its callers."""
from kitlib.host.registry import PLUGIN_NAME
from kitlib.lock.names import OWNER_ONLY, SERVER_NAME


def tool_prefix(host=None, plugin=PLUGIN_NAME, server=SERVER_NAME, path=None):
    """What a plugin MCP server's tool names start with on `host` (a hosts.json name; None: the
    default host): its profile's HostProfile.mcp_prefix. On Claude mcp__plugin_<plugin>_<server>__;
    on Codex mcp__<server>__ with the server's `-` written `_` (observed live)."""
    from kitlib.host import registry
    name = registry.default(path) if host is None else host
    return registry.host(name, path).profile.mcp_prefix(plugin, server)

