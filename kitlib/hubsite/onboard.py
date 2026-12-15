"""kitlib.hubsite.onboard: the machine config changes an approval makes: an onboarding's
launcher.repos entry and what a policy-file change widens (docs/hub-approvals.md "Onboarding a
repository", "Changing a repo group").

  problem(name, path, repo_id, home=None)   why {name: path} cannot be the launcher.repos entry
                                            of the repository repo_id, or None
  hub_clash(name, path, aliases, roots)     why it clashes with a name the hub already has, or None
  add(name, path, home=None)                put it in the machine config's local.json: None, or
                                            why it was not written
  widens(base_text, new_text)               the lines a card shows for a change of the PM
                                            repository's policy file (POLICY_PATH)

The entry's folder is the real folder (no link or junction on the way) of a main checkout whose
origin is the repository; it is not the agents' temp folder, a folder holding the machine config,
or in or around the PM repository or another launcher.repos folder. The name at another folder,
or the folder under another name, refuses, in launcher.repos (problem) and among every name the
hub has (hub_clash, the caller's lists); the same entry again is no change, so a re-apply
works. add writes with kitlib.machinesetup.machineconfig.set_key: compare-and-swap on the bytes it
read, the file's layout kept, its folder's .gitignore made when missing, the file put back when
the machine config cannot be read after the write. Only the owner's decide and apply routes call
add (kitlib.hubsite.apiapprovals _applied). `home` is the home folder (default the user's).
"""
import json
import os

from kitlib.config import ConfigError
from kitlib.config import user as kuser
from kitlib.git import repo as gitrepo
from kitlib.launcher import settings as lsettings
from kitlib.machinesetup import machineconfig
from kitlib.machinesetup import settings as filesettings
from kitlib.ownerfiles import approvals as ap


# The PM repository's policy file, as an approval names it (a path in that repository).
POLICY_PATH = kuser.DIR_NAME + '/' + kuser.FILE_NAME
GROUPS = 'guard_repo_groups'
_REACH = ("reach each other's linked worktrees, and their coordinators each other's main "
          "checkouts")


def _around(a, b):
    """Whether the folders `a` and `b` are one folder or one holds the other."""
    return gitrepo.inside(a, b) or gitrepo.inside(b, a)


def _clash(repos, name, path):
    """Why {name: path} cannot join launcher.repos `repos` (another entry has the name or a
    folder in or around `path`), or None, the same entry included."""
    for other, folder in sorted(repos.items()):
        same = isinstance(folder, str) and gitrepo.real(folder) == gitrepo.real(path)
        if other == name and not same:
            return 'launcher.repos already has %s at %s' % (name, folder)
        if other != name and isinstance(folder, str) and _around(folder, path):
            return 'launcher.repos has %s at %s, in or around %s' % (other, folder, path)
    return None


def hub_clash(name, path, aliases, roots):
    """Why {name: path} clashes with what the hub already names, or None. `aliases` maps each
    other name the hub knows a repository by, lowercased (a sessions.json session key, a hub
    repos/ document's alias), to that repository: the name, in any case, as another
    repository's alias refuses. `roots` is the hub's [(name, root or None)] (pm_start's repos
    and repo_paths, sessions.json's repos, the PM's and the kit's own, launcher.repos): the name
    at another folder refuses, and so does another name at a folder in or around `path`. A name
    the hub knows with no folder yet (a new repository's coordinator registered first) passes:
    the entry gives it one."""
    low = name.lower()
    other = aliases.get(low)
    if isinstance(other, str) and other.lower() != low:
        return 'the hub already uses %s for %s' % (name, other)
    for known, root in roots:
        if not isinstance(known, str) or not root:
            continue
        if known.lower() == low:
            if gitrepo.real(root) != gitrepo.real(path):
                return 'the hub has %s at %s' % (known, root)
        elif _around(root, path):
            return 'the hub has %s at %s, in or around %s' % (known, root, path)
    return None


