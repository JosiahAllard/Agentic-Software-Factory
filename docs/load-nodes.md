# Load nodes

A load node is a compute-only Ubuntu box on the owner's network that takes heavy runs (tests,
builds) off the main machine. The main machine reaches it over ssh as one account (`pmnode`),
with one key that can run only the kit's forced command, and the box's host key pinned in the
registry. The node never gets GitHub access: a job's commit arrives by `git push` from main.

`tools/node.py` is the main machine's side; `optional/loadnode/loadnode.py serve` (the forced
command) and `kitlib/loadnode/box.py` are the node's.

## The registry

The owner's list of nodes is `<data repo>/.pm-kit/load-nodes.json`. It names machines and accounts
on the owner's network, so it is never committed: `node.py` refuses it unless git says the data
repo ignores it. Machine setup's `.pm-kit/.gitignore` names it (`kitlib.machinesetup.machineconfig`
`GITIGNORE`); a `.gitignore` written before that needs the line `load-nodes.json` added.

```json
{"version": 1,
 "nodes": [{"name": "box1", "address": "192.168.1.50", "user": "pmnode",
            "host_key": "ssh-ed25519 AAAA...", "slots": 1, "memory_mb": 12288,
            "port": 22, "identity_file": "~/.ssh/pmkit_node_ed25519",
            "repos": ["my-repo"]}]}
```

- `host_key`: the box's `/etc/ssh/ssh_host_ed25519_key.pub`, read on the box itself. ssh is
  given only this key for the node (a temp known_hosts file), so a changed key is refused.
- `slots`: the most `node.py run` jobs the node takes at once.
- `memory_mb`: a routing check only. `--node auto` passes over a node with less free memory than
  `memory_mb / slots`. What a job really needs is the owner's to know.
- `repos`: the opt-in. Only these repositories (their machine lock repo names) may run on the
  node, named or chosen. Left out, the node takes none.
- `port` (22) and `identity_file` (ssh's default key) may be left out. Unknown keys are refused;
  `_x` and `comment` notes are allowed.

## Setting up a node

On an Ubuntu box, 24.04 or later, once, by its owner: `sudo sh setup-node.sh <main-ip> '<main
public key line>'` from `optional/loadnode/`, run from an admin account other than `pmnode`: the script refuses
to run from `pmnode`, since it takes an existing `pmnode`'s password and sudo away. It makes the
`pmnode` account (or takes an existing one over) and its forced-command key
line, locks sshd and the firewall (ufw) to main's address, installs Python 3.14 (from the
Ubuntu archive where the release ships it, as 26.04 does; otherwise from the deadsnakes PPA,
beside the system Python) and the kit at `/opt/pm-kit`, and adds a `user@.service`
drop-in that delegates the cpu, cpuset, io and memory cgroup controllers to users, so the node's
jobs can be contained and pinned, and turns linger on for `pmnode` (`loginctl enable-linger`), so
its systemd manager, and the jobs in it, keep running after main's ssh session ends. A changed
drop-in reaches a manager that is already running only when it restarts (the next boot). Its options (the header lists them): `--kit-src` for the kit tar
or folder (the kit arrives only this way; re-run with it to update the kit), `--allow-user` for an
account that keeps ssh login (the account running sudo must be one, or give up ssh with
`--no-sudo-user-ssh`), `--admin-src` for another address that may reach port 22, and `--dry-run`.
A re-run with the same arguments changes nothing. Toolchains a job needs (compilers, SDKs) are
the owner's to install.

The release check refuses earlier Ubuntu and other distros. It also passes the interim releases
(24.10, 25.04), but no proof covers the interim ones. The script was written and unit-tested for
24.04; no live run on 24.04 is recorded. For 26.04 it was checked against the release notes:
sudo changed to sudo-rs (the check that `pmnode` has no sudo reads `/etc/sudoers`,
`/etc/sudoers.d` and, since sudo-rs reads it when it exists, `/etc/sudoers-rs`, each path that
exists on its own, so a missing one never hides a match in another; unit-tested only), the
`sshd -T` output on OpenSSH 10.2, the `ufw` rule listing, the `user@.service` drop-in under
systemd 259, user linger, and where apt finds `python3.14`. One 26.04 box was run live: see
"Live proof, 2026-12-14".

"The same arguments" includes the key line as given. On the live box one dry run said the key
file would change and a later one said it was unchanged; that the difference was the form of
main's key line given (a comment included or left out) is inferred.
A dry run names the Python source from the apt cache as it stands, so on a box whose apt lists
are empty it may say deadsnakes where the real run (after the update) takes the archive.

