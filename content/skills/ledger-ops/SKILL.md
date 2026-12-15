---
name: ledger-ops
description: Use as a coordinator when you record an owner standing rule or a delegated call with <kit>/tools/ledger.py add, especially one that supersedes an earlier entry. Gives the one bare call per entry, where it writes (ledger_dir or the repo's own rulings/), and the --supersedes rules.
---

# Ledger operations

Coordinator's skill. Format, verbs: `<kit>/docs/ledger.md`. An owner standing rule goes through `add --rule` (design rules: the design docs); an entry without `--rule` is only for delegated calls and owner run orders (<kit>/docs/delegations.md); one-off answers (a go, a hold, a one-case no) get no entry (the hub answer or the record it concerns keeps it).

1. One entry = one bare call per shell call: `python <kit>/tools/ledger.py -C <worktree> add --repo <repo> --prov <typed|selected|relayed-from-terminal|delegated> --q "<question>" --a "<answer>" --decides "<one line>" --source "<where given>" [--supersedes <id>] [--rule <key> --topic <T> --checked <hash>] [--book <name>]`. Run `conflicts` first for the hash (else exit 2). No heredoc, script, `cd`, pipe, chaining, second `add`; no file flag: long text in quoted values, whole answer in `--a`. Decides over 400 chars warns.
   - Repo with its own `rulings/rules/<repo>.md` in its checkout: the call writes `<worktree>/rulings/` (a main checkout, `--commit` and `--push` are refused); commit `rulings/` with commit.py and land the branch. The same for `retire`, `rule-drop`, `rule-set`.
   - Any other repo: the call writes its file in `ledger_dir`; add `--commit` or `--push` as needed.
2. Never guess an id: from `add` output, `grep "<text>"` or `show <id>`.
3. `--supersedes <id>`: earlier entry, same repo file (with `ledger_dir`, also the frozen file, read only). Else `REFUSED: ... not an earlier entry`. Fix the id once; another repo's file: record there (`--repo`), or drop `--supersedes`, say so in Decides.
4. Old entry stays. `retire <id> --class superseded --why "<why>" --by <new id>` tombstones a repo-file entry; frozen-file retire refused.
5. `--repo all` refused with `ledger_dir` set: the log entry goes in `--repo pm`, and `--book all` makes the rule shared. Provenance = owner's own words, or `delegated`, which needs Source `under <id>` or `under hub:A-nnn`. A `--book all` rule takes its `--checked` hash from `conflicts --repo all` (`conflicts` has no `--book`; `--repo pm` hashes book pm, and `add` refuses it as stale). `REFUSED:` on substance is final (skill backlog-ops "Refusals"); a usage error (exit 2): fix once.
