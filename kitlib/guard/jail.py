"""The write jail's roots and verdicts (docs/guard-jail-roles.md "Write jail"). rules.write_jail and
rules.git_jail turn a verdict into a deny; this module only reads paths and the config.

An agent session writes only inside its roots:
  its checkout     the git top of the folder the session runs in (a linked worktree: that
                   worktree alone; a main checkout: the whole checkout). Outside git, the folder
                   it runs in, unless that is a drive root or the home folder. None when it is
                   on, over or inside either home machine config folder, or on or inside the
                   PM repository's (config_dirs, touches_config).
  its worktrees    every linked worktree of the same repository under its main checkout
                   (sibling, on same_repo), so a session in one worktree reaches the others as a session
                   in the main checkout does. The main checkout itself stays outside. Not a listed
                   Root: write_jail and git_jail ask sibling() about an OUTSIDE verdict only.
  temp             the system temp folder (Ctx.tempdir, and TMP when it differs), and the agents'
                   temp folder AGENT_TEMP names when it is set. The session scratch folder
                   Claude Code makes lives under the system one.
  data roots       .kit.json "guard".data_roots of the session's repository, read from the main
                   checkout only (Ctx.config): {path, mode}, mode one of
                     open       write anything
                     add-only   create new files; never overwrite, move or delete one
                     read-only  no write
  mark roots       the machine config's guard_mark_roots for a main session's launcher mark
                   ({mark: [{path, mode, why}]}, `~/` read as the home folder); a subagent gets
                   none
  repo groups      the machine config's guard_repo_groups ({group: [main checkout]}): group_tops, the
                   other listed main checkouts of every group that lists this session's. Every session
                   reaches their linked worktrees under them as its own (sibling, on group_repo); a
                   coordinator-marked main session (GROUP_MARKS) gets each as a root too (GROUP),
                   and so reaches its main checkout. Each member's read-only and add-only data roots
                   join as PEER roots, which only deny: judge never counts one as an allow.
  pack repos       the machine config's plugin_packs main checkouts of the packs the session's .kit.json
                   writes true (pack_tops). A file write and git that changes a checkout reach their
                   linked worktrees under them (sibling with packs; a kit tool's -C and git's made
                   paths stay group-only); never the main checkout, except kit-coord's worktree_new
                   for a coordinator (pack_top, kitlib.guard.mcpcheckout). PEER roots as a member's.
A root of any kind on, over or inside either home machine config folder or (Linux) the user's PM-repo
pointer file (user_pointer_file), or on or inside the PM repository's <pointer>/.pm-kit, is dropped unless it is read-only (roots, touches_config): a data
root, TMP or AGENT_TEMP at the home folder would otherwise open the machine config. A root that
only holds <pointer>/.pm-kit (the PM repository's own checkout) is kept; rules.machine_config
refuses the writes inside that folder. A root's mode holds wherever it nests: a target inside a read-only data root is denied though
it also lies in the checkout or temp, and one inside an add-only root may only be new.

The outer bound (rules.dev_drive_bound, rule dev-drive): a write the roots allow is still refused
when it is not on the Dev Drive, the machine config's dev_drive (dev_root, on_drive); unset,
relative or not an existing folder, the bound is off. While it denies, roots drops a data or mark root off the Dev Drive.

Paths compare after kitlib.guard.paths.norm(real=True): os.path.realpath (symlinks and junctions
resolved, `..` folded), then the case fold (os.path.normcase on Windows). On Linux whether a root
allows a target is read with the strict fold (a mount in doubt does not fold); whether a
read-only or add-only root holds it, and every other check here, with the default fold.
"""
import os

from kitlib.config import pm as kpm
from kitlib.config import user as kuser
from kitlib.git import repo
from kitlib.guard import paths
from kitlib.platform.linux import paths as linux_paths

OPEN, ADD_ONLY, READ_ONLY = 'open', 'add-only', 'read-only'
MODES = (ADD_ONLY, READ_ONLY, OPEN)
OUTSIDE = 'outside'

CHECKOUT, TEMP, DATA, MARK, GROUP, PEER = 'your checkout', 'temp', 'data', 'mark', 'group', 'group data'
GROUP_MARKS = ('coordinator',)      # the launcher marks a group member's main checkout is a root for (case ignored)


