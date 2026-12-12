"""kitlib.demosite: the demo portal's data, for the owner's reviewers (docs/modules/hub-design.md).

- artifacts: the versioned artifact store: one folder per project and version, each with its
  manifest (kind, size, sha256, changes, the owning repo) and its payload; publish, list, open.

No HTTP and no import of kitlib.hubsite: the demo listener (kitlib.hubsite.demo) and the hub's
routes read this package, never the other way. Nothing here prints or exits.
"""
