"""The three design files in a linked worktree's git dir (docs/guard-rules.md `design-first`): their
names, formats and readers. git removes them with the worktree.

  POINTER    kit-design-review: the design reviewer's agent id, one token of UTF-8, at most
             POINTER_MAX bytes, whitespace around it ignored (read_pointer). The coordinator writes
             it with its Write tool after the analyst's design review says APPROVE. It is no
             approval: the guard judges the report the id leads to.
  PASS_FILE  kit-design-pass: the guard's design-first writes it when that report approves the branch
             and the design file it names still has the hash reviewed (write_pass, read_pass). JSON
             {"reviewer", "branch", "file", "sha256"}, one entry, replaced on each pass: a cache, so
             a later source write reads no transcript.
  OLD_FILE   kit-design.json: the old approval `verdict.py design` wrote, read only (read_old) while
             worktrees approved that way remain. Nothing writes it now.

GUARD_OWNED: the files no tool call may write (rule design-record, kitlib.guard.rules_edit).
file_sha256(path): a design file's sha256, or why it has none. Nothing here prints.
"""
import hashlib
import json
import os
import stat

POINTER = 'kit-design-review'
PASS_FILE = 'kit-design-pass'
OLD_FILE = 'kit-design.json'
GUARD_OWNED = (PASS_FILE, OLD_FILE)
POINTER_MAX = 256                   # bytes
HASH_MAX = 1024 * 1024              # the largest design file file_sha256 hashes
PASS_KEYS = ('reviewer', 'branch', 'file', 'sha256')


def read_pointer(git_dir):
    """The one token in `<git_dir>/POINTER`, or None when it is missing, unreadable, not UTF-8,
    longer than POINTER_MAX bytes, empty or more than one token: no review named."""
    try:
        with open(os.path.join(git_dir, POINTER), 'rb') as f:
            data = f.read(POINTER_MAX + 1)
        words = data.decode('utf-8').split() if len(data) <= POINTER_MAX else []
    except (OSError, UnicodeDecodeError):
        return None
    return words[0] if len(words) == 1 else None


def read_pass(git_dir):
    """The pass record in `<git_dir>/PASS_FILE` as a dict of its PASS_KEYS, or None when it is
    missing, unreadable or lacks one of them as a non-empty string (`{}` is none)."""
    try:
        with open(os.path.join(git_dir, PASS_FILE), encoding='utf-8') as f:
            got = json.load(f)
    except (OSError, ValueError, RecursionError):
        return None
    if not isinstance(got, dict) or not all(isinstance(got.get(k), str) and got[k] for k in PASS_KEYS):
        return None
    return {k: got[k] for k in PASS_KEYS}


def write_pass(git_dir, reviewer, branch, file, sha256):
    """Replace `<git_dir>/PASS_FILE` with the pass record of these four values (a temp file beside
    it, then a replace: kitlib.fs.atomic, imported here: it loads tempfile, which a guard hit never needs).
    OSError when it cannot be written."""
    from kitlib.fs import atomic
    values = dict(zip(PASS_KEYS, (reviewer, branch, file, sha256)))
    atomic.write_text(os.path.join(git_dir, PASS_FILE), json.dumps(values, indent=1, sort_keys=True) + '\n')


def read_old(git_dir):
    """The branch the old approval `<git_dir>/OLD_FILE` names, or None when it names none (missing,
    unreadable, not an object, no non-empty string `branch`)."""
    try:
        with open(os.path.join(git_dir, OLD_FILE), encoding='utf-8') as f:
            branch = json.load(f).get('branch')
    except (OSError, ValueError, RecursionError, AttributeError):
        return None
    return branch if isinstance(branch, str) and branch else None


def file_sha256(path):
    """`(hex, None)`: the sha256 of the design file `path`; or `(None, why)` when `path` is not an
    absolute local path (relative, a UNC share, no drive on Windows), not a regular file, gone, or
    larger than HASH_MAX bytes."""
    if not isinstance(path, str) or path[:2] in ('\\\\', '//', '\\/', '/\\'):
        return None, 'it is not a local absolute path'
    # abspath fills in what the path leaves to the cwd (Windows: the drive of `\x`, the folder of `C:x`)
    if not os.path.isabs(path) or os.path.abspath(path) != os.path.normpath(path):
        return None, 'it is not an absolute path'
    try:
        with open(path, 'rb') as f:
            if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
                return None, 'it is not a file'
            data = f.read(HASH_MAX + 1)
    except FileNotFoundError:
        return None, 'it is gone'
    except OSError as e:
        return None, 'it cannot be read (%s)' % type(e).__name__
    if len(data) > HASH_MAX:
        return None, 'it is larger than %d bytes' % HASH_MAX
    return hashlib.sha256(data).hexdigest(), None
