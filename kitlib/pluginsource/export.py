"""Writing an export of pushed kit main (docs/plugin-source.md).

  remote_main(kit, remote)         the sha the remote's main points at; refuses one not fetched
  sources(kit, s) / tracked_sources(kit, s)
                                   the Source of an export: the kit's main and each plugin_packs
                                   pack's, from the remotes (the refresh) or from the tracking refs
                                   with no network (the hub's job); each pack checkout checked
  export(kit, sha, root)           <root>/<sha12>/: the tracked files at sha but tests/, plugin.json
                                   stamped, each per-platform manifest the running platform's
                                   (platform_manifests), each host's own manifest placed
                                   (host_manifests) and stamped, each pack's skills placed in
                                   its plugin's root (pack_placements) and its manifest stamped
                                   and checked (check_pack_servers), the marker naming the kit's
                                   main checkout; with `packs`, each pack's tree laid over the
                                   kit's on the pack's paths (pack_paths) and the folder named by
                                   layout.folder_name of every sha
  write_marketplace(root, folder)  <root>/.claude-plugin/marketplace.json names that folder and
                                   each pack plugin in it (export_packs)
  sync_live_pointer(s, folder)     plugin-live.json names that folder

The export holds tracked files only (git ls-tree of the commit, blobs from one cat-file batch),
so no worktree, no .git and nothing untracked reaches a plugin cache. It reads git and writes
only under the export root; it fetches nothing and takes no machine lock.
"""
import json
import os
import re

from kitlib import content as kcontent
from kitlib import platform as kitplatform
from kitlib.fs import names
from kitlib.git import batch, cmd, refs, repo
from kitlib.host import registry
from kitlib.pluginsource import layout as plugin_layout


HOOKS_FILE = 'hooks/hooks.json'
# The manifests a renderer writes once per platform, `<name>.<platform>.json` beside each
# (platform_manifests): the hooks, Codex's MCP servers and Claude's plugin manifest.
PLATFORM_FILES = (HOOKS_FILE, 'mcp.json', plugin_layout.MANIFEST)
# A host's own plugin manifest, rendered at hosts/<host>/shell/plugin.json: the export also writes
# it at .<host>-plugin/plugin.json, stamped, where that host looks (host_manifests; Codex reads
# .codex-plugin/plugin.json; docs/plugin-source.md "Codex"). The host's marketplace file is its
# own copy step's to write; this module names no host.
_HOST_MANIFEST = re.compile(r'^hosts/([a-z][a-z0-9-]*)/shell/plugin\.json$')
# A pack's own Claude plugin (docs/content.md "Packs"): its root hosts/<host>/shell/packs/<pack>,
# its manifest <root>/MANIFEST (pack_roots). A plugin's skills may not leave its root, so the export
# places the pack's skills from content/packs/<pack>/skills/ there (pack_placements).
_PACK_MANIFEST = re.compile(r'^(hosts/[a-z][a-z0-9-]*/shell/packs/([a-z][a-z0-9-]*))/%s$'
                            % re.escape(plugin_layout.MANIFEST))
# A server argument from a plugin's root: a host's plugin-root variable (${<HOST>_PLUGIN_ROOT}, or
# ${PLUGIN_ROOT}), which the host replaces with that root, then a /.
PLUGIN_ROOT_ARG = re.compile(r'^\$\{(?:[A-Z][A-Z0-9_]*_)?PLUGIN_ROOT\}/')
# Under a pack plugin's root, hosts/<host>/shell/packs/: the kit renders it, so a pack laid over the
# kit never writes there (pack_paths).
_PACK_ROOT_DIR = re.compile(r'^hosts/[a-z][a-z0-9-]*/shell/packs/')
LEFT_OUT = 'tests'                   # the top-level folder export leaves out
_VERSION = re.compile(rb'("version"\s*:\s*")([^"\\]*)(")')
_BOM = b'\xef\xbb\xbf'


# ---------------------------------------------------------------- git side

