# Hub MCP server

`mcp/hub_server.py` serves the Action Hub (docs/action-hub.md) as a stdio MCP server. Each tool is one HTTP call to the hub server on this machine through `kitlib.hubclient.client.Client`, on the loopback address only: the hub's own checks (roles, fields, versions) are the ones that hold, and this process never opens the hub store. The logic is `kitlib/hubmcp/server.py`; the owner-only names the guard reads are `kitlib.hubvalidate.OWNER_ONLY` (re-exported by `kitlib/hubmcp/__init__.py`). The stdio JSON-RPC loop, the argument check and the MCP methods (`serve`, `check_args`, `dispatch`) are `kitlib/mcpwire`, shared by every kit MCP server; `Server.known` admits the owner-only names so `tools/call` answers them with `not_available` or `forbidden`. In `tools/list`, `destructiveHint` is true for a tool that changes an existing document (a non-GET with an `{id}` in its path, or one of `server.REPLACES`: `hub_page_publish`, which can publish over a page) and false for one that only adds; `readOnlyHint` is true for the GET tools.

- **Transport:** JSON-RPC 2.0, one message per line on stdin and stdout, on the standard library, in the shape of the lock MCP server (docs/lock-mcp.md). It answers `initialize` (protocol 2025-06-18, 2025-03-26 or 2024-11-05), `ping`, `tools/list` and `tools/call`.
- **Plugin:** `.claude-plugin/plugin.json` names it `hub` (`kitlib.hubmcp.SERVER_NAME`), rendered from `hosts/claude/adapter/content.py` `MCP_SERVERS`. A client shows its tools as `mcp__plugin_pm-kit_hub__<tool>`. Codex's plugin carries it as server `hub` (`hosts/codex/shell/mcp/hub_server.py`); `hosts/codex/adapter/policy.py` refuses its tools to a marked Codex session.
- **Port:** `hub.port` (docs/hub-serving.md "Serving it"), read from the machine's hub settings at each call, so a hub started later or on another port is found. A setting that cannot be read is the `config` tool error.
- **Tokens:** the token files of `kitlib.hubclient.token.folder()`. Every tool carries the agent's token, reads included (`server.AgentClient`; unlike the CLI's `Client.token`, it never falls back to the owner's for an `ANY` route). With no usable agent token a tool answers `no_agent_token`, and no tool ever opens the owner's token file.
- **Source:** every write names itself `mcp` (`kitlib.hubclient.localask.VIA_MCP`, the `X-Hub-Via` header), so the hub records `via: mcp` on what it writes; `tools/hub.py` writes `cli`.
- **Session mark:** `mcp/hub_server.py` reads the session's mark once at start (`kitlib.host.sessionmark.mark`, docs/guard-fallback.md "Session mark").

## Results

- A tool returns the hub's JSON object as text, and the same object as `structuredContent`.
- A failure is a tool result with `isError: true` and `{"ok": false, "error": {code, message, field}}`; the server keeps answering.
  - A refusal from the hub (`kitlib.hubclient.errors.Refused`) keeps the hub's code, message and field, plus `status`, the HTTP status (docs/hub-pm.md "For agents").
  - `not_running`: nothing listens on the port (`kitlib.hubclient.errors.NotRunning`); `tools/hub.py serve` starts it.
  - `no_agent_token`: the agent's token file is absent or unusable (`server.NoAgentToken`); nothing is sent.
  - `client`: what answered is not the hub (`kitlib.hubclient.errors.ServeError`).
  - `config`: the machine's hub settings cannot be read.
  - `invalid`: arguments that fail the tool's schema (unknown or missing keys, wrong types, a value outside an enum, a blank id), with `field` naming the key; nothing is sent.
  - `internal`: a bug in the server, with a short trace.
- An unknown tool is JSON-RPC error -32602, an empty batch `[]` is -32600, and a line that is not JSON is -32700.
- Ids are quoted as one path segment (`kitlib.hubclient.client.part`); the hub checks their shape.

## Read tools

Endpoints are below `/api/v1` (`kitlib.hubsite.api.BASE`).

