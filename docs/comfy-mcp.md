# ComfyUI MCP server

`kitlib/comfymcp/` holds a stdio MCP server whose tools run the kit's ComfyUI generator, `optional/comfy/comfy_gen.py`, one child process per call:
- `__init__.py` holds the names a manifest or the guard reads (`SERVER_NAME` `comfy`, `TOOL_NAMES`, `WRITE_TOOLS`) and imports nothing.
- `server.py` holds the tools, their argument checks and how a run becomes a result.

The stdio JSON-RPC loop, the argument check and the MCP methods are `kitlib/mcpwire`, shared by every kit MCP server. The server is given the script's path (`Server(comfy_gen, ...)`): kitlib names no `optional/` path and never imports it.

## Hosts

The entry scripts are `mcp/comfy_server.py` (Claude) and `hosts/codex/shell/mcp/comfy_server.py` (Codex). Each takes no arguments, boots the kit (boot/kitboot.py) and serves `Server(<kit>/optional/comfy/comfy_gen.py)` with `mcpwire.serve`, the path taken from the entry's own folder. Nothing installs or starts the server outside a host session: the owner turns it on.
- **Claude:** it is in the creative pack (docs/content.md "Packs"), so the pack's plugin `pm-kit-creative` names it `comfy` in `hosts/claude/shell/packs/creative/.claude-plugin/plugin.json`, rendered from `hosts/claude/adapter/content.py` `MCP_SERVERS` and `PACK_SERVER_PLUGIN`. Its tools are `mcp__plugin_pm-kit-creative_comfy__<tool>`. A launched session starts without it, as with blender (`SESSION_CUT`); `launch.py start ... --mcp comfy` turns it on (docs/launcher.md "Session settings").
- **Roles:** the capability `mcp-comfy` goes to the roles that hold `mcp-blender` (worker, strong-worker, senior-worker, weak-worker); `capabilities: all` roles get it too, and of those the read role (consultant) keeps only `comfy_check` through the guard ("Allow rules"). analyst, test-runner and lander get no comfy server.
- **Codex:** its plugin carries it as server `comfy` in `hosts/codex/shell/mcp.json`, passing `PM_KIT_ROOT`, `COMFY_URL`, `AGENT_TEMP`, `KIT_MACHINE_LOCK` and `MACHINE_LOCK_RUN` (comfy_gen reads each). Codex's guard lets a marked session call only the lock's and the kit's read tools, so every `comfy_*` call is refused there, as blender's are (docs/blender-mcp.md "Known limits").
- **Linux:** the server is listed there too (and cut at launch on Claude), but comfy_gen is Windows only: it loads `optional/procwatch/winproc.py`, which needs `ctypes.WinDLL`. So every call, `comfy_check` included, comes back `failed` with the import error in `stderr`, not `comfy_down`: it is not an outage. Inferred from the result codes (a non-zero exit with no outage token is `failed`), not from a Linux run.

## Tools

Each schema property maps to one comfy_gen flag (`timeout_s` is `--timeout`, `lock_wait_s` is `--lock-wait`, an array repeats its flag); there is no per-tool code.

| Tool | comfy_gen command | Arguments (required in bold) |
|---|---|---|
| `comfy_check` | `check` | none. Books no lock and starts nothing. |
| `comfy_image` | `image` | **prompt**, model (`zimage`, `krea2`), width, height, count (1-8), steps |
| `comfy_edit` | `edit` | **image**, image2, **prompt** |
| `comfy_rembg` | `rembg` | **image** |
| `comfy_upscale` | `upscale` | **image** |
| `comfy_to3d` | `to3d` | **image**, engine (`trellis2`, `pixal3d`, `hunyuan3d`), faces, texture (512-4096) |
| `comfy_music` | `music` | **tags**, lyrics, seconds, bpm |
| `comfy_template` | `template` | **template**, set (`NODE.INPUT=value` each), load (`NODE=path` each) |

Every tool but `comfy_check` also takes **out** (the folder to save into), **name** (the file stem), seed, `timeout_s` (the ComfyUI job's seconds, default 900) and `lock_wait_s` (seconds to wait for the lock, 1-540, comfy_gen's own range, so nothing is coerced silently).
- `out`, `image`, `image2` and each `load` path must be absolute; a relative one is refused (`invalid`) before anything runs.
- There are no `up`, `down`, `free` or `stop` tools.

