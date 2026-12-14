# Action Hub design

Low-level design of `kitlib/hubvalidate`, `kitlib/hubclient`, `kitlib/hubsite`, `kitlib/hubjobs`, `kitlib/hubbacklog`, `kitlib/hubmcp` and `kitlib/autotasks`. The high-level design is ARCHITECTURE.md ("Action Hub") and wins on a conflict.

## Contract

- **One hub server per machine** (`tools/hub.py serve`) holds what waits on the owner: questions, to-dos, approvals, story intake, the owner's inbox, published pages, the landing feed, and the lock section.
- **Four listeners.** The local one tells callers apart by token and role. The tunnel listener is the only remote door to the hub, and its only gate is the access token check: a token it refuses is not the owner. The demo listener (off unless `hub.demo` is set) is a door with no hub power: it is never given the Api, no request on it carries a hub role or the strong mark, it reads no hub credential, and it has no admin route (the demo's admin is the local listener's own `demoadmin.py` routes and hub Api routes, never the tunnel's). It lets in only a reviewer: a token of the demo's own Access application (`hub.demo.aud`, never `hub.access.aud`) whose email is on the reviewer roster, answered as the reviewer role, which no Api takes. The view listener (`view.py`, off unless `hub.demo.view` is set and the demo and its store are up) serves a reviewer's site versions under `/s/<project>/<version>/` on a host of their own: no Api, the demo listener's own gate object, a host rule that answers only `hub.demo.view.host`, a fixed CSP whose every fetch source is the version's own path, COOP always and COEP when the version is isolated, and a 404 for any request that sends a `Service-Worker` header, so no site registers a worker of its own. Its known limit, accepted and stated at its worst case: direct reads of other projects and of Cloudflare Access's identity page are closed, but a site's script can still open a same-origin popup and read its DOM, which can reach the other projects the reviewer may see and the reviewer's email (docs/demo-remote-access.md "Hosted sites").
- **/api/ refuses cross-origin requests on every listener.** A write needs exactly one Origin that names its Host; a read under `/api/` is refused when it sends a `Sec-Fetch-Site` other than `same-origin` or `none`, or an Origin that does not name its Host (`httpd._origin_refusal`).
- **Owner writes are the owner's.** Answering, marking done, approving, sending and deleting are not agent tools; the guard refuses an agent the hub's secrets and its owner verbs.
- **The split.** `hubvalidate` is the data's shapes: field tables, constants, the page check, to-do steps; pure, no I/O. `hubclient` is everything another package needs to talk to the server: settings, the token, the client, its errors, the push result words, the stale-code notice. `demosite` is the demo portal's data (the versioned artifact store and the reviewers' feedback): no HTTP and no import of `hubsite`; the demo listener reads it. `hubsite` is the server. Nothing below the apps layer imports `hubsite`.
- **Nothing waits on an answer.** An agent posts, goes on with other work, and is told by push when the owner acts: the server tells the session that asked through the host's push delivery (one not running: its `by` coordinator, else its repository's live coordinator, which takes it up; docs/hub-push.md "Push notifications"). With no delivery the hub serves as before.
- **The hub is the owner's proxy for the backlog.** A bound ask parks its record; when the ask is answered the hub lifts the block itself (`hubjobs.unblock_conditions`).
- **Timed jobs** are modules of `hubjobs`, one thread each, run by `hubsite.jobs`. The server is handed its jobs at start; it does not import them.
- **The store** is one folder of JSON documents in the PM-data worktree, checked against `hubvalidate`'s field tables before every write, and synced by git on its own schedule.
- **Automatic tasks** (`autotasks`): the hub's schedules, run on this machine by a tick the scheduler fires.
- **A running server restarts itself** through its scheduled task once newer hub code has landed.

## Packages and files

| Path | Holds |
|---|---|
| `hubvalidate/` | Field tables and checks, `pagecheck`, `todosteps`, `attachcheck` (what an attached file may be: type, size, name, signature; the local paths a text names), the API's constants |
| `hubclient/` | `settings`, `token`, `client`, `localask`, `errors`, `scrub` (a URL's user and password taken out of a text), `push` (result words), `codestale`, `ownersettings` (the owner's settings docs: ids, the one parser, applying the switches) |
| `demosite/` | `artifacts`: the demo artifact store, one folder per project and version with its manifest and payload (a site's zip also unpacked, in `site/`); publish under a write lock, reads with none. `sites`: unpacking a site's zip, refusing any member that could leave its folder (the `kitlib.fs.names` plain-path rule), a link, a case-blind clash, or bytes past the cap. `feedback`: the reviewers' feedback, one JSON file per project and version under the store's `.feedback/`; text only, capped, its control, bidi and zero-width characters refused, a bound per reviewer per day and per version, written under its own write lock. `triage`: each entry's triage mark (outcome, ref, page), beside its version's feedback, written under the feedback's write lock; the escaped form of a text is the route's (`hubvalidate.pagecheck.esc`), never demosite's |
| `hubsite/store.py`, `schema.py`, `storecheck.py`, `gitsync.py` | The store and its sync |
| `hubsite/api*.py` | The verbs as functions over the store, one file per family (ask, to-dos, approvals, pages, posts, log, lock, schedules, settings, skills, read, demo reviewers) |
| `hubsite/httpd.py`, `auth.py`, `access.py`, `tunnel.py`, `demo.py` | The listeners and who a request is |
| `hubsite/demoadmin.py` | The demo artifact store's admin on the local listener alone: list versions, publish one as a streamed upload (`httpd.RawRoute`), and read the reviewers' feedback (marked untrusted) |
| `hubsite/attachments.py` | The files a question, to-do or approval carries (docs/hub-records.md "Attachments"): the upload route (local listener) and the read route (local and tunnel), binding an add's entries, the warning for a named local file left unattached, release on withdraw, the sweep |
| `hubsite/view.py` | The demo's view listener: one site file of a version the reviewer may see, behind the demo's gate, with the fixed CSP, COOP and COEP; the types it serves (`TYPES`) |
| `hubsite/reviewers.py` | The demo's reviewer roster: each reviewer's email, the pseudonym the hub drew, the projects it may see; the owner changes it through `apidemo.py`'s routes |
| `hubsite/serve*.py`, `control.py`, `selfrestart.py`, `autostart.py` | The server wired from its parts, split by responsibility; stop, restart, the sign-in task |
| `hubsite/web/` | The page, static files served as they are (`httpd.static_file`), no build step: `index.html` (head, the one `<style>`, markup, then the script tags), `hub.css` (tokens and shell rules), and thirteen classic scripts loaded in this order and sharing one global scope: `hub-core.js` (state, routes, transport, `el`, render, draw), `hub-info.js` (Usage, Notices, Agents, Landings, Skills, Parked, Inbox), `hub-pure.js` (the pure functions between the `pm-pure` markers), `hub-work.js` (edit cards, To-dos, Backlog lists, story card), `hub-record.js` (the record page, Questions, Approvals list, More, Settings), `hub-list.js` (list and detail rows, Automatic tasks), `hub-findings.js`, `hub-home.js` (Home, the machine strip), `hub-schedule.js`, `hub-cards.js` (approval and question cards), `hub-docs.js` (Docs, the reader and its policy), `hub-demo.js` (Demo reviewers), `hub-main.js` (section pick, keys, add form, the read and watch loop). Each file stays under the size line (`tests/modulemap/test_size_line.py`) |
| `hubsite/hublog.py` | The hub log (`hub.log` in the token folder: error, note and slow lines) and the size-capped append that it and push's undelivered file share |
| `hubsite/push.py`, `jobs.py`, `derived.py`, `backlog.py`, `recordwrite.py`, `lockdoor.py`, `repoweb.py`, `skilledits.py` | Push, the job runner, views read from other tools' files, the backlog views and writes, the lock door |
| `hubsite/cli/` | The work of each `tools/hub.py` verb, which takes the tool's `out` as its one writer: `common` (what the verbs share), `usage` (the verbs' names, their usage examples and the checks of option values), `server` (serve, status, open, unpair, stop, restart), `task` (the sign-in task or Linux job, in words), `setup` (setup, validate), `asks` (questions to wait), `pages` (pages, skill-edit), `approvals`; the tool's parser is `tools/_hub_args.py` |
| `hubjobs/` | One job per file: demo feedback (its store's counts handed in as `Sources.demo_untriaged`: hubjobs never imports `demosite`), fill watch, coordinator restart, usage crossover, session watch, store commits, store upkeep, reminders, unblock conditions, plugin refresh; `_crossover_decide.py` holds the usage crossover's decisions and `_memory_recycle.py` the coordinator restart's memory recycle, `_` parts that makers() skips |
| `hubbacklog/` | The Current backlog and Completed tabs |
| `hubmcp/` | The hub's API as MCP tools: the agent's reads and writes only |
| `autotasks/` | `due`, `tick` |

## State

The hub store, in the PM-data worktree: one writer (the server) under the store's tree lock. Every write fsyncs its temp file before the rename; a file a crash left all NUL bytes is set aside in `_corrupt/` at open (docs/hub-serving.md, its Damaged files bullet). Each job keeps its own small state file in the store folder. The demo artifact store is apart: its folder is `hub.demo.artifacts.dir`, which must be outside every git work tree (pm_data's among them), so a payload is never committed; a published version is never changed, and a switched-off kind is hidden but still counts toward the caps. The reviewers' feedback lives beside it, in `.feedback/` under the same folder, one file per project and version: added to, never edited, under its own write lock; each version's triage marks are a `.triage` file beside it, each entry marked once. The one exception to the store being synced: attached files live in `_attachments/` under the store folder, as `<sha256>.<ext>` blobs, beside a `.gitignore` of `*`, and `gitsync.skipped` skips that folder too, so they are never committed; a `git clean -x` of the PM-data worktree removes them, and a card then shows each one as not on this machine. They are removed only by their item's withdrawal or the upload sweep, each only once a blob is more than 24 hours old and no item names it. The server's token and the tunnel's keys are secrets the guard closes to agents. The demo's reviewer roster (`demo-reviewers.json`) lives in the token folder too, machine-local and never synced: read once at start, written whole on each owner change; a file it cannot read starts an empty roster, so nobody gets in, and a hub note says so.

## Errors

`hubclient.errors`: `NotRunning`, `ServeError`, `Refused`, `TokenFileError`. A caller that cannot reach the hub says so and carries on; no kit tool blocks on the hub except the ones whose job is to wait. `HubError` inside the server becomes the API's error body.

## Adding to it

A new collection: its fields in `hubsite/schema.py` (`FIELDS`), its routes in one `api<family>.py`, its MCP tools in `hubmcp` if agents use it. A new timed job: one module in `hubjobs`. A new thing another package must ask the hub: a function in `hubclient`, never an import of `hubsite`.

## Tests

`tests/hubsite`, `tests/demosite`, `tests/hubjobs`, `tests/hubmcp`, `tests/hubclient`, `tests/hubvalidate`, `tests/autotasks`. A job is tested with a fake clock and fake delivery.

## Reference

docs/action-hub.md (the index of the hub's topic docs), docs/hub-mcp.md, docs/hub-push.md, docs/hub-serving.md, docs/hub-remote-access.md, docs/hub-fill.md, docs/launcher.md ("Hub restart", "Usage crossover").