def remote_main(kit, remote, what='kit'):
    """The full sha `remote`'s main points at (ls-remote: read-only, writes no ref). RefreshError
    when the remote cannot be read, has no main, or the commit is not in the objects of checkout
    `kit` (`what` names it: the kit, or a pack's checkout)."""
    sha, why = refs.ls_remote(remote, 'refs/heads/%s' % plugin_layout.MAIN, kit)
    if sha is None:
        raise plugin_layout.RefreshError('cannot read %s/%s: %s' % (remote, plugin_layout.MAIN, why))
    if not sha:
        raise plugin_layout.RefreshError('%s has no %s branch' % (remote, plugin_layout.MAIN))
    found, why = batch.commits([sha], kit)
    if found is None:
        raise plugin_layout.RefreshError('cannot look for %s in the %s: %s' % (sha[:12], what, why))
    if not found.get(sha):
        raise plugin_layout.RefreshError('%s/%s is %s, which the %s checkout does not have: fetch the %s first '
                           '(git -C "%s" fetch %s)' % (remote, plugin_layout.MAIN, sha[:12], what, what, kit, remote))
    return sha


class PackMissing(plugin_layout.RefreshError):
    """tracked_sources: a pack checkout with no tracking ref of its remote's main, or one that names
    no commit there (not fetched). `sha` is the kit's main, read before it; `folder` the
    layout.folder_name of the shas read, '' for the pack's."""

    def __init__(self, why, sha, folder):
        super().__init__(why)
        self.sha, self.folder = sha, folder


def _pack_checkouts(kit, sha, s):
    """[(pack, checkout)] of s.packs (plugin_packs), by name, each checked: its shape
    (layout.pack_errors), a folder holding .git, and a pack the kit's content/packs.json at `sha`
    names. RefreshError naming the pack, the path and the reason."""
    errs = plugin_layout.pack_errors(s.packs)
    if errs:
        raise plugin_layout.RefreshError('; '.join(errs))
    packs = {k: v for k, v in (s.packs or {}).items() if not k.startswith('_')}
    if not packs:
        return []
    spec = '%s:%s' % (sha, kcontent.PACKS_REL)
    data, why = batch.cat_file([spec], kit)
    if data is None:
        raise plugin_layout.RefreshError('cannot read %s at %s: %s' % (kcontent.PACKS_REL, sha[:12], why))
    try:
        known = {p.name for p in kcontent.parse_packs(data[spec][1])} if data.get(spec) else set()
    except kcontent.ContentError as e:
        raise plugin_layout.RefreshError(str(e))
    out = []
    for name in sorted(packs):
        path, where = packs[name], '%s.%s: %s' % (plugin_layout.PACKS_KEY, name, packs[name])
        if not os.path.isdir(path) or not os.path.exists(os.path.join(path, '.git')):
            raise plugin_layout.RefreshError('%s is not a git checkout' % where)
        if name not in known:
            raise plugin_layout.RefreshError('%s: the kit\'s %s at %s names no pack %s'
                                             % (where, kcontent.PACKS_REL, sha[:12], name))
        out.append((name, path))
    return out


def _source(sha, shas, checkouts):
    return plugin_layout.Source(sha, shas, checkouts, plugin_layout.folder_name(sha, shas))


def sources(kit, s):
    """The Source an export is made from: the kit's main on s.remote (remote_main) and, for each
    plugin_packs pack (_pack_checkouts), its checkout's s.remote main the same way, ls-remoted in
    that checkout. The refresh, ensure_export and the export they write all read it. RefreshError,
    a pack's naming the pack."""
    sha = remote_main(kit, s.remote)
    shas, checkouts = {}, {}
    for name, path in _pack_checkouts(kit, sha, s):
        try:
            shas[name] = remote_main(path, s.remote, 'pack %s' % name)
        except plugin_layout.RefreshError as e:
            raise plugin_layout.RefreshError('%s.%s: %s' % (plugin_layout.PACKS_KEY, name, e))
        checkouts[name] = path
    return _source(sha, shas, checkouts)


