"""Which ledger file holds what (docs/ledger.md "Files"), from the machine config.

With `ledger_dir` set the ledger is split: one file `<ledger_dir>/<repo>.md` per `ledger_repos`
name, ids `H-<repo>-nnnn`; the one-file `ledger_path`, when set too, is the frozen ledger of the
`R-nnnn` ids, read and never written. A repo whose checkout (`launcher.repos`) holds
`rulings/rules/<repo>.md` keeps its log and rulebook there instead (IN_REPO), and its copies in
`ledger_dir` are ignored.
Without `ledger_dir`, `ledger_path` is the one ledger, written as before.

Over the config dict (kitlib.config.user.user_config's), reading only whether each in-repo
rulebook exists (and with `here`, where that checkout is); `others` reads files.
"""
import collections
import os

from kitlib.config.user import files_of
from kitlib.git import repo as gitrepo

from . import read, rulebook, safepath
from .errors import Refused, Usage
from .fmt import repo_of

IN_REPO = 'rulings'     # a repo's own ledger folder in its checkout: <repo>.md and rules/<repo>.md

# split: True with ledger_dir. repos: {repo: path} in ledger_repos order ({} unsplit). frozen: the
# ledger_path file or None. rules: the rulebooks' folders (kitlib.ledger.rulebook), `rules` beside
# the log files: the ledger_dir one (or the one beside ledger_path) first, then each in-repo repo's.
# homes: {repo: checkout} of every ledger_repos name launcher.repos maps, in-repo or not.
# stale: {repo: [its ledger_dir log, its ledger_dir rulebook]} of a repo whose main checkout holds the
# in-repo book but the `here` worktree, branched before it landed, does not: writes there are refused.
Files = collections.namedtuple('Files', 'split repos frozen rules homes stale', defaults=(None, None, None))


def of_config(cfg, here=None):
    """The Files of a machine config, or None when it sets neither ledger_dir nor ledger_path.
    `here`: the checkout the caller acts in; when it is a linked worktree of a mapped repo's
    checkout, that repo's files are the worktree's."""
    folder, frozen = cfg.get('ledger_dir'), cfg.get('ledger_path')
    if folder:
        repos, homes = files_of(cfg), checkouts(cfg, here)
        rules = [os.path.join(folder, rulebook.FOLDER)]
        main = checkouts(cfg) if here else homes
        stale = {}
        for name, home in homes.items():
            own = os.path.join(home, IN_REPO)
            if os.path.isfile(os.path.join(own, rulebook.FOLDER, rulebook.file_name(name))):
                repos[name] = os.path.join(own, name + '.md')
                rules.append(os.path.join(own, rulebook.FOLDER))
            elif os.path.isfile(os.path.join(main[name], IN_REPO, rulebook.FOLDER, rulebook.file_name(name))):
                stale[name] = [repos[name], os.path.join(rules[0], rulebook.file_name(name))]
        return Files(True, repos, frozen, tuple(rules), homes, stale or None)
    if frozen:
        beside = os.path.dirname(os.path.abspath(frozen))
        return Files(False, {}, frozen, (os.path.join(beside, rulebook.FOLDER),), {})
    return None


def checkouts(cfg, here=None):
    """`{repo: checkout}` for each `ledger_repos` name a `launcher.repos` folder maps to (its
    folder name by rulebook.normal), with `here`'s worktree for the checkout it is a linked
    worktree of. Without ledger_dir: {}."""
    names = files_of(cfg)
    launcher = cfg.get('launcher') if isinstance(cfg.get('launcher'), dict) else {}
    out = {}
    for path in (launcher.get('repos') or {}).values():
        name = rulebook.normal(os.path.basename(os.path.normpath(str(path))))
        if name in names and name not in out:
            out[name] = str(path)
    if here and out:
        place = gitrepo.classify(here)
        main = gitrepo.main_checkout_toplevel(here, place) if place.kind == gitrepo.LINKED else None
        for name, path in out.items():
            if main and gitrepo.same_path(main, path):
                out[name] = place.top
    return out