The node's kit must be main's: a landing's merged gate runs on a node only when the node's kit
files hash as main's do (A landing's merged gate on a node). After every kit landing that changes
`kitlib/` or `tools/`, the owner re-runs the script with the same arguments and `--kit-src` of a
tar of main's commit.

A node that is a Hyper-V VM on the Default Switch: the switch can take another subnet when the
host restarts, and the VM another address when it boots. A registry `address` of the VM's
`<hostname>.mshome.net` name (Windows resolves it from the switch's `hosts.ics`) follows the VM.
Main's own address on the switch changes too, and then the key line's `from=` and the ufw rule
shut main out, the admin account's ssh as well unless an `--admin-src` network covers the new
subnet. The owner re-runs the script from the VM's console with the new main address.

## node.py list and status

- `node.py list`: each node, what it may take, its host key fingerprint, and whether its identity
  file is there. No network.
- `node.py status [NAME ...] [--json] [--timeout S]`: asks each node for its machine lock,
  hardware, the verbs it serves and its live jobs. Exit 0 when every node answered, 1 when one did
  not (every node is still listed). A node reads its own free memory through the platform
  (`kitlib.platform.memory_mb`: `/proc/meminfo` and the cgroup's limit on Linux). Its GPU FREE
  is `none` when its lock shares no gpu card (the reply's `lock.gpus` 0, `kitlib.loadnode.reply`):
  its one gpu slot is then the placeholder a machine with no shared card keeps, and an integrated
  card or one with too little memory of its own is listed in its hardware but not shared. A reply
  from an older node kit has no `lock.gpus` and reads as `none`. A node that shares a card, with
  the key above 0, is proved by unit tests only.
- `machine_lock.py status` (text) ends with one `node:` line per node in the registry, asked the
  same way with a 10 second limit (`kitlib.loadnode.dispatch.status_lines`):
  `node: NAME  ok  cpu F/S free  gpu F/S free  memory X/Y GB free  N running, M waiting`
  (`gpu none` for a node that shares no gpu card), with
  `kit V (here W)` added when the node's kit version differs, or `node: NAME  STATE: detail` for a node
  that cannot be used (unreachable, host key mismatch, no reply and the like). No registry is no
  line; a registry that cannot be used is one line saying why. `status --json` is unchanged.

## Running a job

```
node.py run --kind K --repo R --slug S [--node auto|NAME] [--artifact GLOB]...
            [--max-wait D | --no-wait] [--expect D] [--note TEXT] [--reattach S] [-C DIR] -- <command>
```

The job is the checkout's HEAD:

1. Main checks the job as the node will (a `--note` of at most 200 characters, waits of at most
   7 days) and then pushes HEAD to `refs/node/<job>` on the node's mirror of the repository,
   through the pinned ssh. No remote is added to the checkout. A start the node refuses drops
   that ref again; a ref whose start never came (main stopped, or ssh failed before the start
   went out) is dropped by a later start on that node once its job id is 7 days old.
2. The node checks the ref, makes a worktree at that commit, and starts the command under its own
   machine lock, detached from the ssh call.
3. The output streams back as it comes.
4. The files matching each `--artifact` glob (relative to the checkout's top) are copied back to
   the same paths in the checkout. A glob is ASCII, has `/` between its parts and no `..` or
   `.git` part, and is not absolute (`kitlib.loadnode.box.glob_ok`); another is usage, exit 2.
5. The node removes the job: its worktree, with everything the command wrote that no
   `--artifact` glob copied back.

With `--node NAME`, the checkout must have no uncommitted tracked changes (the node runs HEAD) and
the node must list the repository in `repos`.

Artifacts land only when every one came whole. Each is checked for size and sha256 and fetched
once more on a failure. None may be a tracked file in any case (NTFS opens `CONFIG.H` as a tracked
`config.h`), none may have a part shaped like an 8.3 short name (`~` and a digit), every path is
ASCII (git's case-blind match folds ASCII letters only, NTFS folds all of them), and none may
land outside the checkout. Main copies all of them or none: each goes first to a new file beside
its place, then all are moved in, and a copy or move that fails (a locked file, a file where a
folder must be) puts the checkout back as it was. When they do not all land, the staging folder
is kept and named, and the job stays on the node until a later start sweeps it (7 days after it
ended); `node.py follow` with the same globs fetches them again.

When the machine config turns lock-window notices on for the kind, a start notice and an end
notice bracket the job's window on the node, as for a run on main.

### Choosing a machine

`--node auto` (the default) runs the job where the kind's slots are free now. A machine qualifies
when its machine lock has the slots free and nobody waits there. A node also qualifies only when:

- it lists the repository in `repos`;
- it answered and serves the run verbs;
- its lock is fully readable;
- it runs fewer jobs than `slots`;
- it has `memory_mb / slots` free.

A node's need is the kind's size on main capped at the node's slots. A kind that needs a gpu
qualifies only a node whose lock shares a gpu card (`lock.gpus` above 0), never one whose gpu slot
is the placeholder, and never a node whose older kit does not say (proved by unit tests only; no
gpu kind was sent to a live node). The machine with the most
free cpu slots wins; a tie goes to main. When none qualifies, the job runs on main, whose lock
queues it. So a node is chosen only while it has more free cpu slots than main.

Auto runs on main, and says why, for any of these:

- tracked changes are not committed;
- no node opted the repository in;
- there is no registry;
- main's lock cannot be read;
- the kind cannot be sized.

A node that fails before its job starts, or is busy, gives way to main. Once the node has started
the job, only the node's own lock refusing it as busy (the command never ran) still does; no
other failure sends it to main, where it would run twice.

### A dropped connection

When the connection drops, main reattaches from the last whole frame it had, after 2, 4, 8, 16
and then every 30 seconds. It keeps trying for `--reattach` seconds (default 120) from the last
data it got. Past that the job is LOST: it may still run on the node (setup-node.sh turns linger
on, so a drop of main's ssh does not end it), and main says the lines to pick it up:

```
node.py follow NODE JOB [-C DIR] [--artifact GLOB]...   stream it to its end, fetch, clean
node.py stop NODE JOB                                   ask the node to stop it
```

The follow line said on LOST already names the checkout and the globs: a follow without them
cleans the job and its artifacts with it.

## Gating a branch on a node

```
node.py gate [--node auto|NAME] [--note TEXT] [--reattach S] [-C DIR]
```

The checkout's HEAD is gated `--full` on a node, and the gate-OK record it writes there is taken
into main's record folder (docs/gate-records.md "Gate-OK record"), so the branch lands as if gated here.

1. Main reads what its own gate would: the repository name (`.kit.json` "repo" "name", else the
   checkout's folder name: `kitlib.records.place.repo_name`), the gate's lock kind, and the default
   base (docs/gate-run.md "Default base") as a commit.
2. Main pushes HEAD to `refs/node/<job>` and the base to `refs/node/<job>-base`, then asks the
   node's `gate` verb. Main sends no command.
3. The node gives the job its own bare repository, `jobs/<job>/repo.git` (the mirror's objects
   through its alternates, no hooks), with `<main>` and `refs/remotes/<remote>/<main>` at the
   base, and a detached worktree of it at HEAD named `gate/<repo>`: the gate there measures
   against the same base and names the same repository. The job runner runs the node kit's own
   `tools/gate.py -C <worktree> --full`, which books the node's machine lock for the gate's kind
   itself. Ctrl+C or `node.py stop` reaches it as a Ctrl+C, then a kill after 60 seconds.
4. The output streams back. When the gate passes, the node reads the gate-OK record it wrote
   (`gate_ok.verify_full`) and puts it in the job's result.
5. Main takes the record only through `gate_ok.import_record`: every check `verify` makes, with
   the gate config main's own kit reads at the commit (the record's `config_rev` must be the
   commit itself and its `gate_config` hash that config's), a `--full` pass, and the record's
   `repo` main's name. Main adds `ran_on` (the node's name, its pinned host key's fingerprint and
   the job id, from main's registry), sets `input_keys` to null (a landing serves no step from
   another machine's run), writes it, says its path and cleans the job. With no `dev_drive` only
   the .git copy is written, with a warning, as the gate itself does. A node kit at another commit
   than main's is a warning only: the config hash check is what refuses.
6. A gate that fails or is stopped ends with its own exit code; no record is read.

A record main does not take is exit 15. The job stays on the node, and main says why and the
follow and stop lines; the follow line names the checkout, `node.py follow NODE JOB -C "<dir>"`,
and takes the record into it again once the cause is fixed (a follow with `-C` takes the commit
from the node's result, not from HEAD now).

`--node auto` (the default) chooses as "Choosing a machine" does, sized by the gate's kind, among
the nodes that opted the repository in and list the `gate` verb (a node whose kit is older is
named and passed over). When none qualifies, for each reason auto runs on main there, and when
the checkout's config or default base cannot be read, main runs its own
`gate.py -C <checkout> --full` and says why. A node that fails before its job starts gives way to
main; once it has started the job, nothing does. `--node NAME`: that node or nothing; an unknown
node, a repository not opted in, uncommitted tracked changes or a config that cannot be read is
usage, exit 2, and a node whose kit serves no `gate` verb is exit 10.

A kit checkout (this repository) is gated only by its own `tools/gate.py`: a node's installed kit
would gate it with other code than the checkout's. Auto keeps it on main and says so;
`--node NAME` is usage, exit 2. A gate job writes lock-window notices as a run job does.

Known limits:

- What a live node showed, and what it did not, is in "Live proof, 2026-12-14".
- A node kit installed from a tar (setup-node.sh `--kit-src`) cannot name its commit, so main
  warns `the node's kit is at unknown` on every gate it takes.
- The node's own copy of the record (in its record folder, when its machine config names a
  `dev_drive`) and its gate logs and result folder stay on the node; the job folder goes.
- `gate.py` itself does not send a gate to a node; `node.py gate` is the only way in.

## A landing's merged gate on a node

A landing (docs/gate-landing.md "Landing") may run its merged gate on a load node that opted its
repository in; main still merges, writes the gate-OK record and pushes. The node checks the job and
runs the gate; main checks the record it sends back against main's own reading of the same merge,
step by step.

1. Main starts a `NodeJob` in land mode (`kitlib.loadnode.job`, `land={full, docs, staging, kit_files}`):
   the merge commit, the base (main's tip the merge was made on), the repository name and main's
   kit files hash (`kitlib.gate.reuse.kit_files_hash`). Before the job's refs it pushes the base to
   the node mirror's `refs/pmkit/main/<main>` (never forced; a refusal or failure is a WARNING and
   the job goes on), so later job pushes send only what is new. The pre-push hook takes no part:
   it is not a branch.
2. The node's `land` verb (`box.check_land_spec`: the gate spec's keys, plus `full`, `docs` and
   `staging` as booleans and `kit_files` as 64 lowercase hex) refuses unless `kit_files` is its own kit's files
   hash: `{"ok": false, "kit": true}`, and both job refs are dropped. A landing's gate runs only on
   a node with exactly main's kit files; any other kit, or one whose hash cannot be read, is for the
   landing to gate on main instead, saying why in one line. A node kit with no `land` verb is
   "its kit serves no land verb", as a kit with no `gate` verb is for `node.py gate`. `staging`
   is true for a staging landing's merged gate (`MergedGate.staging_gate`: a landing onto a staging
   branch that is neither --full nor strict; docs/gate-landing.md "What a landing re-runs and what
   it reuses"). An older node kit that does not know the key is never asked: its kit files are not
   main's, so the kit-files check above refuses it first.
3. The job runner runs the node kit's `loadnode.py landgate <job>` (`kitlib.loadnode.landgate`,
   never served over ssh) in the job's worktree. It refuses again on another kit, a tree not at
   the merge, or a config at the base it cannot read (exit 4), runs `runner.merged_gate` as the
   landing would (`full`, `docs`, `staging`), and fails (exit 1) if the gate left the tree changed. On a pass
   it writes a gate-OK record with the node kit's identity and files hash, `base` and `config_rev`
   at the base, the gate's `source`, `mode` "docs" for a docs-only gate, and `staging_skipped`. The record is read
   back (`gate_ok.verify`) into the job's result with `land: true`.
4. Main takes a land record only in the `NodeJob` that started it (`take_land`), through the
   landing's checker (`landgate.checker`), which reads main's own selection once with
   `runner.merged_steps` (the steps `merged_gate` would run, run nothing) and refuses when main's
   own gate would refuse the merge. The record is refused, at its first failing check, unless:
   it names the merge; it has no `input_keys` and no `ran_on` (only main writes that);
   `gate_ok`'s checks pass (keys, schema, verdict, tree, author); its `gate_config` is the hash of main's config at the base; its `base` and `config_rev` are the
   base; its `mode` and `full` match main's; its `staging_skipped` is exactly main's (null off a
   staging landing, the same list on one: a record without the key fails there); its `source` is main's; its steps are exactly main's
   by name, once each; every step's result is `pass` or `warn` (a `skip` or `reused` step is
   refused); its `repo` is main's name; and its kit files are main's.
5. A refused record is exit 15, the job kept and the follow and stop lines said, as for `gate`;
   `node.py follow` never takes a land record ("taken only by the landing that started it"). A
   taken one sets the job's `land_record` and `ran_on` (node, host key fingerprint, job), for the
   landing's own record on main (`gate_ok.record_pass(ran_on=...)`, with no `input_keys`).
6. Where the landing's gate runs, and how its job ends, is `kitlib.loadnode.landroute` (main's
   side only; job and dispatch never import it). `plan` chooses before the landing books main's
   lock (`route.choose` with only nodes that serve `land`), quietly main for a kit checkout, a
   test's merged gate or no registry; `recheck` asks the nodes again at the landing's turn;
   `same_tree_why` keeps on main a one-branch landing whose tip's --full or select record has
   the merge's tree (main reuses its steps; a node never does): a node-routed landing whose tip's
   select record has that tree falls back to main, as one with a --full record does. `run_on_node` raises `Fallback` (main may gate
   the merge itself) only while nothing ran on the node, or when the node's lock answered busy;
   once the job started, every other end is a failed gate, so the landing does not land, and the
   job is stopped after `CEILING_S` (4 hours, an estimate) of wall time.

A kit checkout is never gated on a node, by a landing or by `node.py gate`.

### The mirror of main

Each node keeps a current mirror of main. After every landing that LANDED (docs/gate-landing.md
"Landing", step 11), once the landing lock file and its machine-lock slot are released, main
pushes the merge to `refs/pmkit/main/<main>` on the mirror of each node whose `repos` name the
repository (`kitlib.loadnode.mirror.refresh`, called by `Lander.refresh_mirrors`), wherever the
merged gate ran. The pushes go to every node at once, never forced, and each is stopped at 60
seconds (`mirror.TIMEOUT_S`, an estimate); the landing waits at most 5 seconds more
(`JOIN_SLACK_S`). So a landing with a node opted in returns up to 65 seconds later; one with no
registry, no node opted in, or a test's lock store asks no node and says nothing. Each node gets
one line before the `LANDED` line: `pushed <sha> to load node <n>'s mirror of <main>`, or a
WARNING saying why not (refused, not a fast-forward, unreachable, no answer in time, a registry
that cannot be used). A WARNING never changes the verdict: the next landing's push, or a land
job's own push of its base (step 1), brings the mirror up to date. The node needs no change: its
forced command serves the push with no job, and the mirror refuses deletes and non-fast-forwards
(`box.Box.mirror_for_push`); main only moves forward.

### How a landing uses it

`kitlib.landing.lander` (`Lander`):

- **Before the booking** (in step 3) it plans the route and says `gating on load node <n>: <why>`
  or `gating here: <why>`; nothing is said when the plan is quiet (a kit checkout, no registry,
  no node opted in, a kind the lock does not name).
- **The booking** (step 3, `Lander.book_turn`) is the gate kind for the landing, holding the landing resource at
  priority `land`, as always. Routed to a node, it books `cores=1`: the landing's own work (fetch,
  merge, record, push) needs one slot while the node runs the gate.
- **At the merged gate** (step 6), in this order:
  - `same_tree_why` gives a reason: the gate runs on main.
  - Otherwise `recheck` asks the nodes again. No node qualifies: the gate runs on main. Another
    node qualifies where the planned one does not: that node takes it, said as
    `gating on load node <n2>: ...`.
  - Otherwise `run_on_node` runs the land job, with `docs` set as main's merged gate has it, the
    landing tree, the kind, `full` and the slug. It writes lock-window notices as a run job does,
    read from the landing's machine-lock store (none on a test store).
- **When the job passes**, its Outcome is the merged gate's: the lines include `ran on load node
  <n> as job <j>`, and the gate-OK record main writes for the merge carries `ran_on` (node, host
  key fingerprint, job) and no `input_keys`. The result record is the same as for any landing.
- **When the job does not pass** (a FAILED Outcome), the landing is NOT LANDED: the merge is
  undone and nothing is pushed. The merge is never gated again on main, because the job started
  on the node.
- **An exception from the node side** that is not `Fallback` (a bug, an unexpected error) is NOT
  LANDED the same way, through the landing's recovery. It is never a fallback.
- **A fallback to main** (same tree, no node now, or `Fallback`) is said as `gating here: <why>`
  (for `Fallback`, `<why> (nothing ran on load node <n>)`). The landing releases its 1-slot run
  first, then books main's full run of the kind: the landing resource, priority `land`, no wait
  limit. The landing lock file stays held throughout, so no other landing merges meanwhile.
  Booking the full run while the 1-slot run is still held could wait on itself. That happens with
  a kind that takes every slot, which `agent_cap` allows. It also happens inside an owner whole
  hold, where heavy is every slot, and with a gpu-pool kind, whose 1-slot run already takes the
  whole gpu pool.
  If the lock refuses the full run, the landing is NOT LANDED.
- **The queue during a fallback.** Releasing the 1-slot run frees the turn, so the next landing
  of the repository may book it. That landing then waits at the landing lock file, while the
  holder waits in the queue behind it. The waiting landing sees this (`Lander.yield_turn`: the
  lock file's holder has a waiting entry for this repository's landing resource). It releases its
  run, says so in a line, and books again behind the holder with what is left of its `--wait`
  (one cpu slot again when it is node-routed itself). The new booking may be granted at once (a
  backfill, while the holder's start is far off); it is then given back again at the next look,
  `poll_s` apart, the line said once per holder.

### Known limits

- A node-routed landing's 1-slot run of a gpu-pool kind (local-ai, render, measure) still takes
  every gpu slot: `cores=` sizes only the cpu pool.
- The fallback's full run waits with no limit, whatever `--wait` had left.
- A landing waiting at the lock file gives its turn back only if it runs a kit with
  `yield_turn`. One from an older kit waits until its `--wait` runs out (BUSY), and the fallback
  waits that long too.
- A landing whose booking after a yield is not given before its `--wait` runs out ends NOT RUN
  with the machine lock's exit code, not BUSY as when it waits at the lock file holding its turn.
- While the holder's start stays far off, the landing that yielded books again once a look
  (`poll_s`, 5 s) until it runs out of `--wait`.
- A plan that raises is said as `gating here: the load-node plan failed: <error>` and the
  landing gates on main.
- The plan and the 1-slot booking use the config read before the landing's turn. A base whose
  config names another `"gate".kind` is asked of the nodes again at that kind's size, and main's
  gate books that kind again (docs/gate-landing.md "Landing", step 4), but a node's gate keeps the 1-slot
  run booked at the old kind.
- A 1-slot landing run's held time goes into the `land` mode of the kind's expected times
  (`history_expect`), beside the full runs.
- The mirror refresh's 60 second cap is an estimate.
- What a live node showed for a landing's gate and the mirror, and what it did not, is in
  "Live proof, 2026-12-14".

## Live proof, 2026-12-14

One live node: Ubuntu 26.04.1 (set up as a Hyper-V VM on the Default Switch), 2 cpu slots, no
gpu, registry `slots` 1, with scratch repositories on main and a pinned kit. Main was a shared
machine with other runs holding some of its cpu slots. Every node call named the node
(`--node NAME`), except where auto is said. The node had no readable machine config, so its lock
used its defaults: a gate-OK record there went to the `.git` copy only, and no session gate cap
applied. No lock-window notice was seen. The proof ran in two sittings the same day. The first
updated the node's kit once and ran every step below except the status and list reads and the
test-suite pairs. The second, on a newer kit, read `node.py list` and `status`, updated the
node's kit a second time, and ran the pairs.

Proven live:

- `node.py list` (no network): exit 0, one line naming the node, `pmnode@<address>:22`, 1 slot,
  256 MB, both scratch repositories, the host key fingerprint, and the identity file as present.
- `node.py status`, before and after a kit update: exit 0, `ok`, cpu 2/2 free, gpu `none`, memory
  shown, 0 jobs, kit 0.4.0. `machine_lock.py status` ended with the node's line,
  `node: <name>  ok  cpu 2/2 free  gpu none  memory 0.5/0.9 GB free  0 running, 0 waiting`. A
  node kit with other files but the same version adds no `kit V (here W)`: that shows only a
  version difference.
- setup-node.sh re-run to update the kit (Setting up a node), once in each sitting, each to a
  newer main commit: each sitting's last dry run would change only the kit, and the real run
  changed only the kit. Its other
  steps read as unchanged on 26.04: python3.14 (3.14.4), the `pmnode` account with no password
  and no sudo, the sshd drop-in, ufw, the `user@.service` drop-in (cpu, cpuset, io, memory, pids)
  and linger. After the first update the node took land jobs, which it does only with main's kit
  files; after the second, `kitlib.gate.reuse.kit_files_hash` read the same on the node as on
  main.
- `node.py run` (Running a job): the output streamed back, an `--artifact` file was copied into
  the checkout, and the command's exit code (0, and 3) was the run's.
- `node.py follow` and `stop` (A dropped connection): with main's `node.py run` ended by its pid
  mid-job, the job ran on; `follow` re-attached and streamed it from its start, `stop` ended it,
  and the follow ended with the job's exit code, 1. Afterwards `pmnode` ran only its systemd user
  manager, `(sd-pam)` and its session bus, and status showed 0 jobs.
- `node.py gate` (Gating a branch on a node), on a scratch repository whose gate is one step,
  `unit`, in full mode: on a passing branch the gate exited 0 and main took the record. On a
  failing branch it exited with the gate's exit code 1, and no record was taken. A second gate of
  the same passing commit, whose own log is not kept, left the record main holds now:
  `gate_ok.verify_record` accepts it on main, with `full` true, `ran_on` naming the node, its host
  key fingerprint and that gate's job, and `repo` the scratch repository's name. Its
  `gate_config` equals main's own hash of the commit's `.kit.json` gate
  (`gate_ok.config_hash(gate_ok.gate_config_at(root, commit))`), computed in the second sitting.
- A landing's merged gate on a node, driven by a scratch script that called `landroute.plan`,
  `run_on_node` and `mirror.refresh` as the Lander does (land.py did not run; nothing landed):
  - with the node's kit older than main's, `run_on_node` raised `Fallback` before any job started,
    the reason naming the kit files;
  - after the update, a passing merge gave an OK Outcome with `ran_on`, `node` and `job` set, and
    its record (step `unit` in select mode) was the land record main's checker took;
  - a failing merge gave a FAILED Outcome (`the merged gate failed there`), not a Fallback.
- The mirror refresh (The mirror of main): the push said `pushed <sha> to load node <n>'s mirror
  of main` in about half a second. A later job on the node printed the same sha for main's tip in
  its mirror.
- The kit's `tests/loadnode` tests (`python3 -m unittest discover -s tests/loadnode -t .`) on a
  clone of the kit, run by `node.py run --node <name>` inside the node's resource booking, against
  the same command on main under `machine_lock.py run --node main`. One node run first (the push
  of the clone's history), then 3 pairs in alternating order: every run, node and main, ran the
  same 435 tests and ended OK. The node is a VM sharing main's processors, so the run times say
  only that the node works, not what a node is worth, and are kept out of this page. An earlier
  run of the same tests, on a kit from before the fixes to their git fake (the job worktree of a
  bare repository) and to a registry test (a Windows path taken as absolute), ended FAILED
  (errors=5) on the node and OK on main.

Unproven live:

- 24.04, and the interim releases.
- `--node auto` choosing a node, for a run, a gate or a landing's `plan`: main always had more
  free cpu slots than the node's 2, so auto ran on main and `plan` said `gating here`.
- `--node auto` passing over a node with its reason printed (`<name>: N MB memory free of 256`
  or another named reason): auto said only `running on main: main has N cpu slots free`. The node
  fit (its free memory was above its registry floor), so `route.choose` named no node passed over,
  and main won on free cpu slots.
- The lock-window start and end notices main writes for a job it runs on a node
  (`kitlib.loadnode.job`, written on main's side for the window on the node): main's machine
  config, read in the second sitting, has `machine_lock` set to null, so it names no notice
  folder (`kitlib.lock.site.notice` gives None) and no notice was written.
- A gpu kind sent to a node, and a node that shares a card.
- Lock-window notices on a node, and a node with a readable machine config.
- Reattach after a dropped connection (the connection was not dropped; main's run was ended).
- The gate-OK record a node landing writes on main (the Lander writes it, and no real landing
  ran).
- The Lander's turn, booking, yield and fallback (tests/landing/test_land_node.py only, with a
  stand-in for `kitlib.loadnode.landroute` on the real landing, git and a scratch lock store).
- The mirror push after a real landing, and a push near the 60 second cap.

## Lock runs on a node

```
machine_lock.py run --kind K --repo R --slug S [--node auto|main|NAME] [--artifact GLOB]... [options] -- <command>
```

`machine_lock.py run` sends the run to a load node by the same rules as `node.py run`
(`kitlib.loadnode.dispatch.Router`, asked by `kitlib.lock.run.run_command` after its own checks
and before anything is booked on main). A run on a node books nothing in main's lock; the node's
lock holds it, and its exit code comes back as the run's.

- `--node auto` (the default): the run goes to a node when one qualifies and has more free cpu
  slots than main ("Choosing a machine"); main says `running on load node NAME: why`, or
  `running here: why` when main wins. When the run cannot go to a node it runs here as before.
  Most of these are silent: no registry, no node has opted the repository in, a run inside
  another lock run (`MACHINE_LOCK_RUN`), an unknown kind, or an option only main has
  (`--cores`, `--hold`, `--gpu-share`, `--within`, `--resource`, `--on-release`, `--detach`
  and a detached run, and a library caller's own `env=`). The others say
  `running here, not on a load node: why`: a registry that cannot be used, a Windows command, the run not started in the checkout's top,
  uncommitted tracked changes, a start the node would refuse (a `--note` over 200 characters, a
  wait over 7 days), a repo or slug a node does not take, a kind that cannot be sized, or main's
  lock that cannot be read.
- A node runs committed HEAD from the checkout's top, as `node.py run` does: an untracked or
  git-ignored file the command needs (a new test file not committed yet, data, build output) is
  not there, and what the command writes is removed with the job unless `--artifact GLOB`
  copies it back.
- A Windows command stays on main: its first word ends in `.bat`, `.cmd`, `.ps1`, `.exe`, `.com`
  or `.vbs`, or is `powershell`, `pwsh`, `cmd` or `py`, or an argument holds a drive letter (`C:`
  followed by a slash or the end) or a backslash (`kitlib.loadnode.dispatch.windows_only`). The
  rule is best effort: a Windows path inside a shell's script (`bash -c "... /z/..."`), a
  forward-slash UNC path and the like slip past it. `--node main` keeps such a run here.
- `--node main`: the run stays here, and no node is asked.
- `--node NAME`: the run goes to that node or not at all. Any reason above is usage, exit 2
  (`usage: --node NAME: why`), as is `--detach`; a node that cannot be used before the job starts
  is exit 10 and nothing ran.
- A node that fails before the job starts, or is busy, gives way to main under auto (`running
  here instead`). Once the node has started the job no failure sends it to main: a LOST
  connection is exit 9 with the follow and stop lines, and a job that ended with no exit code of
  its own or could not be followed is exit 14. A start request that went out with no reply back
  (its ssh timed out or the link dropped) counts as started: the node may have taken the job and
  may still be running it, so it is exit 14 with the follow and stop lines, never a run on main
  and never exit 10. Neither 9 nor 14 is ever run again: follow or stop the job with those lines.
- Ctrl+C before the job starts is exit 130 and nothing ran on a node. After it starts, main asks
  the node to stop the job, says the `node.py follow` line, and exits 130. A second Ctrl+C while
  it asks says the follow and stop lines and exits 130.
- `--artifact GLOB` (repeatable) is the same as `node.py run`'s and is used only on a node.
  `--registry` (hidden, on `run` and `status`) names another registry file, for tests.

## Exit codes

| Code | `run`, `gate` and `follow` | `list`, `status` and `stop` |
|---|---|---|
| 0 and up | the command's own exit code (`gate`: the gate's) | 0 every node answered; for stop, asked |
| 1 | | a node did not answer; for stop, the node refused |
| 2 | usage: an unknown node or kind, a repository not opted in, uncommitted changes for `--node NAME`, a bad glob, a start main checks as the node would refuse (a `--note` over 200 characters, a wait over 7 days), a kit checkout gated with `--node NAME` | usage, or a registry that is missing, invalid or not ignored by git |
| 6 | the node was busy (with `--node NAME`) | |
| 9 | LOST: the connection did not come back; the job may still run there | |
| 10 | the node could not be used before the job started: unreachable, host key, push, start refused, a kit too old for the run verbs (or for `gate`, the gate verb); nothing ran | |
| 13 | the job succeeded but its artifacts did not all come, or could not all be copied into the checkout (none was) | |
| 14 | the node started the job, but it ended there with no exit code of its own (its runner vanished, the node lost it) or could not be followed; or the start request went out and no reply came back, so the job may still be running there; the follow and stop lines are said, as for 9, and it is never run again, on main or by a rerun | |
| 15 | `gate` and `follow`: the gate passed on the node, but main did not take its gate-OK record; the job stays there and the follow line, with `-C`, takes it again | |
| 130 | Ctrl+C; a started job is asked to stop and the follow line is said | |

`machine_lock.py run` on a node gives the same codes: 2, 6 and 10 only with `--node NAME` (auto
runs the job on main instead), and 9, 13, 14 and 130 as above. `node.py gate` gives 2 and 10
only with `--node NAME` too (auto gates on main instead).