def tracked_sources(kit, s):
    """sources with no network, for the hub's job (every EVERY_S): the kit's and each pack
    checkout's refs/remotes/<s.remote>/main. None when the kit has no such ref; PackMissing when a
    pack checkout has none, or one naming no commit there; RefreshError otherwise. Nothing here
    fetches: a pack checkout's tracking ref moves when its own landings push from it, or when it
    is fetched (docs/plugin-source.md "Packs from their own repository")."""
    sha, why = plugin_layout.tracking_main(kit, s.remote)
    if sha is None:
        raise plugin_layout.RefreshError('cannot read %s/%s: %s' % (s.remote, plugin_layout.MAIN, why))
    if not sha:
        return None
    shas, checkouts = {}, {}
    for name, path in _pack_checkouts(kit, sha, s):
        got, why = plugin_layout.tracking_main(path, s.remote)
        if not got:
            raise PackMissing('%s.%s: %s has no %s/%s commit%s: fetch the pack (git -C "%s" fetch %s)'
                              % (plugin_layout.PACKS_KEY, name, path, s.remote, plugin_layout.MAIN,
                                 ' (%s)' % why if why else '', path, s.remote),
                              sha, plugin_layout.folder_name(sha, dict(shas, **{name: ''})))
        shas[name], checkouts[name] = got, path
    return _source(sha, shas, checkouts)


def _count(kit, sha):
    out, why = cmd.run_text(['rev-list', '--count', sha], kit)
    if out is None or not out.isdigit():
        raise plugin_layout.RefreshError('cannot count the commits of %s: %s' % (sha[:12], why or repr(out)))
    return int(out)


def _tree(kit, sha):
    """[(mode, type, oid, path)] of every entry at sha, recursively."""
    out, why = cmd.run(['ls-tree', '-r', '-z', '--full-tree', sha], kit)
    if out is None:
        raise plugin_layout.RefreshError('cannot list the files of %s: %s' % (sha[:12], why))
    entries = []
    for rec in out.split(b'\0'):
        if not rec:
            continue
        head, _, path = rec.partition(b'\t')
        parts = head.split()
        if len(parts) != 3 or not path:
            raise plugin_layout.RefreshError('cannot read a git ls-tree line: %r' % rec[:200])
        entries.append((parts[0].decode('ascii'), parts[1].decode('ascii'), parts[2].decode('ascii'),
                        path.decode('utf-8')))
    return entries


def kit_version(manifest):
    """The `version` in plugin.json bytes, or RefreshError."""
    try:
        data = json.loads(manifest.decode('utf-8-sig'))
    except (UnicodeDecodeError, ValueError) as e:
        raise plugin_layout.RefreshError('the kit\'s %s is not JSON: %s' % (plugin_layout.MANIFEST, e))
    v = data.get('version') if isinstance(data, dict) else None
    if not isinstance(v, str) or not v:
        raise plugin_layout.RefreshError('the kit\'s %s has no version' % plugin_layout.MANIFEST)
    return v


def stamped_version(base, count, pack_counts=()):
    """`<kit version>-main.<commit count>`: rises with every push to main, no commit needed. With
    `pack_counts` (each laid-over pack's commit count, by pack name), `.<count>` for each: one
    version, stamped on every manifest, rises with a push to a pack alone too."""
    return '%s-main.%d' % (base, count) + ''.join('.%d' % c for c in pack_counts)


def stamp(manifest, version, name=plugin_layout.MANIFEST):
    """plugin.json bytes with its one `version` value replaced; every other byte (a BOM, the
    layout) kept. RefreshError, naming the manifest `name`, when the file does not hold exactly one."""
    found = _VERSION.findall(manifest)
    if len(found) != 1:
        raise plugin_layout.RefreshError('%s holds %d "version" keys, not one' % (name, len(found)))
    return _VERSION.sub(lambda m: m.group(1) + version.encode('utf-8') + m.group(3), manifest)


def _safe_rel(path):
    """True for a tree path that writes one file inside the export folder on Windows: relative,
    `/`-separated, no `\\` or `:`, no empty, `.` or `..` part, no part ending in a dot or a space
    (Windows drops those), and no reserved device name (CON, NUL, COM1, ...; with any extension)."""
    if '\\' in path or ':' in path or os.path.isabs(path):
        return False
    for p in path.split('/'):
        if p in ('', '.', '..') or p[-1] in '. ':
            return False
        if names.device_name(p):
            return False
    return True


def host_manifests(oids):
    """{export path: blob oid} of each host's own plugin manifest: hosts/<host>/shell/plugin.json
    of the tree (`oids`: {path: oid}) placed at .<host>-plugin/plugin.json, where that host reads
    it, unless the tree holds that path itself (Claude's .claude-plugin/plugin.json)."""
    placed = {}
    for path, oid in oids.items():
        m = _HOST_MANIFEST.match(path)
        if m and '.%s-plugin/plugin.json' % m.group(1) not in oids:
            placed['.%s-plugin/plugin.json' % m.group(1)] = oid
    return placed