def home_of(found, path):
    """The checkout of `found.homes` whose IN_REPO folder holds `path` (not in ledger_dir), or None."""
    if found.rules and gitrepo.inside(path, os.path.dirname(found.rules[0])):
        return None
    for home in (found.homes or {}).values():
        if gitrepo.inside(path, os.path.join(home, IN_REPO)):
            return home
    return None


def writable(found, here, paths, committing=False):
    """Refused unless each of `paths` a write changes (a log, a rulebook) that is a repo's own
    (home_of) is in `here`, a linked worktree of that repo, with no commit of ledger.py's own:
    the branch is committed and lands as any other. Refused too: a repo's ledger_dir log or rulebook
    when `here` is a worktree branched before the repo moved them in (`found.stale`). Any other
    ledger_dir file is not judged here."""
    place = None
    for path in paths:
        for repo, old in (found.stale or {}).items():
            if any(gitrepo.same_path(path, p) for p in old):
                raise Refused('%s moved its rulebook into rulings/ and this worktree branched before that: '
                              'merge main into the branch, then write' % repo)
        home = home_of(found, path)
        if home is None:
            continue
        if committing:
            raise Refused("%s is a repo's own rulings file: --commit and --push are for ledger_dir files; "
                          'write it in a linked worktree with -C, then commit that branch and land it' % path)
        place = place or gitrepo.classify(here or os.getcwd())
        if place.kind != gitrepo.LINKED or not gitrepo.same_path(place.top, home):
            raise Refused("%s is a repo's own rulings file, written only in a linked worktree of that "
                          'repo: run ledger.py -C <worktree>, then commit that branch and land it' % path)


def held_rules(found, git=False):
    """The rulebook folders the guard holds (kitlib.guard.rules_edit.ledger_guarded): the first of
    `found.rules`, and against edits and shell writes (not `git`) `<checkout>/rulings/rules` of
    every mapped checkout, made or not: a main checkout's own rulebooks are written only on a
    worktree branch that lands, and git that brings them in (a pull, a merge) passes."""
    out = list(found.rules[:1])
    for home in () if git else (found.homes or {}).values():
        out.append(os.path.join(home, IN_REPO, rulebook.FOLDER))
    return out


def path_of(files, rid):
    """The file that holds `rid`: an R-nnnn id is the one-file (or frozen) ledger's, an
    H-<repo>-nnnn id its repo's file; None when no configured file can hold it."""
    repo = repo_of(rid)
    if repo is None:
        return files.frozen
    return files.repos.get(repo)


def readable(files):
    """`[(repo or None, path)]`: the frozen (or one-file) ledger first, then each repo's file."""
    return ([(None, files.frozen)] if files.frozen else []) + list(files.repos.items())


def others(files, path):
    """`(texts, whys)`: the text of every readable file but `path` that exists (LF), and one line
    for each that cannot be read. Where `under <id>` may point, and what may cite an entry."""
    texts, whys = [], []
    for _, p in readable(files):
        if gitrepo.same_path(p, path) or not os.path.exists(p):
            continue
        text, why = read.read_file(p)
        if text is None:
            whys.append(why)
        else:
            texts.append(text.replace('\r\n', '\n'))
    return texts, whys


def views(found, repo):
    """`[(repo or None, path)]` that list and grep read: every file, or with `repo` its own file
    and the frozen (or one-file) ledger. A repo the split ledger does not name is a Usage error."""
    if repo is not None and found.split and repo not in found.repos:
        raise Usage("--repo %r is not one of ledger_repos (%s)" % (repo, ', '.join(found.repos)))
    return [(r, p) for r, p in readable(found) if repo is None or r in (None, repo)]


def read_views(found, repo):
    """`([text], None)` for the files views names, or `(None, why)`. A repo file not written yet
    is skipped; the frozen (or one-file) ledger must be read."""
    texts = []
    for r, path in views(found, repo):
        if r is not None and not os.path.exists(path):
            continue
        why = safepath.refusal(path)
        if why is None:
            try:
                with open(path, encoding='utf-8-sig') as f:
                    texts.append(f.read().replace('\r\n', '\n'))
                continue
            except (OSError, UnicodeDecodeError) as e:
                why = 'cannot read %s: %s' % (path, e)
        return None, why
    return texts, None
