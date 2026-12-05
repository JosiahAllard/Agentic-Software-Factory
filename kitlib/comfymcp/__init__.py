"""The ComfyUI MCP server (docs/comfy-mcp.md): MCP tools that run the kit's ComfyUI generator,
optional/comfy/comfy_gen.py, one child process per call. comfy_gen books the machine lock for each
generation (kind local-ai, resource comfy-port:<port>) unless a live `up` session already holds the
run, and starts ComfyUI headless inside that run when it is not up. server.py holds the tools.

The names here import nothing, so a manifest or the guard can read them without the server."""

# The server's key under the plugin's mcpServers, and the name it reports.
SERVER_NAME = 'comfy'

TOOL_NAMES = ('comfy_check', 'comfy_image', 'comfy_edit', 'comfy_rembg', 'comfy_upscale', 'comfy_to3d',
              'comfy_music', 'comfy_template')
# The tools that generate: each writes files under its `out` folder (kitlib.guard.rolepolicy
# COMFY_WRITES holds the same names).
WRITE_TOOLS = TOOL_NAMES[1:]
