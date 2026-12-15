# pin bump

A repository that pins another repository's feed (a protocol version, an image digest list, a
shared library version) gets a backlog record each time the producer's main branch moves that
pin, and its coordinator builds the bump on a branch. Logic: `kitlib/landing/pinbump.py`; tool:
`tools/pin_bump.py`; tests: `tests/landing/test_pinbump.py`.

## Declaring a feed

Both sides are `.kit.json` "feeds" (docs/kit-json.md):

- The producer lists `publish`: `[{"name": "<feed>", "pin": "<repo path>"}]`. The pin file on its
  main branch holds the feed's exact pin text. A feed name is `[a-z0-9][a-z0-9-]*`, each once.
- The consumer lists `pins`: `[{"feed": "<feed>", "from": "<producer repo.name>", "paths":
  ["<repo path>", ...], "cmd": [argv]}]`. With no `cmd`, `paths` holds exactly one path and the pin
  text replaces that file byte for byte. With `cmd`, the command rewrites `paths` itself, run in
  the worktree with `{python}`, `{root}` (the worktree) and `{pin}` (a file holding the pin text).

The two repositories are linked by the machine config's `guard_repo_groups`: the consumer is a
main checkout listed in a group that also lists the producer's (`kitlib.config.pm.repo_group`, the
walk the guard's group reach uses). A listed path that is not a main checkout's own top, or whose
`.kit.json` does not load, counts for nothing. The group is the owner's to set; an agent asks for
a change as a hub file approval (docs/hub-approvals.md "Changing a repo group").

## The producer side

After a landing onto the main branch (`kitlib.landing.after` `file_pin_bumps`, after the hub feed
post), and after a promotion that moved the main branch (`kitlib.staging.promote`, once the attempt
is `done`, with the config at the promoted tip), `file_bumps` reads `git diff --name-only <old>
<new> -- <pin files>`. A landing onto a staging branch files nothing: its promotion does.

For each changed pin, each grouped consumer whose `pins` takes that feed from this repository gets
one unpriced record in its own store, through `kitlib.backlog.opener.open_filing_store` (session
`pin-bump`):

- id `PIN-<FEED>-<first 10 hex of the pin file's blob, upper>`;
- ref `pin-bump <feed> <producer> <new sha> <pin path>`;
- scope the consumer's `paths`; found on no branch;
- body: run `tools/pin_bump.py apply <ID>` in a worktree.

An id already in the store is `already filed`. Each line is said as `pin-bump: ...` progress (the
promotion's are in its output). Nothing is raised and the landing or promotion stands. A
consumer whose store is a folder (`main` or a path: a write in its main checkout), a store
refusal, or a consumer reached after the 120 s cap (`PIN_BUMP_S`, checked before each consumer)
gets a `WARNING:` line naming the `backlog.py -C <consumer main> add ...` command to run by hand.

## The consumer side

The record arrives unprioritised. The coordinator prices it (skill backlog-pricing), pulls it,
makes the worktree and sends the cheapest builder with one brief: `python <kit>/tools/pin_bump.py
-C <worktree> apply <ID>`, then `commit.py` with `Closes: <ID>`, then the branch gate. It is
reviewed and landed as any branch.

```
python tools/pin_bump.py -C <worktree> apply <ID>
```

`apply` reads the record from the store filing wrote it to (the PM data store when the configured
one is the implicit default), reads its ref, finds the producer's main checkout in the group by its repo name,
reads the pin with `git show <sha>:<pin path>` there, and writes it into the worktree (or runs
`cmd`, 600 s at most, `PIN_CMD_S`). It refuses, writing nothing, in a main checkout, for a record
that is not a pin bump, a producer in no group with this repository, a commit or path the producer
does not have, or a feed `pins` does not take. Exit 0 written; 1 refused; 2 usage; 130 Ctrl+C.

## Limits

- The daily run's own promotion and a push to main by hand file nothing; file a missed bump by hand
  with the WARNING line's form.
- Two moves before a build leave two open records of one feed: build the newer, retire the older.
- A pin that returns to an earlier text hits that text's closed id: the store refuses it, and the
  bump back is filed by hand under another id.
- No compare with the consumer's current pin: a bump already made by hand leaves a record whose
  `apply` changes nothing; retire it.