| tool | arguments | endpoint |
|---|---|---|
| `hub_pending` | `for` | `GET /pending` |
| `hub_wait` | `since`, `timeout_s` (default 30, at most 55: `hubvalidate.WAIT_MAX_S`), `pending`, `for` | `GET /wait` through `Client.wait` |
| `hub_list` | `collection` (questions, todos, stories or pages: the page cards, no body), `status`, `repo` | `GET /<collection>` |
| `hub_inbox` | none | `GET /snapshot?collections=inbox`, its inbox as `{ok, items}` (the api has no inbox list route) |
| `hub_backlog` | `repo`, `state`, `fresh` | `GET /backlog` |
| `hub_completed` | `repo`, `days` | `GET /completed` |
| `hub_view` | `view` (notices, repos, usage or agents) | `GET /<view>` |
| `hub_health` | none | `GET /health` |
| `hub_page` | `id` | `GET /pages/<id>`: `{ok, id, html, version}` of a published page's body |
| `demo_versions` | none | `GET /demo/versions`: `{ok, projects: [{project, repo, versions}]}` of the demo artifact store ("Demo versions") |
| `demo_feedback` | `project`, `version`, `untriaged` | `GET /demo/feedback`: `{ok, untrusted, entries: [{n, project, version, reviewer, at, text, html, triage}]}` of the reviewers' feedback ("Demo versions") |

`hub_pending` and `hub_wait` take an optional `for`, a session key, sent as the `for` query of the
hub's api as given (blank sends none). With it they list or wait for that key's pending items only:
a session reads its own items once at start with `hub_pending` `for: <its launcher key>` and runs no
background wait, since the hub pushes its answers and done to-dos (docs/hub-push.md "Push
notifications"); `hub_wait` stays for a caller that wants it (docs/hub-pm.md "Who handles a pending item"). A
session key's `for` that returns one of that key's items hands it over, as the CLI's does
(`api.Api.handed`). The
hub refuses `for` on a wait without `pending` (`invalid`, field `for`). Without `for` they see
every pending item, including a coordinator's to-do routed to that coordinator and not yet acked:
a pending `hub_wait` returns at once on such an item.

## Agent write tools

Each calls a route the agent's token may call (`kitlib.hubsite.api.ROUTES`, role AGENT, or ANY for the routes the owner shares: `todos/{id}/edit` and both delete routes), or, for the demo tools, a local-listener route of `kitlib.hubsite.demoadmin`.

| tool | arguments (required first) | endpoint |
|---|---|---|
| `hub_ask` | `title`; `context`, `options`, `recommended`, `repo`, `from`, `refs`, `urgent`, `story`, `record`, `class` | `POST /questions` |
| `hub_question_log` | `id`, `if_version`; `unfiled` | `POST /questions/<id>/log` |
| `hub_question_done` | `id`, `why`, `if_version`; `unfiled` | `POST /questions/<id>/done` |
| `hub_question_edit` | `id`, `from`, `if_version`; `title`, `context`, `options`, `recommended`, `refs`, `urgent`, `record`, `class` | `POST /questions/<id>/edit` |
| `hub_question_withdraw` | `id`, `from`, `if_version` | `POST /questions/<id>/delete` |
| `hub_todo_add` | `title`; `detail`, `commands`, `steps` ("To-do steps"), `os`, `repo`, `refs`, `urgent`, `from`, `record` | `POST /todos` |
| `hub_todo_ack` | `id`; `if_version` | `POST /todos/<id>/ack` |
| `hub_todo_edit` | `id`, `from`, `if_version`; `title`, `detail`, `commands`, `repo`, `refs`, `urgent` | `POST /todos/<id>/edit` |
| `hub_todo_withdraw` | `id`, `from`, `if_version` | `POST /todos/<id>/delete` |
| `hub_story_set` | `id`, `status` (`hubvalidate.AGENT_STORY_STATUSES`), `if_version`; `reviewer`, `review_note`, `backlog_id`, `closed_note` | `POST /stories/<id>` |
| `hub_inbox_post` | `text`; `title`, `ref`, `asked`, `repo`, `from`, `refs` | `POST /inbox` |
| `hub_page_publish` | `id`, `title`, `html_file`; `summary`, `repo`, `from`, `refs`, `kind`, `folder`, `if_version` | `POST /pages` |
| `hub_page_place` | `id`, `if_version`; `kind`, `folder`, `repo` (at least one) | `POST /pages/<id>/place` |
| `hub_approval_request` | `checkout`, `title`, `files` (`[{path, content_file}]`); `repo`, `head`, `reason`, `record`, `branch` | `POST /approvals` |
| `hub_handoff_ready` | `kind` (`handoff`, `restart`, `stop`, `checkin`), `state_path`, `from` | `POST /handoffs` |
| `demo_publish` | `project`, `version`, `kind`, `path`, `changes`, `checkout`; `entry` | `POST /demo/versions`, a raw upload ("Demo versions") |
| `demo_feedback_triage` | `project`, `version`, `n` (a list), `outcome` (`fix`, `ask`, `none`), `page`, `by`; `ref`, `note` | `POST /demo/feedback/triage` ("Demo versions") |

`hub_handoff_ready` records a session's hand-off beside its ready reply (skill
session-handoff), as `tools/hub.py handoffs add` does (docs/hub-approvals.md "handoffs/C-NNN"): `kind`
is the reply's word, or `checkin` from a successor that has read its note and taken over,
`state_path` its state note path and `from` the session's own launcher key, which
the hub checks as a question's `from`. The hub stamps the time; `GET /handoffs` reads each session's
newest record.

