"""kit_server.py <server>: one of the kit's own MCP servers as Codex's stdio MCP server (mcp.json;
docs/mcp-port.md; kitlib.kitmcp). The one argument is a kitlib.kitmcp.SERVERS name Codex serves
(ON_CODEX, hosts.codex.adapter.policy.KIT_SERVED: the read server, kit-records and kit-git;
kit-coord and kit-land reach Codex only through the controller registry, docs/mcp-port.md "Owner
decisions" Q2, F7); a name that is not built, not served on Codex, or none, is refused on stderr
with exit 2. The server is Codex's (host='codex'), so a write's commit names Codex. It boots the
kit before importing kitlib (boot/kitboot.py of the export or checkout it sits in, or PM_KIT_ROOT,
verified) and exits on a kit that fails that check.
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..', '..', '..', '..', 'boot'))  # the kit's own boot/kitboot.py
import kitboot                                                       # noqa: E402
kitboot.boot()                                                       # the kit, checked, before kitlib

from kitlib import kitmcp                                           # noqa: E402
from kitlib.kitmcp.server import Server, serve                      # noqa: E402
from hosts.codex.adapter.policy import KIT_SERVED as ON_CODEX       # noqa: E402


def main(argv):
    built = sorted(set(kitmcp.SERVERS) & set(ON_CODEX))
    if len(argv) != 1 or argv[0] not in built:
        sys.stderr.write('kit_server.py: name one built kit MCP server (%s); got %s%s\n'
                         % (', '.join(built), ' '.join(argv) or 'none',
                            ' (not served on Codex yet: docs/mcp-port.md "Owner decisions" Q2)'
                            if argv and argv[0] in kitmcp.SERVERS else ''))
        return 2
    server = Server(argv[0], host='codex')
    rfile, wfile = sys.stdin.buffer, sys.stdout.buffer
    sys.stdout = sys.stderr             # a stray print must not corrupt the protocol stream
    serve(server, rfile, wfile)
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
