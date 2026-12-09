"""The scope language and collision (ported in behaviour from an earlier tools/backlog.py). A
scope member is `none`, a literal repo-relative path, or a path with a `/**` suffix. A comparison
that cannot be decided raises UndecidableScope and is a collision to every caller; nothing here
returns "clear" for an input it did not understand."""
import functools
import re

NONE = 'none'
WILDCARD_CHARS = '*?[]{}'
GLOB_SUFFIX = '/**'
EMPTY_SET = 'scope set %s is empty; an item that touches no tracked file says `scope: none`'
MEMO = 1 << 16      # members scope_member_error and _components keep (pure functions of them)


class UndecidableScope(Exception):
    """A comparison against a member this grammar cannot parse, or an empty scope set."""


def path_shape_error(p, what='path', tab_ok=False, comma_ok=False):
    """None if `p` is a repo-root-relative forward-slash path, else why not. `tab_ok`: a tab inside
    the path is an ordinary character - for reading members a record already holds (collision,
    the offer), so an old tab blocks no session; a write's new tab is still a `check` finding.
    `comma_ok`: a comma is an ordinary character - for a literal changed path that is never
    written as a record line (the landing's scope check)."""
    if not p:
        return 'an empty %s' % what
    if p != p.strip():
        return 'a %s with leading or trailing whitespace' % what
    if any((ord(ch) < 32 and not (tab_ok and ch == '\t')) or ord(ch) == 127 for ch in p):
        return ('a control character in the %s %r - a line break would split a record line'
                % (what, p))
    if ',' in p and not comma_ok:
        return 'a comma in a %s - a set is one `%s:` line per member' % (what, what)
    if '\\' in p:
        return 'a backslash in a %s - paths are forward-slash, repo-root relative' % what
    if p.startswith('/'):
        return 'an absolute %s - paths are repo-root relative' % what
    if re.match(r'^[A-Za-z]:', p):
        return 'a drive letter in a %s - paths are repo-root relative' % what
    for part in p.split('/'):
        if part == '':
            return 'an empty path component in `%s` (a doubled or trailing slash)' % p
        if part in ('.', '..'):
            return 'a `%s` component in `%s` - paths do not walk upwards' % (part, p)
    return None


@functools.lru_cache(maxsize=MEMO)
def scope_member_error(member, tab_ok=False):
    """None if `member` is a legal scope member, else why not (`tab_ok`: see path_shape_error).
    Memoised: every collision check asks it of the same members again and again."""
    if member == NONE:
        return None
    if not member:
        return 'an empty scope'
    if member.casefold() == NONE:
        return '`%s` casefolds into the `none` sentinel but is not it; write `none`' % member
    body = member
    if body.endswith(GLOB_SUFFIX):
        body = body[:-len(GLOB_SUFFIX)]
        if not body:
            return '`%s` has no prefix - a prefix glob is `<path>/**`' % member
    if any(ch in WILDCARD_CHARS for ch in body):
        return ('`%s` is not a scope: the only wildcard is a trailing `/**`; other globs are '
                'parse errors, not patterns' % member)
    return path_shape_error(body, 'scope', tab_ok)


def scope_components(member):
    """The casefolded component list `members_collide` compares."""
    return list(_components(member))


@functools.lru_cache(maxsize=MEMO)
def _components(member):
    """scope_components as a tuple, memoised (an UndecidableScope is raised again, never kept)."""
    err = scope_member_error(member, tab_ok=True)
    if err is not None:
        raise UndecidableScope('%s: %s' % (member, err))
    if member == NONE:
        raise UndecidableScope('`none` has no components; it collides with nothing')
    return tuple(member_base(member).casefold().strip('/').split('/'))


def is_folder_scope(member):
    """True when `member` is a `**` glob or a bare folder: a literal path whose last component has
    no extension. Shaped from the text alone (no tree is read), so an extensionless file such as
    `Makefile` reads as a folder. `none` and a single file (`a/b.py`) are not."""
    if member == NONE:
        return False
    if '**' in member:
        return True
    return '.' not in member.rstrip('/').rsplit('/', 1)[-1]


def broad_scope_warning(members):
    """`['WARNING: ...']` naming each member of `members` that is a bare folder or holds a `**`
    glob (is_folder_scope), else []. Pure: the caller prints it and still writes the record. A
    member the grammar cannot read is the caller's refusal, not a warning."""
    broad = [m for m in members if scope_member_error(m) is None and is_folder_scope(m)]
    if not broad:
        return []
    return ['WARNING: scope %s collides with everything below it: narrow it to the files the '
            'work will touch' % ', '.join('`%s`' % m for m in broad)]