### Results

A finished run returns `{ok, exit, saved, stdout, stderr}`: `saved` lists the paths from comfy_gen's `saved <path>` lines, and `stdout`/`stderr` are the last 4000 characters of each. `comfy_check` also returns `models_missing` (its exit 3: ComfyUI answers but an approved model is missing).

A failure has `isError` true and `{ok: false, error: {code, message, field}}`. The codes, first match wins:

| Code | When |
|---|---|
| `lock` | the output carries `[machine-lock] refused`, or the exit is a lock refusal (6 busy, 8 timeout, 10 require, 11 reserved, 12 hold). It wins over an outage: comfy_gen books the lock before it reaches ComfyUI. |
| `comfy_down` | the output carries `GENERATOR UNAVAILABLE`; for `comfy_check` also exit 0 with `ComfyUI is off` and exit 2 (no local install to start). The message names `COMFY_URL` and says to report the outage, never to write placeholders. |
| `missing_models` | exit 3 |
| `no_output` | exit 5: the job finished but saved nothing |
| `failed` | any other non-zero exit, including exit 2 without the outage token (an argument comfy_gen refused) |
| `invalid` | an argument check failed; `field` names it |
| `timeout` | the run passed its ceiling (below) |
| `internal` | a bug in the server; it keeps serving |

## The lock

The server books nothing itself. comfy_gen does, per generating command: it re-runs itself under `machine_lock.py run --kind local-ai --resource comfy-port:<port> --max-wait <lock_wait_s>s --on-release release`, and starts ComfyUI headless inside that run when it does not answer. `comfy_check` books nothing.

- **An `up` session is the exception.** While a live `comfy_gen.py up` session holds ComfyUI, a command uses it and books nothing: the session's run already holds the local-ai slot and the port.
- **The ceiling.** A call may take `timeout_s` + `lock_wait_s` + 420 s (ComfyUI's cold start and slack); `comfy_check` 120 s. The child runs with stdin closed and its output in temporary files. Past the ceiling the whole tree is ended by (pid, creation time) (`kitlib.proc.process.kill_tree`): comfy_gen, the lock's run wrapper, the generation and a ComfyUI that run started. The lock drops the dead wrapper's booking. A ComfyUI the owner started is outside the tree and untouched.

## Allow rules

- **Rule `role-blender` holds the generating tools.** Every tool in `WRITE_TOOLS` writes files as the session's user and books the GPU, so the role policy refuses it to every role that edits nothing (`read`, `test`, `lander`), under any server name (`rolepolicy.COMFY_WRITES`, docs/guard-jail-roles.md "Role policy"). The refusal points to `comfy_check`, which every role may call.

## Testing

`tests/comfymcp/` runs in the gate and starts no GPU job and no real ComfyUI:
- `fakecomfy.py` is a stand-in ComfyUI HTTP endpoint on a port the test binds itself.
- `stublock.py` stands in for the machine lock (`KIT_MACHINE_LOCK`): it logs each booking and runs the command, refuses, exits a given code, or hangs with a sleeping child standing in for ComfyUI.
- comfy_gen's state, shared temp and Comfy Desktop folder are scratch folders (`APPDATA`, `LOCALAPPDATA` and the tests' fence, `KIT_HOME_FENCE`).
- The runs are Windows only, as comfy_gen is (it loads `optional/procwatch/winproc.py`); the argument and result tests run everywhere.
- Both entry scripts run as child processes: on every platform they list the tools (no comfy_gen runs); on Windows, among the runs with the scratch folders, a `comfy_check` at a dead port comes back `comfy_down` with exit 2 and comfy_gen's own `ComfyUI not reachable` line (Python's exit 2 for a script it cannot open has no such line), so each entry found the script.

## Known limits

- **One call at a time.** `mcpwire.serve` answers one request at a time: a long generation holds every other tool of that session, `comfy_check` included.
- **A timeout skips the on-release.** The lock runs comfy_gen's `release` only when its wrapper ends by itself, and the tree kill ends the wrapper. After a timeout VRAM is freed only when ComfyUI was in the tree (one that run started); a ComfyUI outside it keeps its models loaded until its own idle or `free`.
- **A detached spawn may escape.** Inferred, not measured: a process the generation started detached on Windows (re-parented, or outside its job) may escape the tree walk and survive the kill.
