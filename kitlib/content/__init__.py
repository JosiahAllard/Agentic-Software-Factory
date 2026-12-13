"""kitlib.content: render `content/` into each host's files (docs/content.md).

`load(root)` reads every role (`content/roles/*.md`, kitlib.host.content.parse_role), every
skill folder (the core's `content/skills/<name>/` and each pack's
`content/packs/<pack>/skills/<name>/`, its files as bytes) and the packs (`content/packs.json`;
none without the file: docs/content.md "Packs"). `skill_layout(paths, packs_data)` is the one
check of those folders against packs.json, over kit-relative paths and the file's bytes, so the
plugin export runs it on the exported tree too; `skill_of(rel)` names the skill folder a path is
in. `parse_interface(data, hosts)` reads a pack's interface file (docs/content.md "The pack's
interface"), each {host} entry expanded; the interface test and the plugin export both read it. `skill_folders(root)` lists the skill folders a reader walks, `skill_folders_of(content)` those
of a loaded Content. `render(root, renderers)` asks each
host's ContentRenderer for its files. `drift` compares them with the committed files: a file that
differs, one that is missing, and one in a folder a renderer owns that it no longer writes, or in a
folder it has retired (`retired()`, optional), is stale.
`write` makes the committed files what the renderers say, and removes the stale ones; it refuses
a root that is an installed plugin export (its `.pm-kit-export` marker).

`load_kit(root)` reads `kit.json`, the kit's one name and version (ARCHITECTURE.md "Packaging"). A
renderer that also has `manifests(kit, content)` (a host's plugin manifests, which carry that
version) is asked for those files too, and they are checked and written like the rest.

The renderers are passed in: this package names no host and imports none (the host is chosen at
the edge, tools/render_content.py). Given `tiers` ({host: (tier -> model, role -> model)}, every host's, whichever
renderers run), `render` also remakes docs/ROSTER.md's tables (kitlib.content.rosterdoc), so the roster is
checked and written like the host files. Pure file work: no printing, no exit.

`roster(kit)` is the kit's role list, read from the role files and nothing else (ARCHITECTURE.md
"Content"): a RosterEntry (name, mode, tier, group, run) per role, by name.
The launcher's KIT_AGENTS and the backlog policy's groups (kitlib.backlog.roles) are read from it.

`names_of(name)` is a role's name with its old or new one (ALIASES). `role_modes(kit)` is {role: mode} from the role files under the kit root `kit`, for the guard's
role policy (docs/guard-jail-roles.md "Role policy"); `role_mode(name, kit)` one role's, an old name
(ALIASES) read as its new one; `role_writes(name, kit)` the paths its `writes` names;
`role_model(name, tiers, role_models, kit)` the model a host runs it on (the launcher's deep-worker). These and
roster share one read of the role files per kit root, cached, so the guard's hook path parses
them once. None raises: no `content/roles` folder gives {}, and a role file that cannot be read
or parsed is left out, so the policy is off for that role rather than the guard failing.
"""
import collections
import dataclasses
import json
import os
import re

from kitlib.host.content import MODES, Content, ContentError, Pack, Skill, parse_role

ROLES_REL = 'content/roles'
SKILLS_REL = 'content/skills'
PACKS_REL = 'content/packs.json'
PACKS_DIR_REL = 'content/packs'                # each pack's own folder: PACKS_DIR_REL/<pack>
PACK_SKILLS_REL = PACKS_DIR_REL + '/%s/skills'  # a pack's skill folders (% the pack's name)
PACK_KEYS = ('mcp',)
INTERFACE = 'interface.json'                   # each pack's interface: PACKS_DIR_REL/<pack>/INTERFACE
HOSTS_REL = 'hosts.json'
HOST = '{host}'                                # in an interface path: each host hosts.json names
KIT_REL = 'kit.json'
ROSTER_REL = 'docs/ROSTER.md'
SKIP_DIRS = ('__pycache__',)
# kitlib.pluginsource.layout.MARKER, in every installed plugin export; spelled here, not imported, so the
# lock tool, which reaches this module, does not reach pluginsource (tests/lock/test_release.py)
EXPORT_MARKER = '.pm-kit-export'
# a role's old name -> its name now, for one release (docs/ROSTER.md; the launcher's AGENT_ALIASES)
ALIASES = {'opus-worker': 'senior-worker'}
_ROLES = {}
_KIT_NAME = re.compile(r'[a-z][a-z0-9-]*\Z')
_VERSION = re.compile(r'\d+\.\d+\.\d+\Z')
# One role in the roster: its name, mode (MODES or None), tier, group (kitlib.host.content.GROUPS
# or None: a role with no mode) and run ('session' for a launched-only role, else None).
RosterEntry = collections.namedtuple('RosterEntry', 'name mode tier group run')
# A pack's interface file, read by parse_interface.
Interface = collections.namedtuple('Interface', 'files names uses used_by')


