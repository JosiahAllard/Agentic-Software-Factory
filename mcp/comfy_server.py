"""comfy_server.py: the ComfyUI MCP server as a stdio MCP server (docs/comfy-mcp.md).

A thin entry point (ARCHITECTURE.md, Layers): it serves kitlib.comfymcp.server over this process's
stdin and stdout, each tool one run of the kit's optional/comfy/comfy_gen.py, which books the
machine lock for a generation itself. The creative pack's plugin manifest starts it; it takes no
arguments. It boots the kit before importing kitlib (boot/kitboot.py: the source checkout, or the
pinned release, verified), and exits on a kit that fails that check.
"""
import os
import sys

KIT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(KIT, 'boot'))
import kitboot                                                       # noqa: E402
kitboot.boot()                                                       # the kit, checked, before kitlib

from kitlib import mcpwire                                          # noqa: E402
from kitlib.comfymcp.server import Server                           # noqa: E402

COMFY_GEN = os.path.join(KIT, 'optional', 'comfy', 'comfy_gen.py')


def main():
    rfile, wfile = sys.stdin.buffer, sys.stdout.buffer
    sys.stdout = sys.stderr             # a stray print must not corrupt the protocol stream
    mcpwire.serve(Server(COMFY_GEN), rfile, wfile)
    return 0


if __name__ == '__main__':
    sys.exit(main())
