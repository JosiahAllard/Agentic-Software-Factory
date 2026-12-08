"""comfy_server.py: the ComfyUI MCP server (kitlib.comfymcp) as Codex's stdio MCP server (mcp.json;
docs/comfy-mcp.md). Takes no arguments. Each tool is one run of the kit's
optional/comfy/comfy_gen.py, four folders above. It boots the kit before importing kitlib
(boot/kitboot.py of the export or checkout it sits in, or PM_KIT_ROOT, verified) and exits on a
kit that fails that check. Codex's guard (hosts/codex/adapter/policy.py) refuses every call of the
comfy_* tools for now, as it does blender's, so a Codex session can list them but not use them.
"""
import os
import sys

KIT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', '..', '..')
sys.path.insert(0, os.path.join(KIT, 'boot'))                        # the kit's own boot/kitboot.py
import kitboot                                                       # noqa: E402
kitboot.boot()                                                       # the kit, checked, before kitlib

from kitlib import mcpwire                                          # noqa: E402
from kitlib.comfymcp.server import Server                           # noqa: E402

COMFY_GEN = os.path.normpath(os.path.join(KIT, 'optional', 'comfy', 'comfy_gen.py'))


def main():
    rfile, wfile = sys.stdin.buffer, sys.stdout.buffer
    sys.stdout = sys.stderr             # a stray print must not corrupt the protocol stream
    mcpwire.serve(Server(COMFY_GEN), rfile, wfile)
    return 0


if __name__ == '__main__':
    sys.exit(main())
