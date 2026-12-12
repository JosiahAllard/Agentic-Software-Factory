# Creative library

One folder for the whole machine, so overlapping projects reuse an asset or a lesson instead of
generating it again. The owner names its path in each brief (`<library>`); the kit holds no path.
A repo can write it only if its `.kit.json` `guard.data_roots` has an `add-only` entry for it
(an owner change). Reading needs nothing.

## Layout

```
<library>/<category>/<name>.<ext>        the asset
<library>/<category>/<name>.<ext>.json   its entry
<library>/lessons/<category>/<YYYYMMDD>-<slug>.md
```

Categories: `concept`, `image`, `sound` (music and sound), `3d`, `rigging`, `techart`, `video`;
lessons also have `critique`. The folders are made once by the owner. **Never mkdir there**: the
root is add-only (new files only, never an overwrite or a delete), and a new category is an owner
to-do. `<name>` is `<slug>-<YYYYMMDD>`; a clash is refused, so pick another.

## An entry

A new `.json` file, never a straight `cp -n` of comfy_gen's sidecar: start from the sidecar (or
write the same flat keys by hand for a Blender, synth or Suno asset), set `file` to the library
name, and add what the tool cannot know.
- Required: `file`, `category`, `summary` (one line, the words a search will use), `tool`,
  `model` (a script's path, or `none`), `licence`, `source_repo`, `generated` (date).
- `licence` is MODELS.md's value. `CHECK: see knowledge base` and any free text are written `unknown`.
- An attribution-required asset (CC BY, Suno and the like) also needs `author`, `source_url` and
  `attribution` (the text to ship). A Suno clip puts its id in `clip_id`.
- `reference_only: true` when the model is under MODELS.md "Reference-only models". The library
  never says an asset may ship: each repo's asset policy decides.
- When known: `prompt`, `seed`, `settings`.
- `scores` when the asset was critiqued: the `axes` block of its `art_score.py` result and the
  critic's verdict (`PASS` or `ITERATE`).

## Search, reuse, add

- Search: Grep your words in `<library>/<category>/*.json`; read `<library>/lessons/<category>/`
  first.
- Reuse: `cp -n` the asset into the repo's own asset folder and write the repo's ATTRIBUTIONS row
  from the entry (with author, source_url and attribution when present).
- Add: `cp -n` the asset into `<library>/<category>/`, then write its entry (above) as a new
  `.json` beside it.

## Lessons

One file per lesson. Body: README rule 5's keyword line; promotion per README rule 5.

A critique lesson (`lessons/critique/`) records, per axis, how often the critics moved the measured
band (an axis moved often has its band in `rubric.json` mis-set), and whether each gap judged
closed also moved its number across its target edge.

Fall-back: a repo without the data root writes the same line to its `docs/ops/assets.md` and
copies those lines across when it gets the root. Work in a folder that is not a kit repo ("Lights
come on", "Project Fuse") keeps its output and a lesson file in that folder; the owner's seeding
pass, run from a repo that has the root, catalogues both.
