# Action Hub: approvals, landings, hand-offs

## approvals/A-NNN
A change to owner-only paths an agent asks the owner to approve; the hub commits it once approved ("Applying" below). The rules (signature, expiry, what
verifies) are `kitlib/ownerfiles/approvals.py`, "The document"; the routes are `kitlib.hubsite.api`
("Approvals" in its docstring).

| Field | Written by | Meaning |
|---|---|---|
| (doc id) | server | `A-1`, `A-2`, ...: the document's id, not a field |
| status | server | `pending`, `approved`, `denied`, `consumed` or `expired` (`approvals.STATUSES`); expiry is read from the times, never written. `superseded` is read too, from `superseded`, and before the expiry: an approval superseded and past its life reads `superseded` (`approvals.status_at`) |
| repo | agent | the repository, as the repo_id of its remote URL (`approvals.repo_id`) |
| title, reason | agent | what the change is and why; reason is optional |
| head | agent | the commit the change applies to (40 hex) |
| branch | agent | the branch the hub applies the change on, in its linked worktree ("Applying"); `approvals add` and `hub_approval_request` give the checkout's current branch. Covered by the signature when present (`approvals.canonical`; one signed before branches stays valid), and shown to the owner on the card and in `hub.py approvals show` |
| onboard | agent | `{name, path}`: the `launcher.repos` entry the approval adds before the change is applied ("Onboarding a repository"); absent on any other request. Covered by the signature when present, and shown on the card and in `hub.py approvals show` |
| files | agent, server | `[{path, base_blob, blob, content}]` sorted by path; the server computes `blob` from `content`. A null `base_blob` is a new file, a null `content` (and `blob`) a delete (`approvals.new_doc`) |
| diff | server | the unified diff lines the page shows, from the base read with git from this machine's checkout of `repo` to `content` (`approvals.diff`) |
| widens | server | for a file at `.pm-kit/config.json` only: the lines the card and `hub.py approvals show` give above the diff, what the change widens (`kitlib.hubsite.onboard.widens`, from the same base and content; "Changing a repo group"). Display only, like `diff` |
| created_at | server | ISO time of the request |
| decision, decided_at, sig | server | once the owner decides; `sig` (the approval key's signature) on an approval only, over the id, repo, head, each file's path, base blob and blob, the decision, `decided_at` and, when present, `branch` and `onboard` (`approvals.canonical`) |
| commit, consumed_at | server | once the hub applies the approval: its commit ("Applying"). Nothing else writes them: no route takes a commit from an agent |
| applied | server | `{by, branch, worktree}`: the hub applied it, in that worktree |
| apply | server | `{at, error}`: the hub's last try to apply it failed, and why; the approval stays approved |
| spent, spent_at | server | the commit on main that carries the approval and when the hub learned it: set once, from a landing feed event's `approvals` ("landings/L-NNN"), on a consumed file approval of the event's repo only. Display only, for a later page (no page reads them yet): the status stays, and whether an approval is used up is read from main itself (`approvals.spent`). An approval that reached main some other way than `tools/land.py` has none |
| superseded | server | `{by, from, at}`: a decided approval nobody consumed, marked superseded by its repository's coordinator (`from`), by the approval `by` (`A-<n>`) or the commit `by` on main, at `at` (`approvals.supersede_fields`). The stored status and the decision stay; the status reads `superseded`, final: it is not pending, not consumed and not verified. Not covered by the signature |
| record | agent | `{repo, id}`: the backlog record the change is for; absent or null on an unbound request |
| park | server | `{at, code, message}`: what binding the request did to its record, as a question's `park` (docs/hub-questions.md "A question bound to a record") |
| attachments | agent, server | a file request's files for the owner to look at, `[{name, id, type, bytes}]` (docs/hub-records.md "Attachments"); absent when there are none. Not covered by the signature, and never applied |

Routes, below `/api/v1`:

- POST `/approvals` (agent): body `repo`, `title`, `head`, `files`, optional `reason`, `branch`, `record`, `attachments` and `onboard`; adds
  a pending request. A repository this machine has no checkout of is refused (`invalid`, field `repo`),
  unless the request onboards it: then it is read at the `onboard` folder ("Onboarding a
  repository"). A `base_blob` that is not the file at `head` is refused (field `files`). A `record` (`approvals add
  --record REPO:ID`) parks the record until the request is decided (docs/hub-questions.md "A question bound to a record"),
  dropping a pulled record's pull and design approval, so a branch's own request takes none; an
  `op` approval takes none (`invalid`, field `record`).
- POST `/approvals/{id}/decide` (role `approver`: the strong owner alone, docs/hub-remote-access.md "The
  strong owner"): body `decision` (`approve` or `deny`) and `if_version`. Only a pending request is
  decided. An approve of a file request is applied in the same write ("Applying"): the answer gives
  `applied` true and the `commit`, or `applied` false and `why`.
- POST `/approvals/{id}/apply` (owner): optional `if_version`; the hub applies an `approved` file
  request again ("Applying"), answered as the decide route's. Any other status is `conflict`, field
  `status`; an op approval is `conflict`, field `kind`. `hub.py approvals apply A-n [--if-version V]`
  prints `APPLIED A-n <commit>`, or `UNAPPLIED A-n: <why>` and exits 1.
- POST `/approvals/{id}/consume` (agent) consumes an op approval only (kind `op`, below). A body
  with `commit` is `invalid`, field `commit`: a file approval is consumed by the hub's apply alone, so
  no agent can spend one the owner approved and the hub has not applied.
- POST `/approvals/{id}/delete` (agent): the requester withdraws a request (`hub.py approvals withdraw A-n
  --from KEY --if-version V`), as `questions withdraw` does: the body gives `from` and `if_version`, both
  required, and the document is deleted. Only an undecided request is withdrawn, pending or expired
  undecided (`conflict`, field `status` otherwise: a decided one is the owner's record); one bound to a
  record drops its line from the record. The `from` is a claim: an approval stores none, so it must be
  one of the coordinator keys of the approval's repository, checked as `supersede` checks one
  (`forbidden`, field `from`, for another, an extra session of the repository included, and for every key when the repository has no configured
  coordinator: the owner withdraws it then).
- POST `/approvals/{id}/supersede` (agent): a coordinator session of the approval's
  repository marks a decided approval nobody consumed superseded (`hub.py approvals supersede A-n
  --by A-m|SHA --from KEY --if-version V`, `SUPERSEDED A-n by A-m`). The body gives `from`, `by` and
  `if_version`, all required. The `from` is a claim: the
  repository's configured name (`Api.repo_key`), or any sessions.json key whose entry sets `agent`,
  has no `by` and whose `repo` is that name, matched without case (`Api.coordinator_keys`; the kit's
  coordinator is keyed `kit`); `forbidden`, field `from`, for another: an extra session (an entry
  with `by`) is not one of the repository's coordinator sessions. `by` is the
  approval that replaces it, which must exist and not be itself, or a commit id of 40 hex that main as
  last fetched (`refs/remotes/<remote>/<main>`) reaches in this machine's checkout of the repository
  (`approvals.on_main`); anything else, a git that cannot tell included, is `invalid`, field `by`. Only
  an approved or denied approval is superseded: a pending one is withdrawn instead, and a consumed,
  expired or superseded one is `conflict`, field `status`. It writes `superseded`; the approval leaves
  pending and `approvals show` gives its status and a line `superseded by <by> from <from> at <at>`.
- GET `/approvals/{id}/verify` (agent): query `repo`, `head`, `files` (JSON `{path: blob}`) and an
  optional `commit`; answers `{ok, valid, why}`, never the key or the sig. With `commit`, only a consumed
  approval is valid, consumed by that commit or another: a rebuilt branch keeps its approval (the
  approval's `commit` stays the first one consumed it).
- GET `/approvals/{id}/applied` (agent): query `commit`; answers `{ok, valid, why}`: whether that
  commit, in this machine's checkout of the approval's repo, is the hub's apply of the file approval
  (`approvals.applied_error`). It trusts only the signed fields (repo, files with base and blob,
  branch), the approval key and git: the signature checks and the approval is a file approval; the
  commit (40 lowercase hex, checked before any git call) has one parent; its only Owner-Approval
  value is `hub:<id>`; it is the one commit the signed branch reaches that carries it; and it turns
  each approved path from its signed base blob on its parent into its signed blob, with no other
  path changed (never a merge onto a moved file). The stored `status` and `commit` are not read, and
  there is no expiry: it says whether the change was made, not whether it may be made now (that is
  `verify`). An unknown or ill-formed id is valid false, `approvals.WHY_UNKNOWN`. The coordinator
  start's integrity line asks it ("Changing a repo group").

An approval of kind `op` approves one run of a delegated operation (docs/delegations.md "Hub approvals"),
not a change. It has no `head`, `files` or `diff`, and holds instead:

| Field | Written by | Meaning |
|---|---|---|
| kind | agent | `op`; a document with no kind is a change |
| op, repo | agent | the operation's id `D-nnn` and its repo name, or `*` |
| line | agent | the run line `run D-nnn NAME=VALUE ...`, names sorted, each once (`approvals.new_op_doc`) |
| what | agent | the operation's `what`, shown above the line as the agent's note, not signed; optional |
| args_sha256 | server | the SHA-256 of `line`, computed by the server (`approvals.line_sha256`) |
| consumed_at | server | once the runner consumes it; an op approval has no `commit` |

Its signature covers the id, kind, op, repo, `args_sha256`, the decision and `decided_at`; the line is
bound through `args_sha256`. The signature does not cover `what`, `title` or `reason`: what the owner
approves is the operation id, the repo and the line. A pending op request expires after 24 hours
(`approvals.PENDING_OP_TTL_S`). Its routes:

- POST `/approvals` (agent): body `kind` `op`, `op`, `repo`, `line`, `title`, optional `reason` and
  `what`. No checkout is read. Any other `kind` is `invalid`, field `kind`.
- POST `/approvals/{id}/consume` (agent): body `args_sha256` and `if_version`. A `commit` is `invalid`,
  field `commit`.
- GET `/approvals/{id}/verify` (agent): query `kind=op`, `op`, `repo` and `args` (the line's SHA-256);
  answers `{ok, valid, why, version}`. The version pins the consume that follows. Only `approved`
  verifies: a consumed op approval was used once.

The change checks (`check`, `consume_fields`) refuse an op approval, and the op checks (`check_op`,
`consume_op_fields`) a change approval. The page draws an op card with the operation, its `what` labelled
as the agent's unsigned note, and its exact line, `run D-nnn` and then one `NAME=VALUE` a line; no head or
diff. `delegated.py request` asks for one, and `delegated.py run --approval` verifies and consumes it.

An agent never commits a file approval: the hub does ("Applying" below), and `gate land` and the
pre-push hook verify it again (`kitlib.ownerfiles.rules`). A file approval, used or not, holds until it is spent or 30 days after
the decision (`approvals.APPROVAL_LIFE_S`, through `approvals.approval_end`); an op approval for 24
hours (`approvals.APPROVED_TTL_S`). Spent: a commit that main as last fetched
(`refs/remotes/<remote>/<main>`) reaches carries its `Owner-Approval: hub:A-<n>` trailer
(`approvals.spent`), so the change is on main; the guard refuses any other commit that carries it then. The hub
learns of it from the landing feed (`spent` and `spent_at`, "landings/L-NNN"), for a later page only.
The guard judges a commit by its delta, not its exact parent: at the approval's base each approved path
is its base blob, and at the commit each is what the approved change gives on the commit's parent
(`approvals.delta_result`: the approved blob where the parent is the base or already the approved
blob, else a clean `git merge-file` of the parent, the base and the approved content), as a regular
file in the parent's mode (`approvals.delta_error`). So a branch rebuilt on a moved main still lands,
and a commit that undoes or adds to the approved change does not.

A decided approval that is not consumed is pending owner input (docs/hub-pm.md "Who handles a pending item"): for the
coordinator of its repository, until it is consumed, superseded or expires, and a denied one for 24
hours after the decision. The server pushes it to that coordinator at the decision and, if it is still approved and
not consumed, once more 4 hours before it expires (docs/hub-push.md "Push notifications").

An agent asks for one with `hub.py approvals add --title T --file PATH CONTENT_FILE [--file ...]
[--checkout DIR] [--repo R] [--head SHA] [--reason TEXT] [--onboard NAME]`, or the MCP tool `hub_approval_request`
(docs/hub-mcp.md); both build the body with `kitlib.ownerfiles.request` and post it to POST `/approvals`, and
neither decides nor applies a request. Each PATH (relative to the repository top, with `/`) gets
CONTENT_FILE's exact bytes as its content, read as UTF-8 with its line endings kept, so the blob is the
one the hub commits; the work tree is never read for it, since the hub needs the file still at its base.
The request names the checkout's current branch (a detached HEAD is refused). The base is PATH's blob at `--head` (default: the checkout's HEAD), none for a
file absent there; `--repo` defaults to the checkout's origin. It refuses before anything is posted, in
the builder's or `approvals.new_doc`'s words (`kitlib/ownerfiles/request.py`'s docstring lists them): a checkout that
is not a git work tree or has no HEAD or origin it can name, a bad head, no file, a path that is not a
plain repository path or that an owner approval may not carry (a render source in a kit checkout, a path
the repository's owner rules do not lock: `kitlib.ownerfiles.request.owner_paths_error` says where each is committed
instead), a new file the work tree already has, a file at head whose work tree copy git does not hash to
its base, unreadable, non-UTF-8 or over-`hubvalidate.MAX_CONTENT_BYTES` content, content that is the file at
head, content git would store as another blob (core.autocrlf or a text, eol or filter attribute changes it
on staging, so the applied file would differ from its own commit), and what `new_doc` refuses (`hubvalidate.MAX_FILES`,
`MAX_PATH`, `MAX_TITLE`, `MAX_REASON`). What the hub refuses comes back as the hub said it (`REFUSED
<code>: <message>`).

Known limits:
- `approvals add` (and `hub_approval_request`) cannot request a file delete: every file it names gets
  content. A delete is asked for by a direct POST `/approvals` with a null `content`.
- A request has no `from`: the document has no field for the session key that asked, so neither the verb
  nor the tool takes `--from`.

`GET /api/v1/snapshot` carries the collection whole, and `strong`: true only on the strong owner's call.
The page draws each request as a card in the Approvals section (`approvalCard`; Waiting and Decided tabs, docs/hub-using.md "Using the hub"), the pending ones counted in the Approvals
badge: its title, repo, head, reason, an onboarding request's "Adds launcher.repos NAME = PATH" and
the stored diff as text. Approve and Deny post the decide route
with the version the page read; they are disabled unless the snapshot says `strong`, and a refusal (a 403
included) is shown on the card in the server's words.

## Onboarding a repository

A new repository joins the machine with one file approval: its `.kit.json` (backlog store, data
roots), asked from a branch of a linked worktree of the new repository with `hub.py approvals add
--onboard NAME`. The request carries `onboard` {name, path}: NAME, a repository name (letters,
digits, `.`, `_`, `-`; `approvals.ONBOARD_NAME`), and the real folder of the checkout's main
checkout. The owner's approve adds `launcher.repos` NAME = path to the machine config's
`local.json`, then commits `.kit.json` on the branch ("Applying"); the coordinator's landing
pushes it, as every approved change. No agent writes `local.json`: POST only stores the request.

- On POST (`kitlib.hubsite.onboard.problem`, `invalid`, field `onboard`): the folder is absolute and
  its own real folder (no link or junction on the way), the top of a main checkout whose origin is
  the request's repository; it is not in or around the agents' temp folder, a folder holding the
  machine config, the PM repository or another `launcher.repos` folder; `launcher.repos` has neither
  NAME at another folder nor the folder under another name. A repository this machine already has
  a checkout of at another folder is refused; one it has at that folder, or none, is read there.
  NAME is checked against every name the hub has too (`onboard.hub_clash`): a `sessions.json`
  session key or hub repos/ alias of another repository refuses, and so does a repository the hub
  knows (`pm_start` repos and repo_paths, `sessions.json`, `launcher.repos`) as NAME at another
  folder, or under another name in or around the folder. The hub's names that cannot be read
  refuse.
- On approve and on `approvals apply` (`onboard.add`, before the file apply): the stored approval's
  signature is checked first (`approvals.check`: an `onboard` changed in the store file after the
  decision writes nothing), then the same checks run
  again, then the entry is written with `kitlib.machinesetup.machineconfig.set_key`: compare-and-swap
  on the bytes read, the file's layout kept, its folder's `.gitignore` made when missing, the file
  put back when the machine config cannot be read after. The same entry already there is no write,
  so a re-apply works. A refusal leaves the approval approved with `apply` {at, error}, and nothing
  is committed.
- The hub reads `launcher.repos` live (docs/launcher.md "launcher"): the checkout is found at once,
  with no hub restart. A read is kept for 60 s while `local.json` and `config.json` are unchanged,
  and a failed read for 5 s (`servesources.LAUNCHER_TTL_S`, `LAUNCHER_MISS_TTL_S`).

## Changing a repo group

`guard_repo_groups`, like every key of the PM repository's tracked `.pm-kit/config.json`
(docs/kit-json.md "Machine config keys"), is the owner's: the file is in the default owner paths
(`kitlib/config/schema.py` OWNER_PATHS), so an agent's commit of it is refused, and the guard
refuses an agent's write. An agent asks for a change with a file approval: the coordinator writes
the whole new file to its scratch folder and runs `hub.py approvals add --checkout <data worktree>
--title T --file .pm-kit/config.json <content file>` (the data worktree is the PM repository the
pointer names, a linked worktree of the kit's repository on the data branch, so the request is the
kit's and its decide push goes to the kit coordinator; another coordinator reads the result with
`hub.py approvals show A-<n>`).

- The card and `approvals show` give `widens` above the diff: one line per changed group, a path
  added and what it and the others now reach each way (each other's linked worktrees, and their
  coordinators each other's main checkouts), a path or group dropped, and `also changes: <keys>`
  for any other key that differs.
- The owner's approve applies it ("Applying") in the data worktree, on the data branch. Before the
  commit point, the probe `apiapprovals._at_base` refuses the apply when any approved path at HEAD
  is not its signed base blob (`HEAD changed <path> since the request: ask again`: the hub never
  merges this file or a group rules file, `kitlib.config.user` EXACT_APPLY, so what is committed is
  what the owner saw), and the probe `apiapprovals._policy_loads` when the file is not this
  machine's machine config (`kitlib.config.user.locate`) or the machine config does not load with
  the approved content beside the `local.json` on disk (`user.policy_problem`). A refusal leaves the
  approval approved with `apply` {at, error}, and nothing is committed.
- The guard reads the work tree's file, so the change counts at once; gitsync commits nothing of it
  and pushes the data branch with the hub's commit.
- The coordinator start's integrity line (`kitlib.coordinatorstart.configcheck`, on the one
  owner-commit check `kitlib.ownerfiles.committed`): a last commit of the file that is not the
  owner's passes only when the hub's apply made it (author and committer `PM kit hub
  <hub@pm-kit.invalid>`, `kitlib.ownerfiles.apply` AUTHOR), it carries exactly one Owner-Approval
  value `hub:<id>`, and the hub answers GET `/approvals/<id>/applied` valid for it. Anything else is the
  "someone other than the owner" line (with the hub's why when it answered), and a hub that cannot
  be asked is the "cannot check" line.
- The request's check (`request.owner_paths_error`) reads the data branch's own `.kit.json`: it must
  set no `owner.paths`, or list `.pm-kit/config.json` there, since a set list replaces the default
  (`owner.from_section`). The kit main's `.kit.json` does not matter: the apply's rules are main's
  and the tip's merged (`owner.merge` takes the union).
- On the data branch `tools/commit.py` is the only commit-level check of an agent's commit of the
  file: the data branch's `.kit.json` sets `repo.main_branch` to the data branch, so the pre-push
  hook treats a push of it as a main push, but its owner check (`prepush.owner_refusal`) runs only
  with `repo.push_block` on, and that is off there (the default).

Known limits:
- The owner commits a hand edit of the file before the first request: the request and the apply
  both refuse a work-tree copy that is not HEAD's.
- An apply while a gitsync pass has store files staged is refused by the nothing-staged check, and
  a gitsync commit between the checks and the branch move makes the compare-and-swap refuse: the
  approval stays approved and the owner applies it again.
- A start that reads in the short gap between the branch move and the end of the apply can see one
  DIRTY or "someone other than the owner" line; the next start clears it. If the put-back after a
  failed write or consume cannot move the branch back (a gitsync commit on the new tip), the commit
  stays, unconsumed, and still reads as applied: it is the signed change. A put-back that moved the
  branch but not the files leaves the file DIRTY until the owner commits or restores it.
- The applied route has no expiry: the exact signed change, as a single-parent commit with its
  trailer on the signed branch, reads as applied however old the approval is. Only the hub or the
  owner can make such a commit, and it can only be what the owner signed.
- The approval key is per machine: a second machine sharing the data branch gets valid false for
  this machine's approvals, so its start says "someone other than the owner" until the owner
  commits the file there.

## Group rules

A group's shared rules (what every member repository's CLAUDE.md or AGENTS.md would otherwise
repeat) live once, in the PM repository beside the machine config:
`.pm-kit/groups/<group>/rules.md`, where `<group>` is the group's key in `guard_repo_groups` and
only letters, digits, `_` and `-` (`kitlib.config.user` GROUPS_DIR, RULES_NAME). The folder is in
the default owner paths (`kitlib/config/schema.py` OWNER_PATHS), so the guard refuses an agent's
write and `tools/commit.py` an agent's commit.

- The kit header serves them (`kitlib.hookrun.header` group_text; docs/content.md "Kit header"):
  every start in a member's main checkout or one of its linked worktrees gets, after the kit's
  rules, `Group rules (<group>):` and the file's text, one block per group that lists the
  repository (as the guard reads `guard_repo_groups`), in name order. No group, no main checkout
  or a machine config that does not read gives no block.
- A file is served only while the one owner-commit check (`kitlib.ownerfiles.committed`) passes on
  git alone: tracked, unchanged, and last committed by the owner or by the hub's apply (author and
  committer the hub's, one `hub:<id>` trailer). Otherwise the block is one line, `Group rules
  (<group>) not served: <why>; tell the owner`, and nothing of the file: missing, unreadable, a bad
  group name, uncommitted changes, someone else's commit, an owner that cannot be told, or over the
  cap. A check that fails with an error is `not served: could not check: <error type>`; the header
  is never lost for it.
- No hub call on the start path: work never waits on the hub (the owner's rule). The hub's own
  judgement (GET `/approvals/<id>/applied`) is advice at the coordinator start: its machine config
  lines add one `group rules: ...` line per tracked rules file the hub does not take as its apply
  (`configcheck.groups`, one `git ls-files` and, only for a commit that is not the owner's, one
  GET each, one after another, each up to the start parts' timeout). The line stops nothing.
- The whole block is at most 3,000 characters (`header.GROUP_RULES_MAX`): groups are added in name
  order while they fit, a file that does not fit is its "over the cap" line, a reason is cut
  short, and once a bare line does not fit, later groups are dropped.
- A change goes by a file approval on the data worktree, as "Changing a repo group": `hub.py
  approvals add --checkout <data worktree> --title T --file .pm-kit/groups/<group>/rules.md
  <content file>`. The probe `_at_base` holds it to its signed base (the hub never merges it), and
  `_policy_loads` does not apply to it.
- The same folder holds the members' file template, `.pm-kit/groups/<group>/repo/` (`kitlib.config.user`
  TEMPLATE_DIR): `hub.py approvals add --from-template <group>` renders it into a member's
  CLAUDE.md, profile and `.kit.json` as one file approval (docs/install.md "Group template"). Its
  files are owner files like rules.md and are approved onto the data worktree the same way.

What the local check gives up against asking the hub at each start: the hub's answer proves the
commit is the exact change the owner signed; the local check proves only that the last commit
claims the hub's author and one trailer, which anyone who can commit to the data repository can
write. A forged commit needs a route round the kit's refusals (a process outside the kit's hooks, a
guard gap, or a commit made in another clone with no kit hooks and pulled in through the data
branch's remote), and is served to member sessions until the next coordinator start's advisory line
flags it.

Moving existing members to one rules file, owner paths only, each applied by the hub, in this
order:
1. One file approval on the data worktree adding `.pm-kit/groups/<group>/rules.md`: the shared
   text, reconciled from the members' copies. From its apply every member's start serves it.
2. Then one file approval per member, from a linked worktree of it: its CLAUDE.md (or AGENTS.md)
   trimmed to what differs, with the start line "Group rules arrive at start as 'Group rules (G):';
   if the block is missing or not served, work on and tell the owner." Until a member's trim lands
   its sessions read the shared text twice, which is harmless; the other order would leave a member
   with no shared rules. A member that adds Codex moves its shared text to AGENTS.md and has
   CLAUDE.md import `@AGENTS.md`, so the line has one copy both hosts read.

## Applying

The hub commits a file approval itself, when the owner approves it (the decide route) or later with
`hub.py approvals apply A-<n>` (the apply route, the owner's alone: the guard holds the verb for an
agent, docs/guard-owner.md). The steps are `kitlib/ownerfiles/apply.py`'s docstring; the route side is
`kitlib.hubsite.apiapprovals._applied`. An onboarding request's `launcher.repos` entry is added
first ("Onboarding a repository").

- Where: the request's `branch`, in the one linked worktree of this machine's checkout of `repo` that
  has it checked out (`apply.worktree_for`). The main checkout's branch, a branch no linked worktree
  has, or a request with no `branch` is refused.
- Checks, read-only and in order: the approval is signed, approved, unconsumed and unexpired for that
  worktree's repository (`approvals.check`), and the branch is the one it names (the signature covers
  it); the worktree's HEAD is the branch, with no merge, cherry-pick, revert or rebase in progress;
  every approved path is one an owner approval may carry, by the request's own check
  (`request.owner_paths_error`: no render source of a kit checkout, since the hub's commit renders
  nothing, and no path the owner rules below, read at HEAD, leave unlocked), which the hub's POST of
  a request does not run; each approved file of the work tree is HEAD's copy and the approved change
  applies on HEAD by the delta rule (`prewrite`, docs/commit.md "Owner approval" for the rule); the
  worktree's filters (`.gitattributes`, `core.autocrlf`: `git hash-object --path`) keep each approved
  file as its approved blob; nothing is staged, on an approved path or any other; the backlog's
  narrowed-scope check passes on the paths (docs/commit.md "A narrowed record"); for the PM
  repository's policy file, the load probe passes too ("Changing a repo group").
- The commit: made on a private index from HEAD's tree and the approved blobs (hashed as they are,
  no filters), one parent, the request's title and reason and `Owner-Approval: hub:A-<n>`, author and
  committer `PM kit hub <hub@pm-kit.invalid>` (`apply.AUTHOR`, never the owner), no hook. The
  owner-file rules (`kitlib.ownerfiles.rules.violations`) must pass it before the branch moves, read
  as `gate land` reads them (`kitlib.landing.checks` `owner_refusal`): the config the commit holds merged
  with main's (`<remote>/<main>` as last fetched, else the main checkout's HEAD), never the work
  tree's `.kit.json`, so an uncommitted edit there cannot loosen them. A main checkout that is not on
  its main branch is refused, as `gate land` refuses it: another branch's `.kit.json` would choose
  the rules.
- The module page: when the approved commit's `.kit.json` "modules" names a map the approval
  changes and a page the approval does not carry, the hub commits the page that map gives
  (`kitlib.modulemap.check` `page_of`, as `module_map.py --page --write` renders it) in a commit of
  its own on the approved one: author `apply.AUTHOR`, no trailer, so the approved commit still
  changes only the approved files. The page path passes the approved files' checks (a plain path
  of the work tree, a regular file at HEAD, the work tree's copy HEAD's, the filters, nothing
  staged, the probes), and the owner-file rules judge both commits: a page at an owner-only path
  refuses, and so does an approved map that does not load. A page HEAD holds already is no commit.
- The branch is moved by compare-and-swap from the HEAD the checks read to the tip (the page
  commit, else the approved one), then the files are written and their index entries set to the
  tip's. The decision (for an approve), `commit` (the approved commit: with a page commit the
  branch is one commit further), `consumed_at` and `applied` are one write pinned to the version
  the caller gave; the reply names the approved commit too.
- What cannot be applied stays `approved` with `apply` {at, error}: nothing is committed and the
  worktree is untouched. A failure after the branch moved puts the branch, the files and the index
  back and names anything it could not put back; so does a failed consume write.

The agent who asked sees the result in `hub.py approvals show A-<n>` and in a push ("applied" or
"unapplied", docs/hub-push.md "Push notifications"). On an unapplied one it puts the worktree right
(the reason names what: a file changed, something staged, the wrong branch) and the owner applies it
again. `tools/commit.py --owner-approval` is a usage error naming this (docs/commit.md "Owner
approval").

Known limits:
- A request with no `branch` (one stored before branches) is never applied: the owner asks again.
- A failed put-back of the branch after a concurrent commit on it (the compare-and-swap of `undo`
  refused) leaves the hub's commit in the branch's history, unconsumed: the reason names it.
- The hub's commit carries no `Co-Authored-By` line, so `tools/trailers.py` warns on it.
- The hub renders the module page with its installed kit's `kitlib/modulemap/page.py`, not the
  branch's: a branch that changes how the page is rendered writes the page again itself.

## landings/L-NNN
The landing feed: one event per branch `tools/land.py` landed, posted by the landing itself after the
push is verified and the landing lock released (docs/gate-landing.md "Landing feed"). The event is the land
ledger line's fields (`result.LEDGER_FIELDS`, picked from the same land record) and the extras
(`kitlib.landing.feed.EXTRA_FIELDS`); the types are `schema.FIELDS['landings']`.

| Field | Written by | Meaning |
|---|---|---|
| (doc id) | server | `L-001`, `L-002`, ...: the document's id, not a field; a higher number is newer |
| branch, tip, run_id, started_at, finished_at, verdict, code, summary, gate_once, escalated | agent | the branch's land ledger line, field for field |
| repo | agent | the repository's name (`records.place.repo_name`) |
| main_branch, main | agent | the main branch and the new main the landing pushed: one commit for every branch of a batch |
| records | agent | the backlog record ids the landing closed for this branch (a list, maybe empty) |
| mode | agent | the merged gate's mode, from its gate-OK record on the new main, or null |
| deploy | agent | the `Deploy:` trailer values of the tip's message, joined by `; `, or null |
| approvals | agent | `{A-<n>: sha}`: each hub approval a commit of main-before-the-landing..tip carries as its one `Owner-Approval: hub:A-<n>` value, with the newest such commit (`approvals.landed`); absent when there is none, so a hub older than the field still takes the event |
| posted_at | server | ISO time the hub took it |

Routes, below `/api/v1`: POST `/landings` (agent) adds one event: repo, branch, tip and main are required,
any other field is refused, and posted_at is the server's. Each file approval `approvals` names
that is `consumed`, is of the event's repo (the hub's repo name for its `repo` remote) and has no
`spent` yet is marked `spent` (its sha) and `spent_at` (the post's time); any other (not consumed,
another repo's or one the hub cannot name, an op approval, an unknown id) is skipped, since any agent
token may post an event, and the answer's `spent` lists the ids marked. GET `/landings` (any role) lists them newest
first, filtered by `repo`, at most `limit` (default `FEED_MAX`, 200). No route changes or deletes one.

Every event is kept; `GET /api/v1/snapshot` and the page carry the newest 200. An event is never pending
and never pushed: the feed is read, not answered. The post is best-effort with a 3 s timeout: a hub that
is down, has no agent token on this machine, does not answer, or is older than the route (a 404) is one
WARNING line in the landing's progress, and the event is dropped: no pending file, no retry. The landing's
outcome and exit code never change.

The page's Landings tab (`#landings`, under More on a phone) is a summary, drawn in the list with no side pane: one
card per repository (its landing count, and how many were not a clean pass), and in it one line per landing, newest
first. A line is the branch, the records it closed (each id with its title, looked up from the open and the closed
records the page already loads, by repo and id; the bare id when none is found), a result chip (Passed; Landed, not
gated; Failed, Refused and the other verdicts; a verdict the page does not know is shown as it is, and counts as not
clean), a Deploy chip when the tip carried a deploy note, and how long ago it was posted (read when the tab is drawn).
A landing that closed no records shows its gate summary where the records would be. A line opens in place to the
summary, tip, new main and gate (and the deploy note), with the event as posted in a "Raw event" fold; the event's data
format is unchanged. The filters are the tab's own and client side, over the newest 200 events the page holds: repo,
result (Passed, or Not a clean pass: any verdict but `pass`) and date (a quick range of 24 hours, 7 days or 30 days,
or from and to dates, which clear each other); Clear resets them, and they start fresh each time the tab is shown. A
date range that reaches past the oldest event held says the hub keeps only the newest 200.

## handoffs/C-NNN
A session's hand-off record: written beside its ready reply (skill session-handoff, Checkpoint step 4),
with the reply's word and state note path, through the MCP tool `hub_handoff_ready` or `tools/hub.py
handoffs add`. The types are `schema.FIELDS['handoffs']`; the source is `kitlib/hubsite/api.py`
docstring "Hand-offs".

| Field | Written by | Meaning |
|---|---|---|
| (doc id) | server | `C-001`, `C-002`, ...: the document's id, not a field; a higher number is newer |
| from | agent | the session's key: a launcher session key (sessions.json, read on each add), checked as a question's `from` is |
| kind | agent | `handoff`, `restart` or `stop` (`hubvalidate.HANDOFF_KINDS`): the ready reply's word; or `checkin`: a session started by a hand-off has read its note and taken over (the usage crossover stops the old session on it, docs/launcher.md "Usage crossover") |
| state_path | agent | the absolute path of the state note, on one line |
| at | server | ISO time the hub took it |

Routes, below `/api/v1`: POST `/handoffs` (agent) adds one record: all three fields are required and any
other is refused (`invalid`, naming the field: an unknown kind, a blank, relative or multi-line path, a key
the hub does not know). GET `/handoffs` (any role) gives `{items}`, the newest record of each session
(the highest id per `from`), sorted by key, or with `from=<key>` that key's alone (an unknown key: none).
Over the tunnel only, the state path is cut to `.../<its file name>`; every other caller gets it whole. Every record is
kept; none is pending or pushed, no route changes or deletes one, and `GET /api/v1/snapshot` leaves them
out. `hub.py handoffs [--from KEY]` prints `C-1 <kind> from=<key> at=<time> <path>` per session.

