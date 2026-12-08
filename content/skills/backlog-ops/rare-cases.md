# Backlog operations: rare cases

Read from `SKILL.md` when the case comes up.

## block --until

Every hold but `item:<ID>` needs one: `--on <member>` with `--until "<condition>"`: `todo:T-n done`, `question:Q-n answered`, `approval:A-n decided`, `record:<repo>:<ID> closed`, `path:<path> exists|absent`, `plugin:<folder> absent`, `branch:<name> landed` (a slice's branch, for a hold on an umbrella that stays open: `item:<umbrella>` outlives the slice; refused once the branch has landed), `date:YYYY-MM-DD reached` (a day: `--on condition`). The hub clears it when met. A free-text `--until` is refused. A hold an older kit wrote with no end: an `owner` hold whose hub asks are open is bound to them; any other lapses 7 days after it was set, and `next` prints `LAPSED <ID>`: re-block it with an end, or work it. On `owner`: only the first three, and a coordinator may set one only when its block adds `owner` or the hold already ends on such lines (`<kit>/docs/backlog.md` "block --until").

## Store kinds

`main` writes only the files in your worktree (nothing staged; it refuses the main checkout); the PM data worktree commits by itself; `ref` and `branch` land on the store at once and never touch the checkout.