def names_of(name):
    """(name, then every other name the same role goes by in ALIASES): its new name for an old
    one, its old names for a new one."""
    out = [name]
    for old, new in ALIASES.items():
        other = new if old == name else old if new == name else None
        if other and other not in out:
            out.append(other)
    return tuple(out)


def load_kit(root):
    """{"name", "version"} from `<root>/kit.json`: exactly those keys, a lowercase name and an
    N.N.N version; ContentError otherwise."""
    try:
        with open(_join(root, KIT_REL), 'rb') as f:
            kit = json.loads(f.read().decode('utf-8'))
    except (OSError, UnicodeDecodeError, ValueError) as e:
        raise ContentError('%s cannot be read: %s' % (KIT_REL, e)) from None
    if not isinstance(kit, dict) or set(kit) != {'name', 'version'} \
            or not isinstance(kit['name'], str) or not _KIT_NAME.match(kit['name']) \
            or not isinstance(kit['version'], str) or not _VERSION.match(kit['version']):
        raise ContentError('%s must be {"name": "<lowercase name>", "version": "N.N.N"}' % KIT_REL)
    return kit


def _join(root, rel):
    return os.path.join(root, *rel.split('/'))


def _files_under(folder):
    """Every file below `folder`, as posix paths relative to it, sorted."""
    out = []
    for dirpath, dirs, files in os.walk(folder):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
        rel = os.path.relpath(dirpath, folder)
        for f in files:
            out.append(f if rel == '.' else '/'.join(rel.split(os.sep) + [f]))
    return sorted(out)


def load_roles(root):
    folder = _join(root, ROLES_REL)
    roles = []
    for n in sorted(os.listdir(folder)):
        if not n.endswith('.md'):
            continue
        with open(os.path.join(folder, n), 'rb') as f:
            role = parse_role(f.read(), '%s/%s' % (ROLES_REL, n))
        if role.name != n[:-3]:
            raise ContentError('%s/%s: name %s is not the file name' % (ROLES_REL, n, role.name))
        roles.append(role)
    if not roles:
        raise ContentError('%s: no roles' % ROLES_REL)
    return tuple(roles)


def skill_dir(name, pack=None):
    """The kit-relative folder of skill `name`: SKILLS_REL/<name> for a core skill, else
    PACK_SKILLS_REL/<name> of pack `pack`."""
    return '%s/%s' % (SKILLS_REL if pack is None else PACK_SKILLS_REL % pack, name)


def skill_of(rel):
    """(skill, pack or None) for the kit-relative posix path `rel` of a file inside a skill folder
    (SKILLS_REL/<skill>/<rest> or PACK_SKILLS_REL/<skill>/<rest>), else None."""
    parts = rel.split('/')
    if len(parts) >= 4 and parts[:2] == SKILLS_REL.split('/'):
        return parts[2], None
    if len(parts) >= 6 and parts[:2] == PACKS_DIR_REL.split('/') and parts[3] == 'skills':
        return parts[4], parts[2]
    return None


def skill_layout(paths, packs_data):
    """(core skill names, Packs) from `paths`, the kit-relative posix paths of the files under
    SKILLS_REL and PACKS_DIR_REL, and `packs_data`, content/packs.json's bytes (None: no file):
    parse_packs, each Pack's skills its PACK_SKILLS_REL folders, both sorted by name. Reads
    nothing. ContentError for a PACKS_DIR_REL/<pack> packs.json does not name, a skill name in
    two folders, a skill folder with no SKILL.md, or a packs.json parse_packs refuses."""
    packs = parse_packs(packs_data) if packs_data is not None else ()
    named = {p.name for p in packs}
    where, has_md = {}, set()
    for rel in sorted(paths):
        parts = rel.split('/')
        if len(parts) > 3 and parts[:2] == PACKS_DIR_REL.split('/') and parts[2] not in named:
            raise ContentError('%s/%s: no pack %s in %s' % (PACKS_DIR_REL, parts[2], parts[2], PACKS_REL))
        got = skill_of(rel)
        if got is None:
            continue
        skill, pack = got
        if where.get(skill, pack) != pack:
            raise ContentError('skill %s is in two folders: %s and %s'
                               % (skill, skill_dir(skill, where[skill]), skill_dir(skill, pack)))
        where[skill] = pack
        if rel == skill_dir(skill, pack) + '/SKILL.md':
            has_md.add(skill)
    missing = sorted(set(where) - has_md)
    if missing:
        raise ContentError('%s: no SKILL.md' % skill_dir(missing[0], where[missing[0]]))
    core = tuple(sorted(s for s, p in where.items() if p is None))
    return core, tuple(dataclasses.replace(p, skills=tuple(sorted(s for s, q in where.items() if q == p.name)))
                       for p in packs)