def pack_roots(paths):
    """{pack: its plugin's root} of each pack manifest among the tree `paths`."""
    return {m.group(2): m.group(1) for m in (_PACK_MANIFEST.match(p) for p in paths) if m}


def tree_packs(oids, data):
    """The Packs of the tree's content/packs.json (`oids`: {path: oid}; `data`: {oid: (type,
    bytes)}), checked against the tree's skill folders by kitlib.content.skill_layout, the check
    load runs; () when the tree has no packs. RefreshError for a tree that check refuses."""
    oid = oids.get(kcontent.PACKS_REL)
    packs_data = data[oid][1] if oid is not None and oid in data else None
    paths = [p for p in oids if p.startswith((kcontent.SKILLS_REL + '/', kcontent.PACKS_DIR_REL + '/'))]
    try:
        return kcontent.skill_layout(paths, packs_data)[1]
    except kcontent.ContentError as e:
        raise plugin_layout.RefreshError(str(e))


def pack_placements(oids, packs, modes=None):
    """{export path: blob oid}: each file of a pack's skill folders,
    content/packs/<pack>/skills/<skill>/<rest> (kitlib.content.skill_of), placed again at
    <pack root>/skills/<skill>/<rest> for each pack whose manifest the tree holds (pack_roots;
    content/packs/ keeps them too, for a host that loads that folder itself, as Codex does). Given
    `modes` ({path: git mode}), each placed path gets its source's mode there, so an executable
    file stays one. RefreshError for a pack manifest no pack of `packs` names, or a placed path the tree holds."""
    named = {p.name: p for p in packs}
    placed = {}
    for pack, root in sorted(pack_roots(oids).items()):
        if pack not in named:
            raise plugin_layout.RefreshError('%s/%s is a pack plugin, but %s names no pack %s'
                                             % (root, plugin_layout.MANIFEST, kcontent.PACKS_REL, pack))
        prefix = kcontent.PACK_SKILLS_REL % pack + '/'
        for path, oid in sorted(oids.items()):
            got = kcontent.skill_of(path)
            if got is None or got[1] != pack or got[0] not in named[pack].skills:
                continue
            dest = '%s/skills/%s' % (root, path[len(prefix):])
            if dest in oids:
                raise plugin_layout.RefreshError('the tree holds %s, where the export places '
                                                 'pack %s\'s skill %s' % (dest, pack, got[0]))
            placed[dest] = oid
            if modes is not None and path in modes:
                modes[dest] = modes[path]
    return placed


def check_pack_servers(folder, roots):
    """RefreshError unless each MCP server argument of each pack plugin's manifest under `folder`
    (`roots`: {pack: root}) that starts with PLUGIN_ROOT_ARG, that replaced by the pack's root, names
    a file inside `folder` (a pack's servers live in the kit's own folders, outside its root)."""
    top = os.path.normcase(os.path.realpath(folder))
    for pack, root in sorted(roots.items()):
        rel = root + '/' + plugin_layout.MANIFEST
        try:
            with open(os.path.join(folder, *rel.split('/')), encoding='utf-8-sig') as fh:
                servers = json.load(fh).get('mcpServers') or {}
            args = [(name, a) for name, srv in sorted(servers.items()) for a in srv.get('args') or ()]
        except (OSError, ValueError, AttributeError, TypeError) as e:
            raise plugin_layout.RefreshError('cannot read pack %s\'s %s: %s' % (pack, rel, e))
        for name, arg in args:
            m = PLUGIN_ROOT_ARG.match(arg) if isinstance(arg, str) else None
            if m is None:
                continue
            full = os.path.realpath(os.path.join(folder, *root.split('/'), *arg[m.end():].split('/')))
            inside = os.path.normcase(full).startswith(top + os.sep)
            if not inside or not os.path.isfile(full):
                raise plugin_layout.RefreshError('pack %s\'s MCP server %s names %s, which is no file in the '
                                                 'export (%s)' % (pack, name, arg, rel))


def _on(path, entries):
    """`path` is one of `entries` or under one of them that ends in /."""
    return any(path == e or (e.endswith('/') and path.startswith(e)) for e in entries)