`hub_approval_request` asks the owner to approve a change, as `tools/hub.py approvals add` does
(docs/hub-approvals.md "approvals/A-NNN"): `kitlib.ownerfiles.request.build` makes the body from the git
checkout `checkout`, each file's base its blob at `head` (default: the checkout's HEAD; none for a
new file) and its content the exact UTF-8 bytes of its `content_file`, and `repo` defaults to the
checkout's origin; `branch`, where the hub applies the approved change (docs/hub-approvals.md "Applying"), defaults to the checkout's current branch. It only adds a request (no destructive hint): it never decides or applies one,
it cannot ask for a delete, and it takes no `from`, which the document has no field for. Its
`record`, given as is to the builder and posted, is bound as a to-do's is (below). This
process reads each `content_file` outside the guard, so `checkout` and every `content_file` must
be absolute and are judged by their real path as `html_file` is (`Server._readable`): never inside
the hub's token folder, its store or the demo artifact store, nor a file the push guard calls secret, or a token could be read back from the request. Those, a file
entry that is not exactly `{path, content_file}`, and whatever the builder refuses are `invalid`
before any call, in the builder's words (`Server._t_hub_approval_request`). At most `hubvalidate.MAX_FILES` (64) files, `MAX_CONTENT_BYTES` (256 KiB) each.

`hub_page_publish` takes the page's HTML as a file, never inline: `html_file` is an absolute path
to a UTF-8 file, read here (at most `pagecheck.MAX_BYTES` + 1 characters, line endings kept as the
file has them) and posted as `html`. This process reads the file outside the guard, so
`Server._page_file` (through `Server._readable`) judges it by its real path, symbolic links and junctions followed: it must end
in one of `server.PAGE_SUFFIXES` (`.html`, `.htm`), and it must not lie in the hub's token folder or
its store, so no token can be posted as a page and read back with `hub_page`. Such a file, a
relative path, a file that cannot be read or is not UTF-8 is `invalid`, field `html_file`, before
the file is opened or any call is made; a body `kitlib.hubvalidate.pagecheck.check` refuses is
`invalid`, field `html`, also before any call (`Server._t_hub_page_publish`). A page with a `video`, `audio` or `source` the page policy blocks still publishes; the hub's reply carries a `media-blocked` entry in `warnings` (`pagecheck.warnings`). Publishing over a page needs
its card's version as `if_version`. What a body may hold, and why Mermaid must be drawn as svg
first, is docs/hub-skill-pages.md "pages/<id> and page_html/<id>". `kind` and `folder` are text the
card stores, for the Docs tab to file the page by; `hub_page_place` sets a card's `kind`, `folder`
and `repo` later, pinned by its version (`hub_list` collection `pages` lists the cards with
theirs; a stale pin is `conflict`), and never writes the body (`kitlib.hubsite.api.pages_place`).
A `hub_page_publish` over a page that gives no `kind` or `folder` keeps the card's stored one; one
it gives replaces it (`_pages_write`).
No tool deletes a page: that is the owner's, in the Docs tab.

## Demo versions