def missing_path_warning(missing, rev):
    """`['WARNING: ...']` naming each scope member in `missing` (one no tracked path at the code
    main `rev` equals or lies under), else []. Pure: the caller prints it and still writes."""
    if not missing:
        return []
    return ['WARNING: scope %s matches no file or folder at the code main %s (filed anyway; fine '
            'for a planned new file, else check the path)'
            % (', '.join('`%s`' % m for m in missing), rev)]


def shared_path_error(path):
    """None when `path` may be a `.kit.json` "backlog".shared_paths entry: one literal file, or a
    folder written with a trailing `/`, a repo-root-relative path with no glob and no wildcard
    character; else why not. Whether an entry with no `/` names a folder in the tree is the
    caller's to ask (opener.repo_shared_paths). Pure."""
    if not isinstance(path, str):
        return 'not a string'
    if path.endswith(GLOB_SUFFIX) or any(ch in WILDCARD_CHARS for ch in path):
        return ('`%s` is a glob: a shared path is one literal file or a folder ending `/`'
                % path)
    bare = path[:-1] if path.endswith('/') else path
    if bare.casefold() == NONE:
        return '`%s` reads as the `none` sentinel' % path
    return path_shape_error(bare, 'shared path')


def is_shared(member, shared):
    """True when `member` IS one of the shared paths `shared`, or lies in one ending `/` (a
    folder), casefolded as members compare; never `none`. A literal entry matches a literal member
    only; a folder entry also matches a bare folder or an `x/**` glob inside it. `member` is not
    validated (offer.split_all asks it of changed paths such as `pages/[id].js`)."""
    if not shared or member == NONE:
        return False
    glob = member.endswith(GLOB_SUFFIX)
    parts = (member[:-len(GLOB_SUFFIX)] if glob else member).casefold().split('/')
    for s in shared:
        if s.endswith('/'):
            folder = s[:-1].casefold().split('/')
            if parts[:len(folder)] == folder:
                return True
        elif not glob and parts == s.casefold().split('/'):
            return True
    return False


def members_collide(a, b, shared=()):
    """True iff one member's component list is a prefix of the other's. Component-wise, so
    `Foo.java` and `Foobar.java` are clear; over-approximate by design. A tab a member already
    holds is an ordinary character here. `shared` (`.kit.json` "backlog".shared_paths): a pair
    where either member IS a shared path or lies in a shared folder (is_shared) does not collide
    (`x/**` against a shared `x/f` included); both members are still validated first, and
    `shared` is only asked of a pair that collides without it (a lazy `shared` is read only
    then)."""
    for m in (a, b):
        err = scope_member_error(m, tab_ok=True)
        if err is not None:
            raise UndecidableScope('%s: %s' % (m, err))
    if a == NONE or b == NONE:
        return False
    ca, cb = _components(a), _components(b)
    n = min(len(ca), len(cb))
    if ca[:n] != cb[:n]:
        return False
    return not (is_shared(a, shared) or is_shared(b, shared))


def scopes_collide(scopes_a, scopes_b, shared=()):
    """True iff any member of one set collides with any member of the other. Every member is
    validated, even after a hit; an empty set raises. `shared`: as members_collide."""
    for name, scopes in (('a', scopes_a), ('b', scopes_b)):
        if not scopes:
            raise UndecidableScope(EMPTY_SET % name)
    hit = False
    for a in scopes_a:
        for b in scopes_b:
            if members_collide(a, b, shared):
                hit = True
    return hit


def colliding_pairs(scopes_a, scopes_b, shared=()):
    return [(a, b) for a in scopes_a for b in scopes_b if members_collide(a, b, shared)]