def real(path, strict=False):
    """`path` as the filesystem reaches it, case folded: links and junctions resolved. `strict`:
    the fold for what the jail allows (paths.norm: on Linux, a mount in doubt does not fold)."""
    return paths.norm(path, real=True, strict=strict)


def allow_real(path):
    """real(path, strict=True) on Linux; None elsewhere, where the strict fold is real(path)'s own
    (the caller then uses the real() it already has)."""
    return real(path, strict=True) if paths.posix() else None


def inside(path, root):
    """True when the real()ed `path` is `root` or below it."""
    return path == root or path.startswith(root.rstrip('/' if paths.posix() else '\\/') + os.sep)


class Root(object):
    __slots__ = ('path', 'kind', 'mode', 'real', 'strict', 'of')

    def __init__(self, path, kind, mode=OPEN, of=None):
        self.path, self.kind, self.mode, self.of = path, kind, mode, of     # of: a PEER root's main checkout
        self.real = real(path)
        self.strict = allow_real(path) or self.real     # what it allows (real, strict)

    def label(self):
        if self.kind == PEER:
            return '"%s" (%s, %s, from "%s/.kit.json")' % (fwd(self.path), self.kind, self.mode, fwd(self.of))
        if self.kind in (DATA, MARK):
            return '"%s" (%s, %s)' % (fwd(self.path), self.kind, self.mode)
        return '"%s" (%s)' % (fwd(self.path), self.kind)


def fwd(p):
    return p.replace('\\', '/')


def own_root(ctx, cwd, is_root):
    """The session's own write root: the git top of `cwd`, else `cwd` itself outside git when
    is_root(cwd) is false (a drive root or the home folder is never one). None when that root
    touches a machine config folder (touches_config): a session run there would otherwise write
    the machine config, its own guard settings and ledger_path among them."""
    if not cwd:
        return None
    place = ctx.place(cwd)
    if place.kind in (repo.MAIN, repo.LINKED) and place.top:
        own = place.top
    elif is_root(cwd):
        return None
    else:
        own = paths.norm(cwd, fold=False)
    return None if touches_config(ctx, own) else own


def same_repo(ctx, target, cwd):
    """The Place of `target` when it lies in a work tree (main, linked or the PM data worktree) of the repository
    `cwd` belongs to, by its common git dir; else None: another repository, outside git, a target a link carries
    out of its work tree, or a work tree that touches a machine config folder (touches_config)."""
    if not target or not cwd:
        return None
    here, there, strict = ctx.place(cwd), ctx.place(target), paths.posix()   # what it allows: real, strict
    if not here.common or not there.common or not there.top or {here.kind, there.kind} - {repo.MAIN, repo.LINKED} \
            or real(there.common, strict) != real(here.common, strict):
        return None
    return there if held(ctx, target, there) else None


def held(ctx, target, there):
    """True when `target` (real, strict) lies in the work tree of its Place `there`, and that work tree
    touches no machine config folder (touches_config): a link that carries it out is not held."""
    strict = paths.posix()
    return inside(real(target, strict), real(there.top, strict)) and not touches_config(ctx, there.top)


def sibling(ctx, target, cwd, packs=False):
    """True when `target` lies in a linked worktree under the main checkout of the repository `cwd`
    belongs to (same_repo), or of a repository grouped with it (group_repo), or with `packs` of a pack
    repository it uses (pack_tops): what a session in the main checkout reaches through its own root, given
    to one in a linked worktree too. Never a main checkout, nor the PM data worktree (Ctx.place answers it
    as MAIN; none while the guard cannot tell which it is, Ctx.pm_data_error)."""
    there = None if not target or ctx.pm_data_error(target) else same_repo(ctx, target, cwd)
    if there is None:
        return group_repo(ctx, target, group_tops(ctx, cwd) + (pack_tops(ctx, cwd) if packs else [])) is not None
    main = there.kind == repo.LINKED and ctx.main_top(cwd)
    return bool(main) and inside(real(there.top, paths.posix()), real(main, paths.posix()))


def coordinator(mark):
    """True when the session mark `mark` is one GROUP_MARKS names (case ignored)."""
    return isinstance(mark, str) and mark.strip().lower() in GROUP_MARKS


def reach(ctx, target, cwd, mark=None):
    """The Place of `target` when it is a work tree of `cwd`'s repository (same_repo), or of one grouped
    with it (group_repo): its linked worktrees, and its main checkout for a coordinator mark only."""
    return same_repo(ctx, target, cwd) or group_repo(ctx, target, group_tops(ctx, cwd), coordinator(mark))


