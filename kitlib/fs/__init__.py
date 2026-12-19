"""kitlib.fs: file primitives that belong to no one feature.

- treelock: TreeLock, an OS byte-range lock on one file (the daily full run's tree lock, the hub
  store's lock, and under writelock every per-file write lock).
- writelock: one writer of a file at a time, across processes and threads (the rulings ledger,
  the delegated runner), on a lock file its caller names.
- replace: os.replace retried while Windows refuses it because a reader or a scanner has the
  target open; place_new, a file moved to a path that must not exist yet (never overwrites);
  MISSING, the exceptions an open or stat raises for a path that is not there (Linux raises
  NotADirectoryError below a file).
- atomic: write_text and write_bytes, a whole file written through a unique temp file beside it
  (optionally fsynced), then replace, the temp file removed on error.
- quarantine: all_nul, whether a file is a crash's zero-fill (every byte NUL), and quarantine,
  such a file moved to its store's `_corrupt/` folder (never over an earlier copy); listed;
  read_json, a JSON object file read with one that will not parse set aside and read as absent.
- rmtree: rmtree_force, shutil.rmtree that also removes read-only files (git's objects), and
  plain_dir, whether a path is a folder itself (not a link or junction) before a sweep removes it.
- names: DEVICES and device_name, whether one path segment is a Windows device name (`con`,
  `con.txt`); plain_name and plain_path, the one rule for a name or /-path the hub serves from a
  folder or a demo artifact holds (plain names, no `..`, no device name, length caps).
- below: file_below, the regular file a plain path names below a folder, links seen through and
  held inside it (the hub's static files).
- hashcopy: copy, a stream of a stated size written to a new file while it is hashed, never read
  past one byte beyond that size (the demo artifact store's and the hub attachments' uploads).

Nothing here prints or exits, and nothing here imports a feature package.
"""
