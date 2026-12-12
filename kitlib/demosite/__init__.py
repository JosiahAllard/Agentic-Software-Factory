"""kitlib.demosite: the demo portal's data, for the owner's reviewers (docs/modules/hub-design.md).

- artifacts: the versioned artifact store: one folder per project and version, each with its
  manifest (kind, size, sha256, changes, the owning repo) and its payload; publish, list, open.
- sites: unpacking a site's zip into a fresh folder, refusing any zip that could write outside
  it, link out of it, or grow past a byte cap; the store unpacks each site it publishes.
- feedback: the reviewers' feedback on a version, beside the store: text only, capped, bounded
  per reviewer per day and per version; added under its own write lock, read with none.
- triage: each feedback entry's mark (fix, ask or none, with its ref and the hub page that quotes
  it), beside the version's entries under the same lock: made once, never changed.

No HTTP and no import of kitlib.hubsite: the demo listener (kitlib.hubsite.demo) and the hub's
routes read this package, never the other way. Nothing here prints or exits.
"""
