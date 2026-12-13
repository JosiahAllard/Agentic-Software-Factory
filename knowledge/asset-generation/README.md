# Asset generation: shared knowledge base

Every agent on this machine reads this folder before generating anything and writes nothing
into it: the folder is part of the kit and read-only for agents, and session records go to the
creative library's lessons (LIBRARY.md), else the repository's `docs/ops/assets.md`. A change to a file here goes through a kit branch.

It holds what we have learnt about making game assets with the owner's local
models: what works, what does not, and how to do it well. Nothing here is specific to one
repository. Repository rules (asset policy, attribution format, art direction) live in each
repository and win over this folder.

| File | What it holds | Who writes |
|---|---|---|
| `MODELS.md` | The approved models, licences, measured speed, strengths and weaknesses | A kit branch, when a model is added or a measurement changes. Agents report it |
| `BEST_PRACTICES.md` | Distilled recipes and rules of thumb | Owner only. Agents propose a rule once it has held up at least twice in the library's lesson files or a repo's `docs/ops/assets.md` |
| `LIBRARY.md` | The shared creative library: layout, entry keys, search, reuse, add, lessons | A kit branch. Agents add assets and lessons to the library itself |

## The tool

```
python <kit>/optional/comfy/comfy_gen.py check
python <kit>/optional/comfy/comfy_gen.py up [--for SECONDS] | down
python <kit>/optional/comfy/comfy_gen.py <image|edit|rembg|upscale|to3d|music|template> --help
python <kit>/optional/comfy/render_glb.py [--grid COLS | --turnaround | --filmstrip [--frames N] [--clips A,B]]
                                          [--view front|3/4|side] [--keep-tiles] OUT.png MODEL.glb ...
python <kit>/optional/comfy/compare_sheet.py OUT.html [LABEL=]IMAGE ... [--cols N]
python <kit>/optional/comfy/blender_run.py SCRIPT.py --out DIR [--blender PATH] [-- SCRIPT ARGS]
python <kit>/optional/comfy/art_score.py CONCEPT.png RENDER.png --palette STYLE.md|#hex,... --out DIR
                                         [--name STEM] [--threshold N] [--framing centred]
python <kit>/optional/comfy/art_score.py --sheet IMAGE.png ... --palette STYLE.md|#hex,... --out DIR
                                         --name STEM [--threshold N] [--framing centred]
python <kit>/optional/comfy/motion_check.py MODEL.glb|MODEL.blend --out DIR [--clips A,B] [--feet BONE,...]
                                            [--step N] [--contact CM]
```