def group_repo(ctx, target, tops, main_ok=False):
    """The Place of `target` when it lies in a work tree of the repository whose main checkout is one of `tops`
    (group_tops, pack_tops): a linked worktree under that main checkout, or with `main_ok` the main checkout itself,
    held (held). Else None: no tops, another repository, the PM data worktree, or a link out."""
    there = ctx.place(target) if target and tops and not ctx.pm_data_error(target) else None
    if there is None or not there.top or there.kind not in ((repo.MAIN, repo.LINKED) if main_ok else (repo.LINKED,)) \
            or ctx.is_pm_data(target):
        return None
    main, strict = ctx.main_top(target), paths.posix()
    if not main or real(main, strict) not in {real(t, strict) for t in tops} or not held(ctx, target, there) \
            or not inside(real(there.top, strict), real(main, strict)):
        return None
    return there


def group_tops(ctx, cwd):
    """The machine config's guard_repo_groups paths of every group that also lists the main checkout `cwd`
    belongs to, that one left out (compared real, strict). A listed path counts only when it is a member
    (member); none at all while the guard cannot tell the PM data worktree (Ctx.pm_data_error). A config
    the strict reader refuses has no groups (Ctx.user reads it tolerantly, and a map is not kept)."""
    table = ctx.user().get('guard_repo_groups') if cwd else None
    if not isinstance(table, dict) or ctx.pm_data_error():
        return []
    strict, own = paths.posix(), ctx.main_top(cwd)
    return kpm.repo_group(table, own and real(own, strict), real=lambda p: real(p, strict),
                          keep=lambda p: member(ctx, p))


def pack_tops(ctx, cwd):
    """The machine config's plugin_packs main checkouts (kitlib.pluginsource.layout.PACKS_KEY) of the packs the
    .kit.json of the main checkout `cwd` belongs to writes true (`packs`.<pack>, Config.written: the schema's
    default grants nothing), each a member (member) other than that main checkout (real, strict). None at all with
    no cwd, while the guard cannot tell the PM data worktree (Ctx.pm_data_error), for a config the strict reader
    refuses (Ctx.user's tolerant read), with any entry malformed (layout.pack_errors) or no .kit.json that loads."""
    user = ctx.user() if cwd else {}
    table = user.get('plugin_packs')
    if not isinstance(table, dict) or user.get('error') or ctx.pm_data_error():
        return []
    from kitlib.pluginsource import layout          # only with the key set
    cfg = None if layout.pack_errors(table) else ctx.config(cwd)
    if cfg is None:
        return []
    strict, own = paths.posix(), ctx.main_top(cwd)
    own = own and real(own, strict)
    return [p for k, p in sorted(table.items()) if not k.startswith('_') and cfg.written('packs', k) is True
            and member(ctx, p) and real(p, strict) != own]


def pack_top(ctx, target, cwd):
    """True when `target` is, real and strict, a pack_tops main checkout of `cwd`'s repository."""
    strict = paths.posix()
    return bool(target) and real(target, strict) in {real(t, strict) for t in pack_tops(ctx, cwd)}


def member(ctx, path):
    """True when the listed `path` is a main checkout's own top (real, strict): not a folder in one, a
    linked worktree, the PM data worktree, a path not there yet, one touching a machine config folder
    (touches_config), or a checkout whose .kit.json does not load (no reach where its config is unknown)."""
    if not isinstance(path, str) or not os.path.isabs(path) or ctx.pm_data_error(path):
        return False
    place, strict = ctx.place(path), paths.posix()
    return place.kind == repo.MAIN and bool(place.top) and real(place.top, strict) == real(path, strict) \
        and not ctx.is_pm_data(path) and not touches_config(ctx, path) and ctx.config_at(place.top) is not None


def touches_config(ctx, path):
    """True when `path` is, holds or lies inside either home machine config folder or the user's
    PM-repo pointer file (user_pointer_file), or is or lies inside the PM repository's
    (pointer_config_dir). Holding the PM repository's folder does not count: that is the PM
    repository's own checkout, a root its sessions write in, and rules.machine_config refuses the
    writes inside the folder."""
    p = real(path)
    pointer = user_pointer_file()
    held = home_config_dirs(ctx) + ([pointer] if pointer else [])
    if any(inside(p, c) or inside(c, p) for c in (real(d) for d in held)):
        return True
    d = pointer_config_dir(ctx)
    return d is not None and inside(p, real(d))