def skill_folders(root):
    """((kit-relative folder, pack or None), ...): SKILLS_REL, then each PACK_SKILLS_REL folder
    under `<root>/content/packs`, by pack name. The one way a reader finds the skill folders."""
    try:
        names = sorted(os.listdir(_join(root, PACKS_DIR_REL)))
    except OSError:
        names = []
    return ((SKILLS_REL, None),) + tuple((PACK_SKILLS_REL % n, n) for n in names
                                         if os.path.isdir(_join(root, PACK_SKILLS_REL % n)))


def skill_folders_of(content):
    """The kit-relative skill folders of `content` (a Content): SKILLS_REL, then each of its packs'
    PACK_SKILLS_REL folder that holds a skill, by pack name. skill_folders without the disk, for a
    renderer, which reads nothing."""
    return (SKILLS_REL,) + tuple(PACK_SKILLS_REL % p.name for p in content.packs if p.skills)


def _layout(root):
    """skill_layout of the files under `<root>`'s SKILLS_REL and PACKS_DIR_REL and its packs.json."""
    paths = ['%s/%s' % (rel, f) for rel in (SKILLS_REL, PACKS_DIR_REL) for f in _files_under(_join(root, rel))]
    try:
        with open(_join(root, PACKS_REL), 'rb') as f:
            data = f.read()
    except FileNotFoundError:
        data = None
    return skill_layout(paths, data)


def load_skills(root, layout=None):
    """Every Skill under `<root>` (skill_layout's folders, `layout` when given), by name."""
    core, packs = layout or _layout(root)
    where = dict([(n, None) for n in core] + [(n, p.name) for p in packs for n in p.skills])
    skills = []
    for n in sorted(where):
        d = _join(root, skill_dir(n, where[n]))
        files = []
        for rel in _files_under(d):
            with open(os.path.join(d, *rel.split('/')), 'rb') as f:
                files.append((rel, f.read()))
        skills.append(Skill(name=n, files=tuple(files)))
    return tuple(skills)


def parse_packs(data):
    """The Packs of content/packs.json's bytes `data`, sorted by name: {pack: {"mcp": [server]}},
    each Pack's skills empty (skill_layout fills them from the folders). ContentError for a file
    not of that shape, an unknown key (the old "skills" among them: a pack's skills are its
    folder), or a name in two packs."""
    try:
        raw = json.loads(data.decode('utf-8'))
    except (UnicodeDecodeError, ValueError) as e:
        raise ContentError('%s: not JSON: %s' % (PACKS_REL, e)) from None
    if not isinstance(raw, dict):
        raise ContentError('%s: not an object' % PACKS_REL)
    packs, seen = [], {}
    for name in sorted(raw):
        body, where = raw[name], '%s: pack %s' % (PACKS_REL, name)
        if not _KIT_NAME.match(name) or not isinstance(body, dict):
            raise ContentError('%s: a pack is a lowercase name and an object' % where)
        unknown = sorted(set(body) - set(PACK_KEYS))
        if unknown:
            raise ContentError('%s: unknown key %s (known: %s; a pack\'s skills are its folder, %s)'
                               % (where, ', '.join(unknown), ', '.join(PACK_KEYS), PACK_SKILLS_REL % name))
        items = body.get('mcp', [])
        if not isinstance(items, list) or not all(isinstance(i, str) and _KIT_NAME.match(i) for i in items):
            raise ContentError('%s: mcp is a list of names' % where)
        for i in items:
            if i in seen:
                raise ContentError('%s: mcp %s is in pack %s too' % (where, i, seen[i]))
            seen[i] = name
        packs.append(Pack(name=name, skills=(), mcp=tuple(items)))
    return tuple(packs)


def load_packs(root):
    """The Packs under `<root>` (skill_layout: content/packs.json and the pack folders); () when
    there is no packs.json."""
    return _layout(root)[1]


def interface_rel(pack):
    """The kit-relative path of pack `pack`'s interface file (docs/content.md "The pack's interface")."""
    return '%s/%s/%s' % (PACKS_DIR_REL, pack, INTERFACE)