- It only talks to ComfyUI on this machine (`127.0.0.1:8188`; env `COMFY_URL` names another
  port). The tool starts ComfyUI itself, headless: the local install's own Python runs
  `ComfyUI/main.py` (no Comfy Desktop app, no window). Starting ComfyUI is Windows only (the
  install is Comfy Desktop's); elsewhere the tool only uses a ComfyUI that already answers.
  **Agents never ask the owner to open Comfy Desktop**; when the tool cannot start ComfyUI,
  report its message as it is.
- For an art run, `comfy_gen.py up` first: it books one local-ai machine-lock run (and the
  port), starts ComfyUI, waits for it (up to 5 minutes for a cold start) and prints the run id.
  Generating commands then use it and book nothing more. `comfy_gen.py down` when the run ends;
  the session also ends itself after 10 idle minutes, its `--for` time (default an hour), or
  when ComfyUI crashes. Without `up`, each generating command starts ComfyUI for itself and
  it stops with that command.
- `up` blocks until the session is ready: the wait for a free slot (`--lock-wait`, at most 9
  minutes) plus the start (`--ready`, default 5 minutes) plus a minute, so up to about 15
  minutes on a busy machine. Run it in the background, or wait for it; do not run `up` again
  while one is still waiting for its slot: the second one books a second run, which waits
  behind the first session for the port and, if that session ends within its `--lock-wait`,
  starts a session nobody asked for.
- A ComfyUI the owner started (it already answers) is used and left running. Something else
  holding the port is refused, by name; nothing is started beside it. Agents never install,
  download or update anything in ComfyUI.
- It takes the machine-wide GPU lock for each generating command (see below) and writes a sidecar
  `<file>.json` next to every output: model, licence, prompt, seed, settings, date and
  `generated_seconds` (time taken). Copy those fields into the repository's attribution record.
- Each command saves ComfyUI's own copies into its own folder,
  `output/agent/<YYYYmmdd-HHMMSS>_<command>_<name>/`; the tool does this itself, so
  do not set a `filename_prefix` by hand. Those copies are only a cache, and the
  owner may clear `output/` at any time. (Owner's rule.)
- **`--out` is always inside the repository the asset is for**: the worktree's
  asset folder, never a scratch or temp folder. That makes the file and its
  sidecar part of the branch as soon as it is generated. Candidates the owner
  has not picked yet go there too; delete the rejected ones on the branch before
  it lands. (Owner's rule.)
- `<kit>/optional/comfy/comfy_api.py` converts any installed ComfyUI template into an API prompt, so a new
  workflow does not need hand-building: `comfy_gen.py template --template NAME --out DIR --name STEM --print-api`.
- The Blender tools (`render_glb.py`, `blender_run.py`, `motion_check.py`) run from plain
  python: each finds Blender (`--blender`, else `KIT_BLENDER`, else `blender` on PATH, else the
  newest install in the usual folders) and runs in it under the machine lock, kind `render`, on
  this machine. Never wrap them in `machine_lock.py run` yourself, and never run Blender bare.
- `blender_run.py` runs a bpy script only once it is committed and unchanged, passes it
  `--out DIR`, and fails the run (exit 3) when the script changed or added any file outside
  `--out` that git sees. A file git ignores is not seen, and a change anything else makes in the
  checkout during the run counts as the script's, so edit nothing there while it runs.
- `render_glb.py --turnaround` renders 8 views 45 degrees apart per model; `--filmstrip` renders,
  per animation clip, `--frames` frames from one fixed camera (default side view) and then an
  onion-skin overlay of them. Both write only inside a git checkout.
- `art_score.py` compares a render with its concept image, both PNG, on a 64 by 64 grid:
  `palette_de`, the share-weighted CIEDE2000 distance of the render's dominant colours from the
  nearest style-sheet colour (the `#rrggbb` codes in the file or list); `value_diff`, the mean
  luminance difference (0 to 1), in which a transparent pixel counts as mid-grey (128), so score
  a render against a concept with an opaque or matching background; `silhouette_iou`, the overlap of the two foreground masks (alpha,
  else what differs from the border colour). It writes `<stem>_score.json`, `<stem>_diff.png` and
  `<stem>_compare.html` (concept, render, difference) into `--out`. It also measures
  `off_palette_share` (the foreground share off every style-sheet colour by hue and chroma, so a
  shaded tone stays on) and framing numbers (`edge_touch`, `components`, `fg_share`,
  `centroid_offset`, and the printed `fg_bg_dl` and `value_range`). `optional/comfy/rubric.json`,
  beside it, bands them 0-4 per art-critique axis into an `axes` block, each banded number with
  a `where` (a 3x3 region of the frame, the sides touched or a direction); the framing numbers are banded only under `--framing`.
  `--sheet` scores each image alone (a Step 0 sheet, or a concept with no render yet) into
  `<stem>_score.json` and `<stem>_sheet.html`, its tiles labelled with the bands. A score file
  names each image relative to `--out`, with its sha256, so copy the run folder whole before
  deleting it; each dominant colour carries its full ΔE (`de`, for `palette_de`) and its
  `verdict` (`in` or `off`) from the hue-chroma `test` that `off_palette_share` uses. Its docstring
  defines each number; the critic's rules for the bands are skill specialty-art-critique.
- `motion_check.py` writes `<model>_motion.json`: per clip, foot slide per contact in cm, jerk
  spikes, the share of linear keys and the worst skin gap per LOD in cm; per LOD, the triangles.
  Its docstring defines each number.

## Rules every agent follows

1. **Only approved models** (`MODELS.md`). A new model needs the owner's approval and a
   licence check first. Templates or nodes marked as API, partner or "requires credits" are
   paid cloud services and are never used.
2. **Share the machine.** Generation uses the same GPU as the game engine and render runs.
   The tool holds the GPU lock for one command at a time, or for the `up` session, so keep
   each command to one slice of about 10 minutes at most, and `down` as soon as the run ends. Do not generate during a measurement window. Batch
   generation into quiet periods when the coordinator says the machine is not busy, rather
   than interleaving it with engine and network test runs, because heavy generation slows
   those test runs.
3. **Look at every output you keep.** Read the image back, or render a 3D model with
   `render_glb.py`, and describe what you see. A validator or a file size is not a check.
4. **Generated output is a source, not a finished asset.** Say what clean-up it needs
   (cut-out, tiling, retopology, scale, pivot, materials) and do it, or hand it on.
5. **Record it.** Agents write nothing into this folder (owner's rule). Add one keyword line
   per session, failures included, as a lesson file in the creative library (LIBRARY.md), else to
   the repo's `docs/ops/assets.md`: `date | command | model | what for | result | lesson`. When a lesson has
   held up twice, propose it to the owner for `BEST_PRACTICES.md`, citing those lines or lesson files.
6. **The owner approves images before 3D.** When images are made as the starting point for
   a 3D model, publish the candidates for the owner, recommend one, and wait. `to3d` runs
   only on an image the owner has picked. (Owner's rule.)
7. **Outage stops the run.** If the generator is down (`check` fails, or a command exits 2
   with `GENERATOR UNAVAILABLE`), stop and report the outage and what was saved. Do not
   produce prompts, placeholders or a sheet of them in place of outputs.
8. **Compare side by side.** Put candidates on one labelled page with `compare_sheet.py`
   (images, or the tiles `render_glb.py --keep-tiles` writes); `render_glb.py --grid COLS`
   renders many models from one view in one sheet.