AGENT_TEMP = 'AGENT_TEMP'     # the agents' temp folder (pack tools and the temp sweep use it too)


def temp_roots(ctx):
    out, seen = [], set()
    for p in (ctx.tempdir, ctx.environ.get('TMP'), ctx.environ.get(AGENT_TEMP)):
        if p and os.path.isabs(p) and real(p) not in seen:
            seen.add(real(p))
            out.append(p)
    return out


def bash_tmp(ctx):
    """The folder Git Bash's /tmp stands for: AGENT_TEMP when it is set (an install that names an
    agents' temp folder mounts /tmp there), else the system temp folder (Git Bash's default
    mount). The mount table is not read."""
    p = ctx.environ.get(AGENT_TEMP)
    return p if p and os.path.isabs(p) else ctx.tempdir


def data_roots(ctx, cwd):
    """[(path, mode)] from the .kit.json of the main checkout `cwd` belongs to; [] when there is
    none or it does not load."""
    cfg = ctx.config(cwd) if cwd else None
    if cfg is None:
        return []
    return [(e['path'], e['mode']) for e in cfg.section('guard').get('data_roots') or []]


def config_dirs(ctx):
    """Every machine config folder: the PM repository's (pointer_config_dir) when the pointer
    names one, then the one under ctx.home (home_config_dirs)."""
    d = pointer_config_dir(ctx)
    return ([d] if d else []) + home_config_dirs(ctx)


def home_config_dirs(ctx):
    """The machine config folder under ctx.home (kitlib.config.user.DIR_NAME): no root that may
    write (roots) may be on, hold or lie in it."""
    return [os.path.join(ctx.home, kuser.DIR_NAME)]


def user_pointer_file():
    """Linux: the user's PM-repo pointer file, <profile>/.config/pm-kit/pointer from the password
    database (kitlib.platform.linux.paths.pointer_files, the file kitlib.config.pointer reads when
    there is no machine one). The user can write it, so a session that could would point the kit
    at another PM repository and its machine config. None elsewhere (Windows keeps the pointer in
    HKLM, which only an administrator writes) and when the password database gives no profile
    folder (the kit then reads no user pointer file either). The machine file /etc/pm-kit/pointer
    is an administrator's to write, as HKLM is."""
    if not paths.posix():
        return None
    try:
        return linux_paths.pointer_files()[1]
    except OSError:
        return None


def pointer_config_dir(ctx):
    """The PM repository's machine config folder, <pointer>/.pm-kit (kitlib.config.user.DIR_NAME
    under the PM-repo pointer's value as stored, Ctx.pm_repo_pointer), or None when there is no
    pointer or its value is no absolute path (a relative one names no folder the guard can
    place; rules.machine_config still reads a .pm-kit folder at a checkout's top by name)."""
    pointer = ctx.pm_repo_pointer()
    if not isinstance(pointer, str) or not os.path.isabs(pointer):
        return None
    return os.path.join(pointer, kuser.DIR_NAME)


def mark_roots(ctx, mark):
    """[(path, mode)] from the machine config's guard_mark_roots for the session mark `mark`
    (case ignored; None: none). `~/` reads as ctx.home. roots drops one that touches a machine
    config folder (touches_config), unless it is read-only, so no session
    can be given its own guard settings. A config the strict reader refuses has no mark roots
    (Ctx.user reads it tolerantly, and a map is not kept)."""
    table = ctx.user().get('guard_mark_roots') if mark else None
    if not isinstance(table, dict):
        return []
    want = str(mark).strip().lower()
    out = []
    for name, entries in table.items():
        if not isinstance(name, str) or name.strip().lower() != want or not isinstance(entries, list):
            continue
        for e in entries:
            if not isinstance(e, dict):
                continue
            path = kuser.expand_home(e.get('path'), ctx.home)
            if not isinstance(path, str) or not os.path.isabs(path) or e.get('mode') not in MODES:
                continue
            out.append((path, e['mode']))
    return out