def pull_collisions(sets, shared=()):
    """For every `i < j`, what `scopes_collide(sets[j], sets[i], shared)` and then
    `colliding_pairs(sets[j], sets[i], shared)[0]` decide, each member read once and its
    colliding members found in a component trie instead of by trying every pair: `{(i, j):
    (x, y)}` for a pair whose first collision is `x` of sets[j] with `y` of sets[i],
    `{(i, j): UndecidableScope}` for a pair those calls raise on (an empty set, or the first
    member they meet that is no scope); a clear pair is absent. `shared`: as members_collide."""
    bad = []                # per set: the UndecidableScope of its first unreadable member, or None
    for scopes in sets:
        errs = [(m, scope_member_error(m, tab_ok=True)) for m in scopes]
        bad.append([UndecidableScope('%s: %s' % (m, e)) for m, e in errs if e is not None])
    root = ({}, [])         # node: (children by component, [(set index, member index)])
    for i, scopes in enumerate(sets):
        if scopes and not bad[i]:
            for k, m in enumerate(scopes):
                if m != NONE:
                    node = root
                    for c in _components(m):
                        node = node[0].setdefault(c, ({}, []))
                    node[1].append((i, k))
    exempt = {}

    def is_exempt(m):
        if m not in exempt:
            exempt[m] = is_shared(m, shared)
        return exempt[m]
    out = {}
    for j, b in enumerate(sets):
        for i in range(j):
            a = sets[i]
            if not b or not a:
                out[(i, j)] = UndecidableScope(EMPTY_SET % ('a' if not b else 'b'))
            elif bad[j] or bad[i]:      # met in the order b[0], then a, then the rest of b
                b0_bad = scope_member_error(b[0], tab_ok=True) is not None
                out[(i, j)] = bad[j][0] if b0_bad or not bad[i] else bad[i][0]
        if not b or bad[j]:
            continue
        for x in b:
            if x == NONE:
                continue
            node, hits = root, []
            for c in _components(x):
                node = node[0].get(c)
                if node is None:
                    break
                hits += node[1]                 # y a prefix of x, or x itself
            else:
                stack = list(node[0].values())  # x a prefix of y
                while stack:
                    n = stack.pop()
                    hits += n[1]
                    stack.extend(n[0].values())
            if not hits or is_exempt(x):
                continue
            first = {}
            for i, k in hits:
                if (i < j and (i, j) not in out and k < first.get(i, k + 1)
                        and not is_exempt(sets[i][k])):
                    first[i] = k
            for i, k in first.items():
                out[(i, j)] = (x, sets[i][k])
    return out


def shared_hits(scopes_a, scopes_b, shared):
    """The shared paths a pair exempted by `shared` meets on: for each `(a, b)` that collides
    without `shared` and not with it, the member of the two that is a shared path (`a` when both
    are), each once, in order. A member the grammar cannot read raises UndecidableScope. `shared`
    is asked only of a pair that collides without it."""
    out = []
    for a in scopes_a:
        for b in scopes_b:
            if members_collide(a, b) and (is_shared(a, shared) or is_shared(b, shared)):
                path = a if is_shared(a, shared) else b
                if path not in out:
                    out.append(path)
    return out


COMPLEMENT_CAP = 30     # members `complement` returns at most; more is "cannot auto-narrow"


def member_base(member):
    """`member` without its `/**` glob suffix: the folder a glob covers, else the member."""
    return member[:-len(GLOB_SUFFIX)] if member.endswith(GLOB_SUFFIX) else member


def paths_related(a, b):
    """`members_collide` on two paths without validating them: a tracked path such as
    `pages/[id].js` or `a,b.txt` is not a legal scope member but is a real file."""
    ca, cb = a.casefold().split('/'), b.casefold().split('/')
    n = min(len(ca), len(cb))
    return ca[:n] == cb[:n]


def path_within(base, path):
    """`path` is `base` or lies under it, spelled exactly (letter case included): what a tracked
    path must be to count as inside a member's base."""
    return path == base or path.startswith(base + '/')


def strictly_inside(inner, outer):
    """Member `inner` lies inside member `outer`'s `/**` glob and is not `outer` itself.
    UndecidableScope when either is not a legal member."""
    ci, co = scope_components(inner), scope_components(outer)
    return outer.endswith(GLOB_SUFFIX) and len(ci) > len(co) and ci[:len(co)] == co


def inside_bare_folder(inner, outer):
    """Member `outer` is a bare path (no `/**`) and member `inner` lies strictly below it, so
    `outer` is a folder that covers `inner` (members collide by component prefix). Narrowing
    reads such an `outer` as broad (offer._split, for NARROWS only; NARROW's offer.is_broad
    does not); `strictly_inside`, which the commit side reads, stays the glob's alone.
    UndecidableScope when either is not a legal member."""
    ci, co = scope_components(inner), scope_components(outer)
    return not outer.endswith(GLOB_SUFFIX) and len(ci) > len(co) and ci[:len(co)] == co


def deeper_member(a, b):
    """Of two colliding members, the one inside the other (`a` when they are as deep)."""
    return a if len(scope_components(a)) >= len(scope_components(b)) else b


