# Config design

Low-level design of `kitlib/config`. The high-level design is ARCHITECTURE.md ("Layers", facts; "Data ownership") and wins on a conflict.

## Contract

- **`.kit.json` is a repository's whole kit configuration**, optional. `config.load` reads it and checks it whole against `config.schema`; an unknown key or a wrong type is an error with the key named. The backlog store's read alone passes `sections=` (`store_live.STORE_SECTIONS`) and reads only those sections, so a conflicted file another section names never stops it; a section not read is a KeyError. With no file, the defaults of docs/kit-json.md "With no file" apply.
- **The schema is the documentation**: docs/kit-json.md is `schema.doc_lines()`, and a test keeps the two equal.
- **Rules a branch is judged by are read from the base's committed file**, never the working tree: gate config, push rules, owner paths.
- **The work base has one reader**: `config.work_base(cfg)`, the staging branch when `"staging".branch` is set, else the main branch. A tool that means the branch work merges onto or starts from asks it, never `main_branch`; a test names every other `main_branch` read outside `config` (docs/gate-landing.md "Staging branch"). The ref to measure against has one reader too: `config.work_base_ref(cfg, root)`, `(rev, branch, note)`, which while staging is being turned on (the staging branch not yet made, `<remote>/<main>` turning no staging on) is `<remote>/<main>`, and fails closed (`rev` None) when main's setting cannot be read; the same test finds any function that resolves the work base itself. The staging setting is read from `<remote>/<main>` alone (`load_at(..., staging_from=)`), never from the branch being merged onto.
- **`config.owner`** is the one rule for owner-only paths and the owner's identity. Every tool asks it.
- **`config.policy`** reads the kit's policy from config: heavy programs, roles, the kinds table, the repo hook module.
- **The machine config** is the machine's own settings. It lives in the data repo's `.pm-kit/` folder, found through the data repo pointer (a machine registry value on Windows, a file on Linux). `.kit.json` and env never override it. The kit holds no machine path.
- **The PM-data record** says where the PM's data worktree is; `config` reads and checks it.
- **pm_start settings**: the machine config's `pm_start` section and the repositories it names are read here, by the session starts, the hub and the launcher alike.
- A test process is fenced from the real home: reading the machine config there raises `HomeFenced`.

## Packages and files

| Path | Holds |
|---|---|
| `load.py`, `schema.py`, `types.py` | Read and check `.kit.json`; every section, key, type, default and doc line |
| `owner.py`, `policy.py` | Owner paths and identity; heavy programs, roles, kinds, hook module |
| `user.py`, `pointer.py`, `copies.py` | The machine config, the data repo pointer, which kit copies would refuse a new key |
| `pmdata.py` | The PM-data record: file name, read, check |
| `pm.py` | The `pm_start` section, the known repositories |

## State

`.kit.json` (tracked, per repository); the machine config and the PM-data record (in the data repo); the pointer (machine-wide). `config` writes only the machine config keys an owner tool sets.

## Errors

`ConfigError` names the file and the key. `HomeFenced` in a fenced test. A missing pointer or an unreadable machine config is reported as such; no tool falls back to a guessed path. One key of the machine config is read by `kitlib.config.pm.section(key)`: `None` when the file or key is missing, `ConfigError` naming the file when it is there but unusable (bad JSON, not an object). A reader never turns a broken file into "no config"; an unattended caller catches the error where it reports and skips its step.

## Adding to it

A new key: one `Field` in `schema.py` with its type, default and doc line, then regenerate docs/kit-json.md. A machine fact goes in the machine config, never `.kit.json`. A key that would let a branch loosen a rule is read from the base, or does not exist.

## Tests

`tests/config`: the schema against docs/kit-json.md, every type, the pointer, the fence.

## Reference

docs/kit-json.md, docs/pm-data-branch.md, docs/machine-setup.md ("Data repo pointer").
