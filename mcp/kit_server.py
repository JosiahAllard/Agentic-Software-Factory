"""kit_server.py <server>: one of the kit's own MCP servers over stdio (docs/mcp-port.md;
docs/modules/kitmcp-design.md).

A thin entry point (ARCHITECTURE.md, Layers): it serves kitlib.kitmcp.server.Server for the server
its one argument names, a kitlib.kitmcp.SERVERS name (`kit`, the read tools; `kit-coord`, the
coordinator's; `kit-land`, the landing tools). A name that is not built, or none, is refused on
stderr with exit 2. The plugin manifest (.claude-plugin/plugin.json) starts it once per server. It
hands kit-land, whose verdict_add asks the review host's readers, the loader of hosts.json's
default host's adapter module, whose plugin this is (adapter_module(); the server makes the
verdict queue's readers over it and loads nothing at start), and kit-coord, the one server whose
tools read it, that host's design review reader (review(): ADAPTER.agent_review(), loaded at
start; kitlib never imports a host), so a broken adapter cannot stop another server's start. It
hands no host name: the coordinator tools then use the default host's worktree folder
(kitlib.kitmcp.server.host_name), never PM_KIT_HOST. It boots the kit before importing kitlib
(boot/kitboot.py: the source checkout, or the pinned release, verified), and exits on a kit that
fails that check.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'boot'))
import kitboot                                                       # noqa: E402
kitboot.boot()                                                       # the kit, checked, before kitlib

from kitlib import kitmcp                                           # noqa: E402
from kitlib.kitmcp.server import Server, serve                      # noqa: E402

def adapter_module():
    """The default host's adapter module, as hosts.json names it (tools/_host.py's way)."""
    import importlib
    from kitlib.host import registry
    return importlib.import_module(registry.host(registry.default()).adapter)


def review():
    """The default host's design review reader: ADAPTER.agent_review() of adapter_module()."""
    return adapter_module().ADAPTER.agent_review()


def main(argv):
    if len(argv) != 1 or argv[0] not in kitmcp.SERVERS:
        sys.stderr.write('kit_server.py: name one built kit MCP server (%s); got %s\n'
                         % (', '.join(sorted(kitmcp.SERVERS)), ' '.join(argv) or 'none'))
        return 2
    name = argv[0]
    server = Server(name, review=review() if name == 'kit-coord' else None,
                    load_adapter=adapter_module if name == 'kit-land' else None)
    rfile, wfile = sys.stdin.buffer, sys.stdout.buffer
    sys.stdout = sys.stderr             # a stray print must not corrupt the protocol stream
    serve(server, rfile, wfile)
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