def complement(member, removed, tree, cap=COMPLEMENT_CAP):
    """The sorted sibling members that cover `member` minus the repo paths in `removed`, over
    `tree` (the tracked paths at the code main; the caller supplies it): `dir/**` for a sibling
    folder with nothing removed under it, a file by name for a sibling file, descent into a
    folder that holds a removed path. `member` is a folder, a `dir/**` glob or a file. It is
    returned as it is (a one-member list) when no removed path collides with it. None when the
    result would exceed `cap` members, or when `member` is a single file holding a removed path
    (a literal .md included), or when `tree` has nothing for it (empty tree, letter-case
    mismatch): the caller cannot auto-narrow. `[]` means every tracked file under the member
    was removed; test `is None`, never `not out`. A malformed `member`, or a `removed` entry that
    is not a plain repo path, raises UndecidableScope; `tree` is not checked."""
    err = scope_member_error(member, tab_ok=True)
    if err is not None:
        raise UndecidableScope('%s: %s' % (member, err))
    for r in removed:
        err = ('a glob, not a path' if r.endswith(GLOB_SUFFIX)
               else path_shape_error(r, 'removed path', tab_ok=True, comma_ok=True))
        if err is not None:
            raise UndecidableScope('%s: %s' % (r, err))
    # paths_related(path, r) for some r in `removed`, as set lookups: path's components are a
    # removed path's or a prefix of one (rpre), or a removed path's are a prefix of path's.
    rset = set(tuple(r.casefold().split('/')) for r in removed)
    rpre = set(t[:k] for t in rset for k in range(1, len(t)))

    def hits_removed(path):
        c = tuple(path.casefold().split('/'))
        return c in rset or c in rpre or any(c[:k] in rset for k in range(1, len(c)))
    base = member_base(member)
    if member == NONE or not hits_removed(base):
        return [member]
    below = base + '/'
    under = [p for p in tree if paths_related(base, p)]
    if not under or any(not path_within(base, p) for p in under):
        return None         # no tracked data for it, or a letter-case mismatch: do not guess
    if not member.endswith(GLOB_SUFFIX) and not any(p.startswith(below) for p in tree):
        return None         # a single file
    children = {}           # folder -> {name: True when the name is a folder (has more below)}
    for p in tree:
        if p.startswith(below):
            parent, rel = base, p[len(below):]
            while True:
                head, sep, rest = rel.partition('/')
                names = children.setdefault(parent, {})
                names[head] = names.get(head, False) or bool(rest)
                if not sep:
                    break
                parent, rel = parent + '/' + head, rest
    out = []

    def descend(prefix):
        names = children.get(prefix, {})
        for name in sorted(names):
            path = prefix + '/' + name
            if names[name]:
                if hits_removed(path):
                    descend(path)
                else:
                    out.append(path + GLOB_SUFFIX)
            elif not hits_removed(path):
                out.append(path)
            if len(out) > cap:
                return

    descend(base)
    return None if len(out) > cap else sorted(out)


def area_from_scope(scopes):
    """`area` is the first component of the first scope that is not `none`, else `none`."""
    for s in scopes:
        if s != NONE:
            return s.split('/')[0]
    return NONE


# --- a changed path against a record's scope (the landing scope check and commit.py's
# narrowed-record check share these: the landing, kitlib.backlog.narrowed) ---------------------

def changed_path_error(path):
    """None when a scope can be said to cover the literal changed path `path`, else why not:
    such a path is covered by no member. A comma or a wildcard character is an ordinary
    character in a changed path. Pure."""
    why = path_shape_error(path, 'path', tab_ok=True, comma_ok=True)
    if why:
        return why
    if path.casefold() == NONE:
        return 'a path that reads as the `none` sentinel'
    return None


def covers(members, path):
    """True when a scope member in `members` covers the literal changed path `path`: one's
    components a prefix of the other's, casefolded (members_collide's comparison). Only the
    member is read in the scope grammar. A member the grammar cannot read, `none`, and a path
    changed_path_error refuses cover nothing. Pure."""
    if changed_path_error(path):
        return False
    have = path.casefold().split('/')
    for m in members:
        try:
            want = scope_components(m)
        except UndecidableScope:
            continue
        n = min(len(want), len(have))
        if want[:n] == have[:n]:
            return True
    return False


def area_lead(area, tops):
    """The area prefix a member of a record carries, `<area>/`, or '' when it carries none: the
    store shared by repositories (the PM data branch's) writes a member `<area>/<path>`; `area`
    is None for a record of any other store, and an area that names a top-level entry of the
    repository (`tops`, casefolded) is a path. Pure."""
    return area + '/' if area and area.casefold() not in tops else ''


def in_repo(members, area, tops):
    """`members`, a record's scope, as paths of this repository: under an area prefix
    (area_lead) a member loses that first component; every other member is as it is. Pure."""
    if not area_lead(area, tops):
        return list(members)
    out = []
    for m in members:
        head, _, rest = m.partition('/')
        out.append(rest if rest and head.casefold() == area.casefold() else m)
    return out
