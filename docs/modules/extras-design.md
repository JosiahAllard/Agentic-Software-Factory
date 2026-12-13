# Extras design

Low-level design of `kitlib/blendermcp`, `kitlib/comfymcp` and the `optional/` packages. The high-level design is ARCHITECTURE.md ("Layers": apps, Optional) and wins on a conflict.

## Contract

- **`optional/` is installed on demand.** The core never imports it (`tests/host/test_layering.py`), and the kit works with none of it. An optional package may import `kitlib`; it follows the same rule as an entry point.
- **The Blender MCP bridge** (`blendermcp`) gives an agent a live headless Blender of its own. Each Blender is booked through the machine lock, started on its own port, driven through the pinned Blender Lab MCP add-on, watched, and closed. The tools that run Python or write files are refused to the no-edit roles.
- **The ComfyUI MCP server** (`comfymcp`) runs `optional/comfy/comfy_gen.py` as a child per tool call; comfy_gen books the machine lock for each generation. The server is given the script's path and never imports it. Its generating tools are refused to the no-edit roles.
- **`blendermcp`, `comfymcp` and `optional/comfy/` belong to the creative pack.** Every import, script and name they share with the core is listed in `content/packs/creative/interface.json`, and the core imports none of them (docs/content.md "The pack's interface").
- **The agent bridge** (`optional/bridge/`) is agent-to-agent messaging: a core, a service, an MCP front end, and one half per host under `optional/bridge/hosts/<name>/`. A host name appears there and in its peer list, nowhere else in the bridge.
- **`optional/loadnode/`** is the forced command a load node runs. **`optional/procwatch/`**, **`optional/agenttemp/`** and **`optional/usage/`** are small scheduled helpers. **`optional/comfy/`** drives a local image generator through the lock.
- Anything heavy an extra starts goes through the machine lock like any other run.

## Packages and files

| Path | Holds |
|---|---|
| `blendermcp/addon.py`, `instance.py`, `wire.py`, `codes.py`, `server.py` | Which Blender and add-on; the booked instances; the add-on's socket protocol; the snippets sent in; the MCP server |
| `comfymcp/server.py` | The ComfyUI tools: argument checks, the comfy_gen command line, the child run and its ceiling, the results |
| `optional/bridge/` | Core, service, MCP front end, host halves, `peers.json` |
| `optional/loadnode/`, `procwatch/`, `agenttemp/`, `usage/`, `comfy/` | One helper each |

## State

A Blender instance lives as long as its lock booking. The bridge keeps its own message store. Nothing here writes the kit's data.

## Errors

An extra that is not installed is reported as not installed; no core tool fails for its absence.

## Adding to it

A new optional package: a folder under `optional/` that imports `kitlib` and is imported by nothing in it. If the core must know of it, the core gets a seam (a config key, a registry entry), never an import.

## Tests

`tests/blendermcp`, `tests/comfymcp`, and each optional package's own tests.

## Reference

docs/blender-mcp.md, docs/comfy-mcp.md, optional/bridge/README.md, docs/load-nodes.md, docs/machine-setup.md ("Extras").