def pack_paths(pack, oids, data):
    """The paths pack `pack` lays over the kit tree (`oids`: {path: oid}; `data`: {oid: (type,
    bytes)}): its interface's files ({host} expanded from the tree's hosts.json; kitlib.content
    parse_interface) and its skill folder, less every pack plugin root (the kit renders those).
    RefreshError for a tree with no interface for it, or one that cannot be read."""
    def blob(rel):
        oid = oids.get(rel)
        return data[oid][1] if oid is not None and data.get(oid) else None
    rel = kcontent.interface_rel(pack)
    face = blob(rel)
    if face is None:
        raise plugin_layout.RefreshError('the kit has no %s, so pack %s\'s paths are not known' % (rel, pack))
    try:
        face = kcontent.parse_interface(face, kcontent.host_names(blob(kcontent.HOSTS_REL)), rel)
    except kcontent.ContentError as e:
        raise plugin_layout.RefreshError(str(e))
    paths = [p for p in kcontent.interface_paths(face) if not _PACK_ROOT_DIR.match(p)]
    return tuple(paths) + (kcontent.PACK_SKILLS_REL % pack + '/',)


def _overlay(entries, skipped, data, oids, packs):
    """Lay each pack of `packs` ({pack: (checkout, sha)}) over the kit's `entries` (its ls-tree,
    LEFT_OUT gone) on its pack_paths: ([entries] composed, [skipped]: the kit's `skipped` paths off
    every pack's paths, and the pack entries that are no blob, named `<pack>:<path>`); `data` is
    given the pack blobs. A pack entry passes the kit's filters (LEFT_OUT, _safe_rel; a symlink or
    submodule is skipped); one under a pack plugin root refuses."""
    for name in sorted(packs):
        checkout, sha = packs[name]
        on = pack_paths(name, oids, data)
        mine = [e for e in _tree(checkout, sha) if e[3].split('/')[0] != LEFT_OUT]
        under = [e[3] for e in mine if _PACK_ROOT_DIR.match(e[3])]
        if under:
            raise plugin_layout.RefreshError('pack %s at %s holds %s, under a pack plugin root the kit renders'
                                             % (name, sha[:12], under[0]))
        mine = [e for e in mine if _on(e[3], on)]
        blobs = [e for e in mine if e[1] == 'blob' and e[0] != '120000']
        bad = [e[3] for e in blobs if not _safe_rel(e[3])]
        if bad:
            raise plugin_layout.RefreshError('pack %s at %s holds a path that cannot be written safely: %r'
                                             % (name, sha[:12], bad[0]))
        got, why = batch.cat_file(sorted({e[2] for e in blobs}), checkout)
        if got is None:
            raise plugin_layout.RefreshError('cannot read the files of pack %s at %s: %s' % (name, sha[:12], why))
        data.update(got)
        skipped = ([p for p in skipped if not _on(p, on)]
                   + ['%s:%s' % (name, e[3]) for e in mine if e not in blobs])
        entries = [e for e in entries if not _on(e[3], on)] + blobs
    return entries, skipped


def _left_out(oids, roots):
    """The pack plugin roots of `roots` ({pack: root}) whose pack has no skill in the tree: {pack:
    root}. The export leaves each out (no manifest, no marketplace entry), so an export of a kit
    whose pack lives in its own repository, with no pack laid over, names no pack plugin."""
    return {pack: root for pack, root in roots.items()
            if not any(p.startswith(kcontent.PACK_SKILLS_REL % pack + '/') for p in oids)}


def platform_manifests(paths, platform):
    """{manifest path: the path whose bytes the export writes there} for `platform`: each
    PLATFORM_FILES manifest among `paths` (`<dir>/hooks/hooks.json`, `<dir>/mcp.json`,
    MANIFEST) with its `<name>.<platform>.json` beside it (the host renderers write one per
    platform; docs/content.md "Manifests"). Windows: none, the files the plugin names are its own."""
    if platform == 'windows':
        return {}
    have = set(paths)
    swap = {}
    for path in have:
        if any(path == name or path.endswith('/' + name) for name in PLATFORM_FILES):
            other = path[:-len('.json')] + '.%s.json' % platform
            if other in have:
                swap[path] = other
    return swap


