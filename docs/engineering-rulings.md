# Engineering rulings

Engineering questions go from coordinators and workers to the repository's consultant (`consultant-<repo>`, content/roles/consultant.md). The consultant decides them, and answers an owner-policy question a standing rule covers from the repo's rulebook (`ledger.py rules --repo <repo>`, citing the key), unless they fall in an owner-only class, or the owner has asked to review that design; those go back to the coordinator. A coordinator whose repository has no consultant running starts it with `launch.py consultant --repo-path <main checkout>` (never the dispatch tool), then sends the question. Two refusals: a live consultant already running (kitlib/launcher/start.py, one per repo) means send the question to it; full accounts (kitlib/launcher/accounts.py check_headroom) means the coordinator decides the question itself, notes it, and keeps working.

## What stays owner-only
- Anything that changes or supersedes one of the owner's own rulings.
- Realism and game feel: what a player or bot may see or do, timings, detection risk.
- Security: permissions, settings, the classifier, credentials, hooks that guard owner files.
- Money and accounts: purchases, cloud credit, which game accounts are used, bans.
- Priority 1: one owner entry per change.
- Go-live and live-client runs, and removals of owner files.
- Anything the owner has flagged for review (see below).

A pre-emption is not owner-only: it is the coordinator's call, `pull <ID> --reason "<why>"` (owner direction, 2026-12-02).

Everything else is engineering. Examples: API shapes, class versus record, signatures, module layout, test strategy, which of several fixes, scope splits between records.

## How an agent asks
One SendMessage to `consultant-<repo>` (ListAgents finds it):
`ENG <repo> <item>: <question> | options: a) .. b) .. | rec: <x> | why: <one line>`
The asker keeps working: an engineering question never parks an item for long.

## How the consultant handles it
1. Classify it. Owner-only, flagged for review (`eng_review`), or one that would overturn a ruling: answer "not mine: an owner question" and send it back to the coordinator, which sends owner-only and flagged ones to the hub as a question, and the item parks.
2. Otherwise decide and answer the asker. The call is kept in the consultant's notes file, not logged in the ledger.
3. Send it back to the coordinator instead when unsure, when the change is hard to reverse, or when it crosses repos.

## How the owner keeps oversight
- **Review flags:** the owner names an item, area or record prefix ("review designs: EX-API-*"). The PM keeps the list in config `eng_review`. Matching questions go to the hub instead of being decided, by the consultant or the PM.

## Kit pieces
- **Coordinator standing line:** `kitlib.coordinatorstart.ENG_LINE` carries the filing format, the consultant as recipient, and the owner-only list. The coordinator's start adds it only when `coordinator_start.eng_filing` is `true` in the machine config; absent or any other value adds nothing.
- **`eng_review`:** a list of strings (items, areas or record prefixes) under `pm_start` in the machine config. `kitlib.pmstart.eng_review` is a checklist line at every PM start: the flags when set; no line while the key is absent or the list is empty; "could not check eng_review" when the value is anything but a list of non-empty strings.