def problem(name, path, repo_id, home=None):
    if not isinstance(name, str) or not ap.ONBOARD_NAME.match(name):
        return 'the name %r is not a repository name (letters, digits, . _ -)' % (name,)
    if not isinstance(path, str) or not os.path.isabs(path):
        return 'the folder %r is not an absolute path' % (path,)
    if gitrepo.real(path) != gitrepo.norm(path):
        return '%s is not its real folder %s' % (path, os.path.realpath(path))
    temp = kuser.agent_temp_value()
    kept = ([('the agents\' temp folder', temp)] if temp else []) + [
        ('the machine config folder', d) for d in kuser.keep_clear_dirs(home)]
    pm = kuser.locate(home).pm
    if pm:
        kept.append(('the PM repository', pm))
    for what, folder in kept:
        if _around(folder, path):
            return '%s is in or around %s %s' % (path, what, folder)
    try:
        why = _clash(lsettings.load(home).repos, name, path)
    except ConfigError as e:
        return 'the launcher settings cannot be read: %s' % e
    if why:
        return why
    place = gitrepo.classify(path)
    if place.kind != gitrepo.MAIN or not gitrepo.same_path(place.top, path):
        return '%s is not the top of a main checkout (%s)' % (path, place.detail or place.kind)
    got, why = ap.remote_id(path)
    if got != repo_id:
        return 'the origin of %s is not %s (%s)' % (path, repo_id, why or got)
    return None


def add(name, path, home=None):
    try:
        snap = machineconfig.Snapshot(kuser.writable_file(home, lsettings.KEY), None)
        try:
            with open(snap.path, 'rb') as f:
                snap.raw = f.read()
        except FileNotFoundError:
            pass
        data = {} if snap.raw is None else filesettings.read(snap.raw)[1]
        launcher = data.get(lsettings.KEY) if isinstance(data, dict) else None
        launcher = dict(launcher) if isinstance(launcher, dict) else {}
        repos = launcher.get('repos') if isinstance(launcher.get('repos'), dict) else {}
        why = _clash(repos, name, path)
        if why or name in repos:            # name in repos with no clash: the same folder
            return why
        launcher['repos'] = dict(repos)
        launcher['repos'][name] = path
        errs = lsettings.check(launcher)
        if errs:
            return '; '.join(errs)
        machineconfig.set_key(home, snap, lsettings.KEY, launcher, replace=True)
    except (ConfigError, RuntimeError, OSError, ValueError) as e:
        return 'launcher.repos was not written: %s' % e
    return None


def _object(text):
    """The JSON object `text` holds ({} for None, an absent file), else None."""
    if text is None:
        return {}
    try:
        got = json.loads(text)
    except ValueError:
        return None
    return got if isinstance(got, dict) else None


def _groups(data):
    groups = data.get(GROUPS)
    if not isinstance(groups, dict):
        return {}
    return {g: [p for p in m if isinstance(p, str)] if isinstance(m, list) else []
            for g, m in groups.items()}


def _group_line(name, old, new):
    """The line of one changed guard_repo_groups group (old or new None: absent), or None."""
    if new is None:
        return 'guard_repo_groups %s: drops the group (%s)' % (name, ', '.join(old))
    if old is None:
        if len(new) < 2:
            return 'guard_repo_groups %s: a new group of %s alone, which reaches nothing' % (
                name, ', '.join(new) or 'no path')
        return 'guard_repo_groups %s: a new group of %s; they %s' % (name, ', '.join(new), _REACH)
    said = []
    for path in [p for p in new if p not in old]:
        others = [p for p in new if p != path]
        said.append('adds %s; %s' % (path, 'it and %s %s' % (', '.join(others), _REACH)
                                     if others else 'it reaches nothing'))
    said += ['drops %s' % p for p in old if p not in new]
    return 'guard_repo_groups %s: %s' % (name, '; '.join(said)) if said else None


def widens(base_text, new_text):
    """The lines a card shows above the diff of a change of the PM repository's policy file from
    `base_text` to `new_text` (None: absent): one per guard_repo_groups group it changes (a path
    added and the members it and they now reach each way, a path dropped, a new or dropped group),
    then `also changes: <keys>` for every other top-level key that differs. [] when either side
    is not a JSON object."""
    old, new = _object(base_text), _object(new_text)
    if old is None or new is None:
        return []
    was, now = _groups(old), _groups(new)
    lines = [_group_line(g, was.get(g), now.get(g)) for g in sorted(set(was) | set(now))
             if was.get(g) != now.get(g)]
    lines = [line for line in lines if line]
    others = sorted(k for k in set(old) | set(new) if old.get(k) != new.get(k)
                    and (k != GROUPS or not (isinstance(old.get(k, {}), dict)
                                             and isinstance(new.get(k, {}), dict))))
    if others:
        lines.append('also changes: %s' % ', '.join(others))
    return lines
