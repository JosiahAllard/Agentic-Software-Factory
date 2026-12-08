"""kit_server.py <server>: one of the kit's own MCP servers over stdio (docs/mcp-port.md;
docs/modules/kitmcp-design.md).

A thin entry point (ARCHITECTURE.md, Layers): it serves kitlib.kitmcp.server.Server for the server
its one argument names, a kitlib.kitmcp.SERVERS name (`kit`, the read tools; `kit-coord`, the
coordinator's). A name that is not built, or none, is refused on stderr with exit 2. The plugin
manifest (.claude-plugin/plugin.json) starts it once per server. It is Claude's entry, so it hands
the server Claude's design review reader (review(): the adapter hosts.json names,
ADAPTER.agent_review(); kitlib never imports a host) and its own host name (HOST), so the
coordinator tools' worktree folder never follows PM_KIT_HOST. It boots the kit before importing kitlib (boot/kitboot.py: the source
checkout, or the pinned release, verified), and exits on a kit that fails that check.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'boot'))
import kitboot                                                       # noqa: E402
kitboot.boot()                                                       # the kit, checked, before kitlib

from kitlib import kitmcp                                           # noqa: E402
from kitlib.kitmcp.server import Server, serve                      # noqa: E402

HOST = 'claude'     # the plugin manifest that starts this entry is Claude's


def review():
    """Claude's design review reader: its adapter, as hosts.json names it (tools/_host.py's way),
    ADAPTER.agent_review()."""
    import importlib
    from kitlib.host import registry
    return importlib.import_module(registry.host(HOST).adapter).ADAPTER.agent_review()


def main(argv):
    if len(argv) != 1 or argv[0] not in kitmcp.SERVERS:
        sys.stderr.write('kit_server.py: name one built kit MCP server (%s); got %s\n'
                         % (', '.join(sorted(kitmcp.SERVERS)), ' '.join(argv) or 'none'))
        return 2
    server = Server(argv[0], review=review(), host=HOST)
    rfile, wfile = sys.stdin.buffer, sys.stdout.buffer
    sys.stdout = sys.stderr             # a stray print must not corrupt the protocol stream
    serve(server, rfile, wfile)
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
