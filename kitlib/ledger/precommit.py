"""The opt-in ledger pre-commit check (docs/ledger.md "Pre-commit check").

githooks/pre-commit (a shell front end) runs githooks/pre-commit.py only when the repository's
`.kit.json` text names `pre_commit_check`; that calls kitlib.githooks.precommit.main, which runs
`check` here. A repository opts in with `.kit.json` `ledger.pre_commit_check` set in `.kit.json`
itself (the front end reads no section file); otherwise nothing runs.

Opted in, the check judges only a commit that changes a ledger file or a rulebook (`targets`, from
the machine config through kitlib.ledger.files: the `ledger_path` file, or with `ledger_dir` every
repo's file and the frozen `ledger_path`, and the rulebooks in the `rules` folders beside them): any
other commit passes after one `git diff --cached`. Such a commit is refused
when any of them has unstaged changes, whichever was staged (`tools/ledger.py check` reads the
working files of all, so all must be what the commit holds); otherwise it runs
`tools/ledger.py check --base HEAD` (well formed, append-only, rulebooks), and a failure
refuses the commit.

Fails closed, opted in: a `.kit.json` the kit cannot load whose text names `pre_commit_check`, a
machine config that cannot be read or sets no ledger file, and git or the check not running all
refuse. A `.kit.json` that cannot be loaded and does not name `pre_commit_check` is a note and no
check.

Nothing here prints or exits; `check` returns `(exit code, message or None)` and may raise, which
the dispatch turns into a refusal.
"""
import os
import subprocess
import sys

from kitlib import kitroot
from kitlib import config
from kitlib.config import ConfigError
from kitlib.git import cmd
from kitlib.proc import spawn

from . import files, rulebook

KIT = kitroot.root()
LEDGER_TOOL = os.path.join(KIT, 'tools', 'ledger.py')
WORD = 'pre_commit_check'
REFUSED = '; commit refused'


def enabled(root):
    """`(True or False, None)`, or `(False, why)` when `.kit.json` cannot be loaded."""
    try:
        return bool(config.load(root).section('ledger')[WORD]), None
    except Exception as e:                       # a ConfigError, or any other load failure
        return False, str(e) or type(e).__name__


def names_opt_in(root):
    """True when `.kit.json`'s raw text names `pre_commit_check` (an unreadable file counts)."""
    try:
        with open(config.config_path(root), encoding='utf-8', errors='replace') as f:
            return WORD in f.read()
    except FileNotFoundError:
        return False
    except OSError:
        return True


def command(root):
    return [sys.executable, LEDGER_TOOL, 'check', '--base', 'HEAD']


def targets(home=None, here=None):
    """The ledger files and the rulebooks, from the machine config: the `ledger_path` file for the
    one-file ledger; with `ledger_dir`, every repo's file, then the frozen `ledger_path` when set;
    then the rulebook files (kitlib.ledger.rulebook `paths`) present when it is called. `here`: the
    committing checkout, whose own `rulings/` files they are when it is a repo's worktree
    (files.of_config). Raises ConfigError when the config cannot be read or sets neither
    `ledger_path` nor `ledger_dir`."""
    found = files.of_config(config.user_config(home), here)
    if found is None:
        raise ConfigError('no ledger_path or ledger_dir in %s' % config.user.display(home))
    return (tuple(found.repos.values()) + ((found.frozen,) if found.frozen else ())
            + tuple(rulebook.paths(found.rules).values()))


def rules_folder(home=None, here=None):
    """The rulebook folders from the machine config (None when it sets no ledger)."""
    found = files.of_config(config.user_config(home), here)
    return found.rules if found is not None else None