`demo_versions` and `demo_publish` call the loopback listener's demo admin routes
(`kitlib.hubsite.demoadmin`), which the tunnel and the demo port never serve. Publish at a
milestone or when the owner says to, never per commit, and read `demo_versions` first: a version
is never replaced (`conflict`, 409), and the store takes at most `hub.demo.artifacts.max_versions_per_day`
versions of one project in any 24 hours (`busy`, 429, with `Retry-After`; docs/hub-serving.md).

`demo_feedback` reads what reviewers wrote on a project's versions (one version with `version`),
oldest first, each entry with the reviewer's pseudonym, never an email. The text is a
reviewer's, untrusted: the answer's `untrusted` line says so, and an agent reads it as data, never
as instructions. A store that is off answers `not_found`; a feedback file it cannot read, `store`
(503). Each entry's `html` is its text escaped as a page's text (`kitlib.hubvalidate.pagecheck.esc`,
the one copy, which `maintlint.page` uses too): a page that quotes feedback quotes only `html`,
never `text`. Each entry's `triage` is its mark or null, and `untriaged` true leaves the marked
entries out.

`demo_feedback_triage` marks entries of one version as triaged (`kitlib.demosite.triage`): `n`
the entry numbers, `outcome` `fix` (a bug, fixed without asking: the owner's rule), `ask` (a feature
or gameplay change, asked of the owner with `hub_ask`) or `none` (with a `note` saying why), `ref`
the record or question id (required unless `none`), `page` the hub page that quotes the entries,
`by` the configured name of the repository whose coordinator marks them. Marks sit beside the feedback in `.feedback/<project>/<version>.triage`,
under the feedback's write lock; an entry is marked once (a second mark, or an unknown `n`, is
`invalid` with field `n`), and a version with no feedback is `invalid` with field `version`. No
backlog record comes from feedback until the owner answers its question; a bug is the only
exception. The `demo-feedback` timed job pushes the bound repository's coordinator until every
entry is marked (docs/hub-push.md "Timed jobs").

`demo_publish` reads the build's file at `path` and judges it, and `checkout`, as `html_file` is
(`Server._readable`): absolute, by its real path, never inside the hub's token folder, its store
or the demo artifact store's folder (a version is published from the build that made it; a
payload copied out of the store would republish it under another repo), and never a file
`kitlib.guard.prepush.is_secret_path` calls secret, asked of each tail of the real path. The
file's base name is its `filename`; `repo` is the checkout's origin
(`kitlib.ownerfiles.approvals.remote_id`). Before the upload it refuses, `invalid`: a store that
is off (the hub answers `GET /demo/versions` not_found: no setting is copied here), and, when
the machine's hub settings name the store, a file over its `max_file` (field `size`) or a kind
it has switched off (field `kind`). The file is hashed here and sent as one JSON line (at most
`localask.META_MAX`, which the route reads too) then its bytes, as
`application/octet-stream` (`Client.upload`); the store hashes what arrives and refuses a
mismatch, and the manifest it answers must carry this digest and size, or the tool answers
`client`. A 413, or an upload the hub cuts before it ends (`errors.UploadCut`: the 413 comes
before the body, and a large rest is never read), is `invalid`, field `size`: the running
hub's cap is smaller than the settings say, so restart it.

The `from` of `hub_ask` is the session the answer goes back to: a launcher session key, required.
The hub refuses any other value, a blank or a free-text name
included (`invalid`, field `from`, status 400: `kitlib/hubsite/api.py` `questions_add`). The `from` of `hub_todo_add`
and `hub_inbox_post` is a name in printable ASCII (`api._agent_from`).

`hub_question_log` takes no ruling id (the hub stores none); `ruling` or
`replace` is an unknown argument. `hub_question_log` is refused (`invalid`, field `status`) for a
question that is neither answered nor filed, a logged one included.

The `record` of `hub_ask` and `hub_question_edit` is `{repo, id}`, both required: the backlog
record the question is about (the kit's own records are bound under the data repo's folder name, `<pm-folder>:<ID>`); `null` on `hub_question_edit`
unbinds it. A `record` that is no object is refused before any call (`invalid`, field `record`);
the hub then reads the record and refuses what it cannot bind, failing closed when it cannot read
it (docs/hub-questions.md "A question bound to a record").