def host_names(data):
    """The host names of hosts.json's bytes `data`, sorted; [] for None. ContentError for a file
    that is not a JSON object."""
    if data is None:
        return []
    try:
        raw = json.loads(data.decode('utf-8-sig') if isinstance(data, bytes) else data)
    except (UnicodeDecodeError, ValueError) as e:
        raise ContentError('%s: not JSON: %s' % (HOSTS_REL, e)) from None
    if not isinstance(raw, dict):
        raise ContentError('%s: not an object' % HOSTS_REL)
    return sorted(raw)


def parse_interface(data, hosts, where=INTERFACE):
    """The Interface of an interface file's bytes or text `data` (`where` names it in an error),
    each entry holding HOST expanded to one path per name of `hosts` (none: no path):
    files [(entry, (path, ...))], names, uses {imports, scripts, skills} and used_by
    [(entry, (path, ...), holds or None)]. ContentError for a file not of that shape. The one
    reader: the pack's interface test and the plugin export both read the file through it."""
    try:
        raw = json.loads(data.decode('utf-8-sig') if isinstance(data, bytes) else data)
        files, names, uses = raw['files'], raw['names'], raw['uses']
        used = [(u['path'], u.get('holds')) for u in raw['used_by']]
        if not (all(isinstance(f, str) for f in files) and isinstance(uses, dict)
                and all(isinstance(p, str) for p, _h in used)):
            raise TypeError('an entry is not a path')
    except (UnicodeDecodeError, ValueError, KeyError, TypeError, AttributeError) as e:
        raise ContentError('%s: not an interface: %s' % (where, e)) from None

    def expand(entry):
        return tuple(entry.replace(HOST, h) for h in hosts) if HOST in entry else (entry,)

    return Interface(files=[(f, expand(f)) for f in files], names=list(names), uses=uses,
                     used_by=[(p, expand(p), holds) for p, holds in used])


def interface_paths(face):
    """Every path an Interface's `files` give, {host} entries expanded, in order."""
    return tuple(p for _entry, paths in face.files for p in paths)


def role_modes(kit):
    """{role name: mode} of every role file under `<kit>/content/roles` that names a mode (cached
    per `kit`); {} when the folder is missing. A file that does not parse is left out."""
    return {name: r.mode for name, r in _roles(kit).items() if r.mode in MODES}


def roster(kit):
    """The RosterEntry of every role file under `<kit>/content/roles`, by name (cached per `kit`);
    () when the folder is missing. A file that does not parse is left out (render_content's check
    names it)."""
    return tuple(RosterEntry(r.name, r.mode, r.tier, r.group, r.run) for _, r in sorted(_roles(kit).items()))


def _roles(kit):
    """{role name: Role} of every role file under `kit` that parses (cached)."""
    key = os.path.normcase(os.path.abspath(kit))
    if key in _ROLES:
        return _ROLES[key]
    folder = _join(kit, ROLES_REL)
    out = {}
    try:
        names = sorted(os.listdir(folder))
    except OSError:
        names = []
    for n in names:
        if not n.endswith('.md'):
            continue
        try:
            with open(os.path.join(folder, n), 'rb') as f:
                role = parse_role(f.read(), '%s/%s' % (ROLES_REL, n))
        except (OSError, ContentError):
            continue
        if role.name == n[:-3]:
            out[role.name] = role
    _ROLES[key] = out
    return out


def role_mode(name, kit):
    """The mode role `name` (or the role an old name in ALIASES became) has in its role file under
    `kit`, or None."""
    if not isinstance(name, str):
        return None
    return role_modes(kit).get(ALIASES.get(name, name))


def role_writes(name, kit):
    """The `writes` paths of role `name` (an old name read as its new one) under `kit`: () when
    it names none or has no readable file."""
    if not isinstance(name, str):
        return ()
    role = _roles(kit).get(ALIASES.get(name, name))
    return role.writes if role else ()


def role_lists(name, capability, kit):
    """True when role `name` (an old name read as its new one) lists `capability` in its role file
    under `kit`, or is `capabilities: all`; False when it has no readable file."""
    if not isinstance(name, str):
        return False
    role = _roles(kit).get(ALIASES.get(name, name))
    return bool(role) and (role.all_tools or capability in role.capabilities)


def role_model(name, tiers, role_models, kit):
    """The model a host runs role `name` on (Role.model_for: its entry in `role_models`, the host's
    role -> model map, else `tiers`, its tier -> model map, at the role's tier), from the role file
    under `kit`; None when it has no readable file."""
    role = _roles(kit).get(ALIASES.get(name, name))
    return role.model_for(tiers, role_models) if role else None