def staged_rulebooks(root, staged, folder):
    """The entries of `staged` that are a rulebook file name in `folder` (one, or a tuple of them),
    present or not: a staged deletion leaves no file for `rulebook.paths` to list, yet the check
    must still run for it."""
    folder = rulebook.folders(folder)
    if not folder:
        return []
    want, want_real = {_key(f) for f in folder}, {_real(f) for f in folder}
    out = []
    for rel in staged:
        name = rel[:-3].rsplit('/', 1)[-1]
        if not (rel.endswith('.md') and rulebook.NAME_RE.match(name) and name == name.lower()):
            continue
        where = os.path.dirname(os.path.join(root, rel))
        if _key(where) in want or _real(where) in want_real:
            out.append(rel)
    return out


def _key(path):
    return os.path.normcase(os.path.abspath(path))


def _real(path):
    return os.path.normcase(os.path.realpath(path))


def staged_targets(root, staged, paths):
    """The entries of `staged` (paths relative to `root`) that are one of `paths`. The targets are
    resolved once; a staged path is compared by its absolute path, and resolved (realpath) only
    when that misses and its file name is a target's."""
    keys = {_key(p) for p in paths}
    reals = {_real(p) for p in paths}
    names = {os.path.normcase(os.path.basename(p)) for p in paths}
    out = []
    for rel in staged:
        full = os.path.join(root, rel)
        if _key(full) in keys or (os.path.normcase(os.path.basename(rel)) in names
                                  and _real(full) in reals):
            out.append(rel)
    return out


def under_root(root, paths):
    """`paths` that lie in the work tree at `root`, relative to it with `/` (git pathspecs); each
    is tried as given, then resolved (realpath) against the resolved root."""
    out = []
    for p in paths:
        for full, base in ((os.path.abspath(p), os.path.abspath(root)),
                           (os.path.realpath(p), os.path.realpath(root))):
            try:
                rel = os.path.relpath(full, base)
            except ValueError:                       # another drive
                continue
            if rel != os.curdir and rel != os.pardir and not rel.startswith(os.pardir + os.sep):
                out.append(rel.replace(os.sep, '/'))
                break
    return out


def unstaged(root, rels):
    """The entries of `rels` whose working file differs from the index. Raises OSError when git
    cannot answer."""
    out, why = cmd.run(['diff', '--name-only', '--no-renames', '-z', '--'] + list(rels), root)
    if out is None:
        raise OSError('cannot compare the ledger with the index: %s' % why)
    return [p for p in cmd.text(out).split('\0') if p]


def check(commit, home=None):
    """The ledger step of kitlib.githooks.precommit: `commit` has `root` and `staged()`."""
    root = commit.root
    on, why = enabled(root)
    if why:
        if names_opt_in(root):
            return 1, 'pre-commit: .kit.json names %s but cannot be loaded: %s%s' % (WORD, why, REFUSED)
        return 0, 'pre-commit: ledger check skipped: .kit.json: %s' % why
    if not on:
        return 0, None
    try:
        paths = targets(home, root)
    except ConfigError as e:
        return 1, 'pre-commit: ledger check cannot run: %s%s' % (e, REFUSED)
    staged = commit.staged()
    hit = staged_targets(root, staged, paths)
    # A staged rulebook deletion is a target too: the file is gone, so `paths` does not list it.
    # The check then runs as for any rulebook change (tools/ledger.py check --base HEAD judges the
    # rulebooks left against HEAD and the ledger's entries for the drop).
    gone = [r for r in staged_rulebooks(root, staged, rules_folder(home, root)) if r not in hit]
    hit += gone
    if not hit:
        return 0, None
    # The check reads the working ledger files AND rulebooks, so none may differ from the index.
    dirty = unstaged(root, under_root(root, paths + tuple(os.path.join(root, r) for r in gone)) or hit)
    if dirty:
        return 1, ('pre-commit: %s has unstaged changes and the ledger check reads the working file: '
                   'stage them (git add) or set them aside, then commit again%s'
                   % (', '.join(dirty), REFUSED))
    rc = spawn.call(command(root), cwd=root)
    if rc:
        return rc, 'pre-commit: tools/ledger.py check failed (exit %d)%s' % (rc, REFUSED)
    return 0, None