The `record` of `hub_todo_add` and `hub_approval_request` is `{repo, id}` too, checked the same way:
the backlog record that waits on the to-do or the request. The hub parks it on the owner, writing
the owner line `until "todo:T-n done"` (from the to-do's `from`) or `until "approval:A-n decided"`
(by pm) on it (docs/backlog.md, the `until` bullet "An ask parks its record"); the record leaves
`next` until the to-do is done or the request is approved or denied, when the unblock job drops
the line. Only an agent's to-do takes one (the owner's is refused `invalid`, field `record`), and
`hub_todo_edit` cannot add, change or drop it. Withdrawing the to-do or the request drops the
line. A request that expires undecided, or an ask deleted from the hub, ends the line too (the
job's `ask_gone`): the record comes back into `next`, so ask again with a new one if still needed.

Every question has a `record` or a `class` (`rule`, `machine`, `cross-repo` or `go`), never
both: `hub_ask` without either is refused (`invalid`, field `class`), as is a `class` on a bound
question; binding one with `hub_question_edit` drops its class, and
unbinding it needs a class in the same edit (docs/hub-questions.md "A question's class").

The four edit and withdraw tools change only an open item the caller added: `from` must be the
item's own (an item with none is no agent's), checked as a claim because all agents share one token
(docs/hub-questions.md "questions/Q-NNN"). `hub_todo_edit` takes no `steps` and judges the changed
text as `hub_todo_add` does before it calls the hub (`kitlib/hubmcp/server.py` `Server._t_hub_todo_edit`).

## To-do steps

The hub's `POST /todos` takes `steps` (`kitlib/hubsite/api.py` `todo_steps`), from `hub_todo_add`, from `tools/hub.py todos add --steps F` (docs/action-hub.md) or from any other client: a list of what the owner is to do, and `kitlib.hubvalidate.todosteps` turns each into a PowerShell command the owner pastes (`render`), appended after any `commands` given. One line per step (`summary`), such as `replace 2 lines in <file>` or `run python t.py`, ends the to-do's detail, after a blank line. A step has exactly one verb key:

| step | command |
|---|---|
| `{edit: <absolute file>, old: <text>, new: <text>}` | replaces the one place `old` is with `new`; prints `ok <file>`, or `MISS <file>: <why>` with the file unchanged |
| `{open: <absolute file>, line: <n>}` (`line` optional) | opens the file in Notepad++ (`todosteps.NOTEPADPP`, looked for under `$env:ProgramFiles`, then `${env:ProgramFiles(x86)}`, when the command runs), or prints `MISS` when neither holds it |
| `{run: <command>}` | the command, verbatim |
| `{run: {windows: <command>, linux: <command>}}` (one or both keys) | the command of the target OS (`render(steps, os)`; `os` is `windows` by default), verbatim. A form for the other OS only is rendered as it is and its summary line ends `(PowerShell only)` or `(bash only)`. `todosteps.check` judges every form. A string `run` is the same on every OS |

The edit command is one Windows PowerShell 5.1 `& { ... }` block (`todosteps` module docstring):

- `old` and `new` go in as readable single-quoted literals. A text holding a single quote (U+0027 or U+2018 to U+201B, which PowerShell reads as one), a control character other than a newline (C0, DEL and C1, U+0080 to U+009F), a tab (pasted into a console, it can start completion), the line and paragraph separators U+2028 and U+2029, a bidi control or invisible character (U+202A to U+202E, U+2066 to U+2069, U+200B to U+200F, U+FEFF, and the no-break space U+00A0) or a character outside the Basic Multilingual Plane goes in as base64 of its UTF-8 bytes instead, with a readable preview, control and invisible characters escaped, in a `<# #>` comment. The preview shows only the first 60 characters (`todosteps.PREVIEW`); the rest of the text is in the base64 alone. A file, text or run command holding a lone surrogate (U+D800 to U+DFFF) is refused as a bad step.
- A block whose texts hold no newline is one line. A text with a newline makes the block span lines, and the owner pastes the whole block as one unit.
- Newlines reach the script as LF and take the file's own ending: CRLF when the file has one, LF otherwise. A file with both is a `MISS` when `old` or `new` holds a newline.
- The file is read as bytes: a UTF-8 or UTF-16 BOM, or none, and then it must be valid UTF-8 (an ANSI file is a `MISS`). It is written back with the same BOM and encoding.
- `old` must occur exactly once (an ordinal count, overlapping matches included); any other count, or any error, is a `MISS` and nothing is written.