def export(kit, sha, root, now=None, made_by='tools/plugin_refresh.py', platform=None, packs=None):
    """<root>/<sha12>: the tracked files at `sha` but the top-level tests/ (LEFT_OUT: no tool reads
    the kit's tests from an export, and they were half its size), plugin.json's version stamped,
    each per-platform manifest holding the running `platform`'s file (platform_manifests; a
    swapped plugin.json is stamped too), each host's own manifest written where that host looks
    and stamped (host_manifests), and the marker (`made_by`: the tool that wrote it;
    `checkout`: the main checkout of `kit`'s repository, left out when git cannot place it). Written into <sha12>.tmp and renamed, so a folder by the
    final name is always whole. An existing folder whose marker names `sha` is kept as it is.
    A 100755 blob is chmodded 0o755 unless the running host is Windows (kitplatform.NAME, not
    the `platform` argument, which picks only the manifests), so git runs the kit githooks.
    `packs` ({pack: (its checkout, sha)}; docs/plugin-source.md "Packs from their own
    repository"): each laid over the kit tree on its pack_paths (_overlay), the folder named by
    layout.folder_name of every sha, `.<pack count>` added to the version for each, and the
    marker given `packs` and `folder`; without it every byte is as it was. A pack plugin root
    whose pack has no skill in the tree is left out (_left_out). Returns (folder, version)."""
    shas = {p: packs[p][1] for p in packs} if packs else {}
    name = plugin_layout.folder_name(sha, shas)
    dest = os.path.join(root, name)
    have = plugin_layout.read_marker(dest)
    if have and have.get('sha') == sha and (have.get('packs') or {}) == shas:
        return dest, have.get('version')
    if os.path.exists(dest):
        raise plugin_layout.RefreshError('%s exists and is not an export of %s; move it away first' % (dest, sha[:12]))
    entries = [e for e in _tree(kit, sha) if e[3].split('/')[0] != LEFT_OUT]
    blobs = [e for e in entries if e[1] == 'blob' and e[0] != '120000']
    bad = [e[3] for e in blobs if not _safe_rel(e[3])]
    if bad:
        raise plugin_layout.RefreshError('the tree of %s holds a path that cannot be written safely: %r' % (sha[:12], bad[0]))
    data, why = batch.cat_file(sorted({e[2] for e in blobs}), kit)
    if data is None:
        raise plugin_layout.RefreshError('cannot read the files of %s: %s' % (sha[:12], why))
    manifest = next((data.get(e[2]) for e in blobs if e[3] == plugin_layout.MANIFEST), None)
    if not manifest:
        raise plugin_layout.RefreshError('%s has no %s' % (sha[:12], plugin_layout.MANIFEST))
    skipped = [e[3] for e in entries if e not in blobs]
    if shas:
        blobs, skipped = _overlay(blobs, skipped, data, {e[3]: e[2] for e in blobs}, packs)
    version = stamped_version(kit_version(manifest[1]), _count(kit, sha),
                              [_count(packs[p][0], shas[p]) for p in sorted(shas)])
    oids = {e[3]: e[2] for e in blobs}
    roots = pack_roots(oids)
    gone = _left_out(oids, roots)
    if gone:
        blobs = [e for e in blobs if not any(e[3].startswith(r + '/') for r in gone.values())]
        oids = {e[3]: e[2] for e in blobs}
        roots = {p: r for p, r in roots.items() if p not in gone}
    modes = {e[3]: e[0] for e in blobs}
    swap = platform_manifests(oids, kitplatform.NAME if platform is None else platform)
    placed = host_manifests(oids)
    stamped = {plugin_layout.MANIFEST} | set(placed) | {r + '/' + plugin_layout.MANIFEST for r in roots.values()}
    placed.update(pack_placements(oids, tree_packs(oids, data), modes))
    tmp = dest + '.tmp'
    if os.path.lexists(tmp):
        plugin_layout._rmtree(tmp)
    os.makedirs(tmp)
    for path, oid in [(e[3], e[2]) for e in blobs] + sorted(placed.items()):
        oid = oids[swap[path]] if path in swap else oid
        got = data.get(oid)
        if got is None:
            raise plugin_layout.RefreshError('git has no blob %s for %s' % (oid[:12], path))
        body = got[1]
        if path in stamped:
            body = stamp(body, version, path)
        full = os.path.join(tmp, *path.split('/'))
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, 'wb') as fh:
            fh.write(body)
        if modes.get(path) == '100755' and kitplatform.NAME != 'windows':
            os.chmod(full, 0o755)  # git skips a non-executable hook (githooks/pre-push)
    check_pack_servers(tmp, roots)
    marker = {'sha': sha, 'version': version, 'exported_at': plugin_layout._stamp(now),
              'skipped': skipped, 'made_by': made_by}
    if shas:
        marker.update(packs=shas, folder=name)
    checkout = repo.main_checkout_toplevel(kit)
    if checkout:
        marker['checkout'] = checkout
    with open(os.path.join(tmp, plugin_layout.MARKER), 'w', encoding='utf-8', newline='\n') as fh:
        json.dump(marker, fh, indent=2)
        fh.write('\n')
    os.rename(tmp, dest)
    return dest, version