def roots(ctx, cwd, is_root, mark=None, dev=None, dropped=None):
    """[Root] for a session running in `cwd`, its own checkout first; `mark` (a main session's
    launcher mark, None for a subagent) adds its guard_mark_roots. A root of any kind that touches
    a machine config folder (touches_config) is dropped unless it is read-only: a data root, TMP or AGENT_TEMP at the home folder or above would otherwise let the
    session write the machine config. A read-only root only denies, so it is kept. `dev`, the Dev
    Drive's root (dev_root) when the outer bound denies: a data or mark root off it that may write
    is dropped too, and appended to the list `dropped` when one is given. A coordinator mark adds each
    group_tops main checkout (GROUP); every session gets their read-only and add-only data roots, and the
    pack_tops ones' (PEER)."""
    out = []
    own = own_root(ctx, cwd, is_root)
    if own:
        out.append(Root(own, CHECKOUT))
    out.extend(Root(p, TEMP) for p in temp_roots(ctx))
    out.extend(Root(p, DATA, mode) for p, mode in data_roots(ctx, cwd))
    out.extend(Root(p, MARK, mode) for p, mode in mark_roots(ctx, mark))
    tops = group_tops(ctx, cwd)
    out.extend(Root(top, GROUP) for top in tops if coordinator(mark))
    out.extend(Root(p, PEER, mode, top) for top in tops + pack_tops(ctx, cwd) for p, mode in data_roots(ctx, top)
               if mode != OPEN)
    kept = []
    for r in out:
        if r.mode != READ_ONLY and touches_config(ctx, r.path):
            continue
        if dev and r.mode != READ_ONLY and r.kind in (DATA, MARK) and not on_drive(r.path, dev):
            if dropped is not None:
                dropped.append(r)
            continue
        kept.append(r)
    return kept


def dev_root(ctx):
    """The Dev Drive's root folder, the machine config's dev_drive read the guard's tolerant way
    (ctx.user), or None (dev_root_of). None leaves the outer bound off. kitlib.hookrun.header reads
    it the same way, so the start warning and the guard agree."""
    try:
        user = ctx.user()
    except Exception:  # noqa: BLE001 - no config read: the bound stays off, as with no key
        return None
    return dev_root_of(user)


def dev_root_of(user):
    """dev_drive of the machine config `user` (kitlib.config.user.dev_drive) when it is an absolute
    path to an existing folder; else None: unset, a config that does not read (ctx.user's
    tolerant read sets no key), relative, or not there (the Dev Drive unmounted, a wrong letter),
    so a bad value turns the bound off rather than refusing every agent write."""
    value = kuser.dev_drive(user) if isinstance(user, dict) else None
    if not value or not os.path.isabs(value) or not os.path.isdir(value):
        return None
    return value


def on_drive(path, dev):
    """True when `path`, real()ed (links and junctions resolved), is `dev` or below it; read with
    the strict fold, as what the jail allows is (allow_real)."""
    t = allow_real(path) or real(path)
    d = allow_real(dev) or real(dev)
    return inside(t, d)


def judge(target, rs):
    """(verdict, root): (None, None) when `target` may be written; else OUTSIDE, READ_ONLY or
    ADD_ONLY (the target exists) with the root that decided it. A read-only or add-only root
    holds the target by the fold for what the guard refuses, an allowing one by the strict fold
    (Root.strict): on Linux a mount in doubt never widens what may be written. A PEER root never allows."""
    t = real(target)
    holders = [r for r in rs if inside(t, r.real)]
    for r in holders:
        if r.mode == READ_ONLY:
            return READ_ONLY, r
    for r in holders:
        if r.mode == ADD_ONLY and os.path.lexists(target):
            return ADD_ONLY, r
    ts = allow_real(target) or t
    if any(inside(ts, r.strict) for r in rs if r.kind != PEER):
        return None, None
    return OUTSIDE, None


def destination(rs, dev=None, kinds=(CHECKOUT, TEMP)):
    """Where the alternative aims: the first root of `kinds`, by default the session's own checkout,
    else the temp folder; never one a read-only or add-only root holds (a role whose checkout is
    read-only is pointed at temp), nor, with `dev` (the Dev Drive's root), one off the Dev Drive."""
    for kind in kinds:
        for r in rs:
            if r.kind == kind and judge(r.path, rs)[0] is None and (not dev or on_drive(r.path, dev)):
                return r
    return None


def describe(rs):
    return ', '.join(r.label() for r in rs) or 'none'