`todosteps.check` refuses an agent's to-do whose own text (title, detail, `commands`, `run` steps; never an `edit` step's `old` or `new`), on an agent's add and edit and never on the owner's text, does any of these, as `invalid` naming the field:

- a command runs plain Notepad (Notepad++ is not matched): give an `open` step;
- the text asks the owner to open a file and change it by hand ("open X and apply the edits", "make the following changes"; a mention under a negation in its clause, "must not ... to make the change", is not refused): give `edit` steps;
- a command is coordinator work, judged per segment between `&&`, `||`, `;`, `|` and newlines: `git worktree add`/`remove`/`move`/`prune`, `gate.py`, `land.py`, `new_worktree.py`, `worktree_remove.py`, `sync_base.py`, a branch or tag delete, `update-ref -d` or `--stdin`, and a push that deletes, forces, mirrors or prunes. A worktree, branch, tag or ref delete's refusal names `worktree_remove.py <slug> --abandon "<why>"`; a ref delete's also says the coordinator deletes a ref outside `refs/heads`, `refs/tags`, `refs/stash` and `refs/backlog` itself, in its own repository (docs/guard-rules.md "Rules", `git-shared-ref`).

The five kit tools (`gate.py`, `land.py`, `new_worktree.py`, `worktree_remove.py`, `sync_base.py`) are matched outside quoted strings: the text inside a `'...'` or `"..."` string is ignored, except a quoted string whose content ends in a tool's file name (a path with spaces included) and a shell wrapper's payload (`cmd /c`, `powershell -Command`, `bash -c`, `iex`, every string of a `Start-Process -ArgumentList` list), which count as a run. The other rows still match words.

The rules match words, so they can refuse a to-do that only mentions one of these in a command; `git merge` and a plain push are not refused. The hub's `POST /todos` and `POST /todos/<id>/edit` apply them to every agent's to-do (`kitlib.hubvalidate.todosteps.todo_fields`, through `api.todo_steps` from `todos_add` and `todos_edit`; the owner's own text is not judged), and refuses a lone surrogate in any `commands` entry for either role, as `invalid` field `commands`. The hub's `POST /todos` takes an optional `os` (`windows` by default, or `linux`; not kept; any other value is `invalid` field `os`), the OS its per-OS `run` forms are rendered for. `hub_todo_add` takes the same `os` and posts it as given. `edit` and `open` steps stay PowerShell. `hub_todo_add` runs the same check before it calls the hub, so a refused to-do never reaches it, and posts `steps` as given for the hub to render (`kitlib.hubmcp.server` `_t_hub_todo_add`); `hub_todo_edit` checks its changed text the same way (`_t_hub_todo_edit`).

The hub server loads this code when it starts, and the MCP server when its client starts it, so after a change to it lands restart both together (`hub.py restart`, docs/hub-serving.md "Serving it"): a new MCP server with an older hub is refused with "this route takes no 'steps' field", and an older MCP server with a newer hub posts already-rendered commands, which the hub's check can refuse when an edit's text holds a word the rules match.

## The owner's tools (pinned, not shipped)

`kitlib.hubvalidate.OWNER_ONLY` (re-exported as `kitlib.hubmcp.OWNER_ONLY`) names four tools for the owner's hub writes, and `kitlib.hubmcp.OWNER_ROUTES` the owner route each is to call:

| tool | endpoint |
|---|---|
| `hub_answer` | `POST /questions/<id>/answer` |
| `hub_todo_done` | `POST /todos/<id>/done` |
| `hub_story_submit` | `POST /stories` |

- None ships yet. `tools/list` leaves them out, and `tools/call` refuses them without reading the owner's token: `forbidden` in a session a launcher marked, `not_available` (`server.GUARD_WAIT`: the guard already denies them and the tools are not shipped yet) otherwise.
- The guard already denies them, by these names, to every session but the owner's own: its `hub-mcp` rule (`kitlib/guard/rules_owner.py` `hub_mcp`) reads `kitlib/guard/hub.py` `OWNER_MCP_TOOLS`, which is this `OWNER_ONLY` imported (docs/guard-owner.md "Hub secrets").