def load(root):
    """The Content under `<root>/content`; ContentError when a file is not of its shape."""
    layout = _layout(root)
    return Content(roles=load_roles(root), skills=load_skills(root, layout), packs=layout[1])


def render(root, renderers, content=None, tiers=None):
    """{repo-relative posix path: bytes} of every file the renderers write: render(content), the
    manifests(kit, content) of a renderer with them, and the vendored(root) copies of kit files a
    renderer's plugin ships (read from `root`, so a copy that drifts from its source is drift); two
    renderers writing one path is a ContentError. With `tiers` ({host: (tier -> model, role -> model)}), also
    `<root>/docs/ROSTER.md` with its tables rendered (kitlib.content.rosterdoc)."""
    content = load(root) if content is None else content
    out = {}
    if tiers is not None:
        out[ROSTER_REL] = _roster_doc(root, content, tiers)
    kit = None
    for r in renderers:
        files = dict(r.render(content))
        if hasattr(r, 'manifests'):
            kit = load_kit(root) if kit is None else kit
            files.update(r.manifests(kit, content))
        if hasattr(r, 'vendored'):                  # kit files the host's plugin ships a copy of
            files.update(r.vendored(root))
        for path, data in files.items():
            if path in out:
                raise ContentError('%s: written by two hosts' % path)
            out[path] = data
    return out


def _roster_doc(root, content, tiers):
    from kitlib.content import rosterdoc        # only a render reads it, never the guard's path
    try:
        with open(_join(root, ROSTER_REL), 'rb') as f:
            text = f.read().decode('utf-8')
    except (OSError, UnicodeDecodeError) as e:
        raise ContentError('%s cannot be read: %s' % (ROSTER_REL, e)) from None
    return rosterdoc.render(text, content, tiers, ROSTER_REL).encode('utf-8')


def _owned_files(root, renderers):
    """Every file in a folder a renderer owns, or in one it retired (`retired()`, when it has it:
    a folder it no longer writes, so whatever is left there is stale)."""
    out = set()
    for r in renderers:
        for rel in tuple(r.owned()) + tuple(r.retired() if hasattr(r, 'retired') else ()):
            folder = _join(root, rel)
            if os.path.isdir(folder):
                out.update('%s/%s' % (rel, f) for f in _files_under(folder))
    return out


def _read(path):
    try:
        with open(path, 'rb') as f:
            return f.read()
    except FileNotFoundError:
        return None


def diff(root, renderers, content=None, tiers=None):
    """(changed, stale): the rendered {path: bytes} that differ from or are missing on disk, and
    the sorted paths in an owned folder that no renderer writes."""
    want = render(root, renderers, content, tiers)
    changed = {p: d for p, d in want.items() if _read(_join(root, p)) != d}
    stale = sorted(_owned_files(root, renderers) - set(want))
    return changed, stale


def drift(root, renderers, content=None, tiers=None):
    """Every way the committed files differ from the renderers', as lines; [] when they agree."""
    changed, stale = diff(root, renderers, content, tiers)
    out = []
    for p in sorted(changed):
        out.append('%s: %s' % ('missing' if _read(_join(root, p)) is None else 'differs', p))
    out.extend('stale: %s' % p for p in stale)
    return out


def write(root, renderers, content=None, tiers=None):
    """Write every differing or missing rendered file and remove every stale one, then each folder
    above a removed file that is left empty (a retired folder goes, as git removes it); the paths
    touched, sorted. A root in an installed plugin export (the root or a folder above it holds
    EXPORT_MARKER) is a ContentError: nothing is written there."""
    here = os.path.abspath(root)
    while True:
        if os.path.isfile(os.path.join(here, EXPORT_MARKER)):
            raise ContentError('%s is in an installed plugin export (%s in %s); not written: render '
                               'into a kit checkout with -C <checkout>' % (root, EXPORT_MARKER, here))
        up = os.path.dirname(here)
        if up == here:
            break
        here = up
    changed, stale = diff(root, renderers, content, tiers)
    for p, data in changed.items():
        path = _join(root, p)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'wb') as f:
            f.write(data)
    for p in stale:
        os.remove(_join(root, p))
    for p in stale:
        parts = p.split('/')[:-1]
        while parts:
            try:
                os.rmdir(_join(root, '/'.join(parts)))     # only an empty folder
            except OSError:
                break
            parts.pop()
    return sorted(set(changed) | set(stale))