def export_packs(folder):
    """[(plugin name, pack root)] of each pack plugin export folder `folder` holds (its manifest
    under hosts/<host>/shell/packs/<pack>/), sorted by root; RefreshError for one that names none."""
    out = []
    packs = os.path.join(folder, 'hosts')
    for host in sorted(os.listdir(packs)) if os.path.isdir(packs) else ():
        base = os.path.join(packs, host, 'shell', 'packs')
        for pack in sorted(os.listdir(base)) if os.path.isdir(base) else ():
            rel = 'hosts/%s/shell/packs/%s' % (host, pack)
            if not _PACK_MANIFEST.match(rel + '/' + plugin_layout.MANIFEST):
                continue
            path = os.path.join(base, pack, *plugin_layout.MANIFEST.split('/'))
            if not os.path.isfile(path):
                continue
            try:
                with open(path, encoding='utf-8-sig') as fh:
                    name = json.load(fh).get('name')
            except (OSError, ValueError, AttributeError) as e:
                raise plugin_layout.RefreshError('cannot read %s: %s' % (path, e))
            if not isinstance(name, str) or not name:
                raise plugin_layout.RefreshError('%s names no plugin' % path)
            out.append((name, rel))
    return out


def write_marketplace(root, folder):
    """<root>/.claude-plugin/marketplace.json: the marketplace `pm-kit` whose plugin `pm-kit` is
    `./<folder>`, and each pack plugin the export holds (export_packs) at `./<folder>/<pack root>`.
    The names never change, so agent names (pm-kit:<agent>) and allow entries do not.
    A host with a marketplace file of its own writes it in its copy step (docs/plugin-source.md
    "Codex")."""
    plugins = [{'name': registry.PLUGIN_NAME, 'source': './%s' % folder,
                'description': 'The PM kit: agents, skills and the machine lock and hub MCP servers.'}]
    plugins += [{'name': name, 'source': './%s/%s' % (folder, rel),
                 'description': 'A PM kit pack: its skills and MCP servers (docs/content.md "Packs").'}
                for name, rel in export_packs(os.path.join(root, folder))]
    plugin_layout._write_json(plugin_layout.marketplace_path(root), {
        'name': registry.PLUGIN_NAME,
        'description': 'The PM kit\'s plugin, exported from pushed kit main (docs/plugin-source.md).',
        'owner': {'name': 'PM kit'},
        'plugins': plugins,
    })


def _pointer_body(s, name):
    """What the live pointer should hold for export folder `name`, from that folder's marker; None
    when there is no pointer setting or the folder has no marker (it is not named)."""
    if not s.live_pointer:
        return None
    folder = os.path.join(s.export_dir, name)
    marker = plugin_layout.read_marker(folder)
    if not marker:
        return None
    return {'schema': 1, 'root': s.export_dir, 'folder': name, 'path': folder,
            'sha': marker.get('sha'), 'version': marker.get('version'),
            'exported_at': marker.get('exported_at')}


def sync_live_pointer(s, name, out=None):
    """Make the live pointer (s.live_pointer; None: nothing) name export folder `name` of s.export_dir,
    from that folder's marker (so a folder with none is not named). It is written only when missing
    or different, through a temp file and os.replace. A failed write is a WARNING line, never an
    error: the export stands without it."""
    body = _pointer_body(s, name)
    if body is None or plugin_layout.read_live_pointer(s.live_pointer) == body:
        return
    try:
        plugin_layout._write_json(s.live_pointer, body)
    except OSError as e:
        (out or (lambda line: None))('WARNING: live pointer %s not written: %s' % (s.live_pointer, e))
