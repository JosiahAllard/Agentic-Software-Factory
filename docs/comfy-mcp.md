# ComfyUI MCP server

`kitlib/comfymcp/` holds a stdio MCP server whose tools run the kit's ComfyUI generator, `optional/comfy/comfy_gen.py`, one child process per call:
- `__init__.py` holds the names a manifest or the guard reads (`SERVER_NAME` `comfy`, `TOOL_NAMES`, `WRITE_TOOLS`) and imports nothing.
- `server.py` holds the tools, their argument checks and how a run becomes a result.

The stdio JSON-RPC loop, the argument check and the MCP methods are `kitlib/mcpwire`, shared by every kit MCP server. The server is given the script's path (`Server(comfy_gen, ...)`): kitlib names no `optional/` path and never imports it.

No host registers the server yet: there is no entry script, no plugin manifest entry and no role capability. Until then it is reachable only from Python (`Server(...).handle(message)`, served with `mcpwire.serve`).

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

## Known limits

- **One call at a time.** `mcpwire.serve` answers one request at a time: a long generation holds every other tool of that session, `comfy_check` included.
- **A timeout skips the on-release.** The lock runs comfy_gen's `release` only when its wrapper ends by itself, and the tree kill ends the wrapper. After a timeout VRAM is freed only when ComfyUI was in the tree (one that run started); a ComfyUI outside it keeps its models loaded until its own idle or `free`.
- **A detached spawn may escape.** Inferred, not measured: a process the generation started detached on Windows (re-parented, or outside its job) may escape the tree walk and survive the kill.
