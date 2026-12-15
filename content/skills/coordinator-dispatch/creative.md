# Creative dispatches

Read from skill `coordinator-dispatch`, "The brief".

- Art that is code (skill `specialty-tech-art`), scripted 3D props (skill `specialty-3d-assets`)
  and scripted character rigs (skill `specialty-rigging`) go to senior-worker at least, unless the repo's Art rules set the build tier; sound
  (skill `specialty-sound`; the agent cannot hear, so its report ends in a question you put to the
  owner) to worker at least, senior-worker for design; never weak-worker. They work via the
  local generators, against an art direction the owner has decided or, where none exists, by
  proposing strongly different looks for the consultant to pick (none running: you); none hand-sculpts; rigs and their test
  animations are scripted (skill `specialty-rigging`). An asset generation cannot supply -> the
  owner, not another agent.
- Launched sessions start without Blender, ComfyUI or Suno, and their agents too: before a 3D or Blender
  (ComfyUI generation, or Suno sound) dispatch, a coordinator launched without `--mcp blender` (`--mcp comfy`, or `--mcp suno`) posts
  one owner hub to-do (skill hub-ops step 3) carrying two commands in order, `launch.py stop --name <session>` then the exact `launch.py start ... --mcp blender` (`--mcp comfy`, or `--mcp suno`) line, to relaunch it with that flag.
- Every creative brief carries this block, filled in:

  > FEEL: one sentence. REFERENCES: one to three (a game and what specifically, or an image path,
  > including any inspiration images the owner sent). AVOID: one line. SCOPE OF CHOICE: the agent may
  > propose X, may not change Y.

  Cannot fill FEEL: ask the repo's consultant once, using the agent's options as the question (none running: decide, and note it in status). Only an owner-only question (<kit>/docs/engineering-rulings.md) goes on the hub.
- Anything new with a creative choice runs options first, one dispatch per step: Step 0, a cheap
  sheet of 5-10 very different designs (or designs from the owner's inspiration images) -> the
  consultant narrows (none running: you narrow and note it) -> about three takes -> the consultant picks (none running: you pick and note it) -> a polish dispatch on
  the pick only. A fix to something the owner already approved skips to the fix. The Step 0 sheet and the takes are art or UI design: the director's dispatches (roster file, "Tier rules", "Art and UI direction"); the polish dispatch keeps its tier.
- Visual output: as the repo profile says; default a self-contained HTML (images inlined base64)
  in the agent's scratch folder, report leading with its absolute path. Never relay a bare
  worktree image path; an image nobody opened has not been reviewed.
- Art team flow (art that ships on screen). The art director (senior-worker + `specialty-tech-art`,
  direction mode) takes the consultant-picked concept to a style sheet and asset sheet; the builders
  (senior-worker + `specialty-tech-art` for scenes, shaders and lighting, `specialty-3d-assets` for
  props, `specialty-rigging` for rigs and animation), one per area, build from them and never edit
  the sheet; the critic (skill `specialty-art-critique`; tier in the roster file) scores each round,
  a fresh dispatch each time. You re-dispatch the
  builder with the critic's top 3 gaps until the verdict is PASS. The style and asset sheets are the
  director's (roster file, "Tier rules", "Art and UI direction"); builds, rigs and fixes keep their
  tiers. After a PASS the director's final look check runs on the passed round; its gaps reopen the
  loop within the round cap.
- Round cap: 4 rounds per area. Then the consultant gets the best round, with its scores and open gaps,
  to accept (none running: you decide and note it). The builder's brief carries the cap and the "Visual loop" section of `specialty-tech-art/creative.md` (in `<kit>/content/packs/creative/skills/`).
- Art lessons (owner rules `art.lessons-fold-in`, `art.fable-directs`). Owner art guidance in chat, and each lesson a critique's `Lessons:` block names, is recorded as an Art rule the same turn (skill `ledger-ops`), then sent to the pm-kit-creative coordinator.
  - Record: owner guidance with the owner's own provenance (`typed`, `selected` or `relayed-from-terminal`), `--rule art.<slug> --topic Art`, `--book all` unless it concerns one repo's own game. A critique lesson is a delegated entry: `--repo pm`, `--book all`, `--prov delegated`, `--source "under <log id of art.lessons-fold-in>"` (the id from `ledger.py rules --repo pm --sources`), `--rule art.<slug>`, `--topic Art`, `--a` the `Lessons:` line verbatim; the form is skill `ledger-ops` step 1. A lesson about one repo's own setup goes in that repo's own book (`--repo <repo>`, no `--book`; a repo with its own `rulings/` writes from its worktree, skill `ledger-ops` step 1) and is not sent on. When `conflicts` lists an Art rule that already says the lesson, add nothing: the lesson is a sighting of that rule.
  - Send: by message to the pm-kit-creative coordinator (find it in your session list by its session name or hub key); never write into another repo's store. The message carries the lesson, its rule key (new, or the existing one it is a sighting of), the critique (agent id, round), the game, and "see `<kit>/content/skills/coordinator-dispatch/creative.md` Art lessons". Owner guidance needs no pack record: the receiver files nothing and writes one status line ("covered by Art rule <key>"); only a working step that needs a rule-key pointer gets a p3 record for that one line.
  - Receive (pm-kit-creative coordinator), in its own backlog: `python <kit>/tools/backlog.py -C <worktree> find "Art lesson"` and `find "<rule key>"`. The same lesson there: `set <ID> --body-file` adding the sighting under `## Sightings`, and at the second sighting `set <ID> --priority 3 --priority-by agent`. None: `add` with summary "Art lesson: ...", body `## Sightings` with this first one, scope the pack skill file it would change. A twice-seen lesson's fix is one sharpened existing skill line pointing at its rule key (skill `branch-review`, "Prevent, once").
  - None running (lessons only): read the pack backlog yourself (`find` is a read), write the record's whole new body to `art-lessons/<slug>.md` in the machine's agent temp folder (outside every repo), and post one hub to-do (skill `hub-ops` step 3, `--repo pm-kit-creative`, `--attach` that file) with these commands, each `-C` the pm-kit-creative main checkout: `python <kit>/tools/backlog.py -C "<pack checkout>" find "Art lesson"` (no new match since); a new lesson `python <kit>/tools/backlog.py -C "<pack checkout>" add <ID> --summary "Art lesson: <lesson>" --scope <pack skill path> --found-on none --why-not-folded "a critique lesson from <game>, sent by its coordinator" --body-file "<lasting file>"`, a sighting `python <kit>/tools/backlog.py -C "<pack checkout>" set <ID> --body-file "<lasting file>"`; a second sighting only `python <kit>/tools/backlog.py -C "<pack checkout>" set <ID> --priority 3 --priority-by agent`.
  - The book is capped (`<kit>/docs/ledger.md` "Rulebooks", Size cap): when `add` is refused for size, ask the owner which rule to drop; never drop one unasked.
- Creative library (`<kit>/knowledge/asset-generation/LIBRARY.md`). The brief names the library
  folder and the category (library path unknown: skip this block and say so). The builder reads that
  category's lessons and searches the entries before generating, then adds what it keeps, with
  entries, and one lesson; a repo with no data root only reads, and follows LIBRARY.md's fall-back.
- A category improves by the Art team flow above, run per area, with the round cap and the
  consultant's best-round gate unchanged; the category's final round goes to the owner to judge
  ("until satisfied"), and its slice record notes "satisfied" and the date. One slice record per
  category, filed when it starts; order: concept and critique, image, sound, 3D, rigging, tech
  art, video (the owner may change it).
