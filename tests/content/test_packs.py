"""Content packs (docs/content.md "Packs"): content/packs.json and the pack skill folders
(content/packs/<pack>/skills/) read by kitlib.content (skill_layout, skill_of, skill_folders,
load_packs, load), and the pack's interface (docs/content.md "The pack's interface"): every link
between a pack and the kit core is named in content/packs/<pack>/interface.json, and none is stale."""
import ast
import json
import os
import re
import shutil
import tempfile
import unittest
import warnings

from kitlib import content
from kitlib.host import registry
from kitlib.host.content import ContentError
from kitlib.content import generated
from kitlib.machinepaths import tree_files

KIT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
ART = content.PACK_SKILLS_REL % 'creative' + '/art'
INTERFACE = content.INTERFACE                       # content/packs/<pack>/interface.json
PY = ('.py', '.pyw')
# Code, for the skill-name rule; every other text file (.md, .json, .toml, .yml, ...) is scanned for
# the interface's names and pack skill folder cites only.
CODE = PY + ('.ps1', '.sh', '.cmd', '.js')
HOOKS = 'githooks/'                                 # its extensionless files are shell scripts: code too
HOST = content.HOST                                 # in an interface path: each host hosts.json names
SCRIPT_TOPS = ('boot/', 'tools/', 'mcp/', 'githooks/', 'optional/')     # where core scripts live
NOT_SCANNED = ('docs/', 'tests/')
SKILL_CITE = re.compile(r'\bskill `?([a-z0-9][a-z0-9-]*)`?')


def _text(root, rel):
    """`rel`'s text, or None for a file that is gone or is not UTF-8."""
    try:
        with open(os.path.join(root, *rel.split('/')), 'rb') as f:
            return f.read().decode('utf-8')
    except (OSError, UnicodeDecodeError):
        return None


def _folder(rel):
    return rel.rsplit('/', 1)[0] if '/' in rel else ''


def _base(rel):
    return rel.rsplit('/', 1)[-1]


def is_code(rel):
    """`rel` is code for the skill-name rule: a CODE extension, or an extensionless githooks script."""
    return rel.endswith(CODE) or (rel.startswith(HOOKS) and '.' not in _base(rel))


def imports(rel, text):
    """The dotted names the Python file `rel` imports: `import a.b` is a.b, `from X import y` is
    X.y, a relative import resolved in `rel`'s folder. [] for a file that does not parse."""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter('ignore')
            tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return []
    here = _folder(rel).split('/') if _folder(rel) else []
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            out += [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            base = node.module.split('.') if node.module else []
            if node.level:
                base = here[:max(len(here) - node.level + 1, 0)] + base
            names = [a.name for a in node.names if a.name != '*']
            out += ['.'.join(base + [n]) for n in names] if names else ['.'.join(base)]
    return out


def within(name, module):
    """`name` is `module` or inside it, on a dotted boundary."""
    return name == module or name.startswith(module + '.')


def covered(name, entry):
    """A uses.imports `entry` covers `name` on a dotted boundary; a one-part entry (`kitlib`) covers
    only itself."""
    return name == entry or ('.' in entry and name.startswith(entry + '.'))


def links(root, paths):
    """The links between each pack with an interface file and the kit core that its interface does
    not name, and the interface entries gone stale, as `<check>: <file>: <what>` lines. `paths` is
    the checkout's file list (kit-relative, posix); `root` is only where their text is read, so
    nothing outside `paths` is ever read."""
    paths = sorted(set(paths))
    have = set(paths)
    layout = [p for p in paths if p.startswith((content.SKILLS_REL + '/', content.PACKS_DIR_REL + '/'))]
    data = _text(root, content.PACKS_REL) if content.PACKS_REL in have else None
    core_skills, packs = content.skill_layout(layout, data.encode('utf-8') if data is not None else None)
    # The host names, for an entry's {host}: hosts.json's keys (no host name is written under content/).
    hosts = content.host_names(_text(root, content.HOSTS_REL) if content.HOSTS_REL in have else None)
    out = []
    for pack in packs:
        rel = content.interface_rel(pack.name)
        if rel in have:
            out += _pack_links(root, paths, have, pack, content.parse_interface(_text(root, rel), hosts, rel),
                               core_skills)
    return out


def _pack_links(root, paths, have, pack, face, core_skills):
    home = '%s/%s/' % (content.PACKS_DIR_REL, pack.name)
    names, uses = face.names, face.uses
    files = list(content.interface_paths(face))
    # used_by: each path (a {host} entry: each host's path in the checkout) and its holds
    groups = [(entry, [p for p in group if HOST not in entry or p in have], holds)
              for entry, group, holds in face.used_by]
    used_by = {p: holds for _, group, holds in groups for p in group}

    def in_pack(rel):
        return rel.startswith(home) or any(rel == f or (f.endswith('/') and rel.startswith(f)) for f in files)

    packages = {_folder(p) for p in paths if _base(p) == '__init__.py'}

    def script(rel):        # a non-package script: never an __init__.py, never in a package folder
        return rel.endswith(PY) and _base(rel) != '__init__.py' and _folder(rel) not in packages

    def dotted(rel):
        parts = os.path.splitext(rel)[0].split('/')
        return '.'.join(parts[:-1] if parts[-1] == '__init__' else parts)

    pack_paths = [p for p in paths if in_pack(p)]
    core_paths = [p for p in paths if not in_pack(p)]
    pack_modules = {dotted(p) for p in pack_paths if p.endswith(PY) and _folder(p) in packages}
    pack_stems = {os.path.splitext(_base(p))[0] for p in pack_paths if script(p)}
    core_scripts = {_base(p) for p in core_paths if script(p) and p.startswith(SCRIPT_TOPS)}
    core_stems = {os.path.splitext(s)[0] for s in core_scripts}

    def into_pack(name):
        return any(within(name, m) for m in pack_modules) or name.split('.')[0] in pack_stems

    # An import into the pack spells a pack package's own last part or a pack script's stem, so a core
    # file holding none of them is not parsed (parsing every core file costs seconds).
    roots = {m for m in pack_modules if not any(r != m and within(m, r) for r in pack_modules)}
    marks = {r.split('.')[-1] for r in roots} | pack_stems
    out = []
    # Core to pack, imports: none, tests included.
    for p in core_paths:
        text = _text(root, p) if p.endswith(PY) else None
        if text and any(m in text for m in marks):
            out += ['core-import: %s: %s' % (p, n) for n in imports(p, text) if into_pack(n)]
    # Core to pack, text: only the used_by files.
    alt = '|'.join(re.escape(s) for s in pack.skills) or r'(?!)'
    cite, named = re.compile(r'(?<![\w-])(%s)/' % alt), re.compile(r'(?<![\w-])(%s)(?![\w-])' % alt)
    texts, named_by = {}, set()
    for p in core_paths:
        if p.startswith(NOT_SCANNED) or ('/' not in p and p.endswith('.md')) or generated.source(root, p):
            continue
        text = _text(root, p)
        if text is None:
            continue
        texts[p] = text
        hits = [t for t in names if t in text] + [m.group(0) for m in cite.finditer(text)]
        if is_code(p):
            hits += [m.group(0) for m in named.finditer(text)]
        if hits and p not in used_by:
            out.append('core-text: %s: %s' % (p, ', '.join(sorted(set(hits)))))
        if hits:
            named_by.add(p)
    # Pack to core: imports, scripts by name, core skills cited.
    seen = {'imports': set(), 'scripts': set(), 'skills': set()}
    script_name = re.compile(r'(?<![\w.-])(%s)(?!\w)' % '|'.join(re.escape(s) for s in sorted(core_scripts))
                             if core_scripts else r'(?!)')
    for p in pack_paths:
        text = _text(root, p)
        if text is None or _base(p) == INTERFACE:
            continue
        if p.endswith(PY):
            for n in imports(p, text):
                if n.split('.')[0] not in ('kitlib', 'tests') + tuple(core_stems) or into_pack(n):
                    continue
                hit = [e for e in uses['imports'] if covered(n, e)]
                seen['imports'].update(hit)
                if not hit:
                    out.append('pack-import: %s: %s' % (p, n))
        if is_code(p) or p.startswith(home):
            for m in script_name.finditer(text):
                seen['scripts'].add(m.group(1))
                if m.group(1) not in uses['scripts']:
                    out.append('pack-script: %s: %s' % (p, m.group(1)))
        if p.startswith(home):
            for m in SKILL_CITE.finditer(text):
                if m.group(1) in core_skills:
                    seen['skills'].add(m.group(1))
                    if m.group(1) not in uses['skills']:
                        out.append('pack-skill: %s: %s' % (p, m.group(1)))
    # Stale: the interface only shrinks by hand, never rots.
    # A {host} entry: each host's path in the checkout is judged, and one with none is stale.
    for entry, group, holds in groups:
        if not group:
            out.append('stale: used_by %s matches no host\'s file' % entry)
        for p in group:
            lack = [h for h in holds or () if h not in texts.get(p, '')]
            if lack:
                out.append('stale: used_by %s lacks %s' % (p, ', '.join(lack)))
            elif holds is None and p not in named_by:
                out.append('stale: used_by %s holds none of the pack names' % p)
    for kind in ('imports', 'scripts', 'skills'):
        out += ['stale: uses.%s %s is used by no pack file' % (kind, e) for e in uses[kind] if e not in seen[kind]]
    def present(f):
        return f in have or (f.endswith('/') and any(p.startswith(f) for p in paths))

    # A {host} entry is the pack's on the hosts that have it: stale only when no host has it.
    out += ['stale: files %s is not in the checkout' % e for e, group in face.files if not any(map(present, group))]
    plugin = registry.PACK_PLUGINS.get(pack.name)
    out += ['stale: names %s is in no pack path' % t for t in names
            if t != plugin and t not in home and not any(t in f for f in files)]
    return out


class Tree(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix='kit-packs-')
        self.addCleanup(shutil.rmtree, self.root, True)
        self.write('content/skills/core-a/SKILL.md', 'x\n')
        self.write(ART + '/SKILL.md', 'x\n')

    def write(self, rel, text):
        path = os.path.join(self.root, *rel.split('/'))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w', encoding='utf-8', newline='\n') as f:
            f.write(text if isinstance(text, str) else json.dumps(text))


class Layout(unittest.TestCase):
    """skill_layout: the one check, over kit-relative paths and packs.json's bytes."""
    PATHS = ['content/skills/core-a/SKILL.md', 'content/skills/core-a/more.md', 'content/skills/README.md',
             ART + '/SKILL.md', ART + '/refs/loop.md']

    def test_the_folders_give_the_core_skills_and_each_packs_skills(self):
        core, packs = content.skill_layout(self.PATHS, b'{"zeta": {}, "creative": {"mcp": ["blender"]}}')
        self.assertEqual(core, ('core-a',))
        self.assertEqual([(p.name, p.skills, p.mcp) for p in packs],
                         [('creative', ('art',), ('blender',)), ('zeta', (), ())])

    def test_no_packs_file_and_no_pack_folder_is_no_packs(self):
        self.assertEqual(content.skill_layout(self.PATHS[:3], None), (('core-a',), ()))

    def test_the_layout_refusals(self):
        data = b'{"creative": {}}'
        for label, paths, packs_data in (
                ('a pack folder packs.json does not name', self.PATHS, b'{"other": {}}'),
                ('a pack folder with no packs.json', self.PATHS, None),
                ('a skill in two folders', self.PATHS + ['content/skills/art/SKILL.md'], data),
                ('a pack skill folder with no SKILL.md', self.PATHS + [ART + '-b/notes.md'], data),
                ('a core skill folder with no SKILL.md', self.PATHS + ['content/skills/core-b/x.md'], data),
                ('the old skills key', self.PATHS, b'{"creative": {"skills": ["art"]}}')):
            with self.subTest(label):
                with self.assertRaises(ContentError):
                    content.skill_layout(paths, packs_data)

    def test_a_bad_packs_file_refuses(self):
        for label, data in (
                ('unknown key', {'creative': {'roles': []}}),
                ('server in two packs', {'a': {'mcp': ['blender']}, 'b': {'mcp': ['blender']}}),
                ('not a list', {'creative': {'mcp': 'blender'}}),
                ('not an object', ['creative']),
                ('bad pack name', {'Creative': {}})):
            with self.subTest(label):
                with self.assertRaises(ContentError):
                    content.parse_packs(json.dumps(data).encode('utf-8'))

    def test_skill_of_names_the_folder_a_path_is_in(self):
        for rel, want in (('content/skills/core-a/SKILL.md', ('core-a', None)),
                          ('content/skills/core-a/refs/x.md', ('core-a', None)),
                          (ART + '/SKILL.md', ('art', 'creative')),
                          ('content/skills/README.md', None),
                          ('content/packs/creative/notes.md', None),
                          ('content/packs/creative/skills/README.md', None),
                          ('content/packs.json', None),
                          ('content/roles/worker.md', None)):
            with self.subTest(rel):
                self.assertEqual(content.skill_of(rel), want)


class Load(Tree):

    def test_a_tree_with_no_packs_file_and_no_pack_folder_has_no_packs(self):
        shutil.rmtree(os.path.join(self.root, 'content', 'packs'))
        self.assertEqual(content.load_packs(self.root), ())

    def test_load_reads_each_skill_from_its_folder(self):
        self.write(content.PACKS_REL, {'creative': {'mcp': ['blender']}})
        self.write(ART + '/refs/loop.md', 'loop\n')
        self.assertEqual(content.load_packs(self.root)[0].skills, ('art',))
        self.assertEqual(content.skill_folders(self.root),
                         (('content/skills', None), (content.PACK_SKILLS_REL % 'creative', 'creative')))
        skills = {s.name: dict(s.files) for s in content.load_skills(self.root)}
        self.assertEqual(skills, {'core-a': {'SKILL.md': b'x\n'},
                                  'art': {'SKILL.md': b'x\n', 'refs/loop.md': b'loop\n'}})

    def test_load_refuses_a_skill_in_two_folders(self):
        self.write(content.PACKS_REL, {'creative': {}})
        self.write('content/skills/art/SKILL.md', 'x\n')
        with self.assertRaises(ContentError):
            content.load_packs(self.root)

    def test_load_reads_the_real_packs_against_the_real_skills(self):
        c = content.load(KIT_ROOT)
        self.assertEqual([p.name for p in c.packs], ['creative'])
        self.assertTrue(c.packs[0].skills)
        self.assertEqual(content.skill_folders_of(c), tuple(f for f, _ in content.skill_folders(KIT_ROOT)))


class Reader(unittest.TestCase):
    """kitlib.content.parse_interface: the one reader of an interface file, {host} expanded."""

    def test_each_host_entry_is_one_path_per_host_and_holds_are_kept(self):
        face = content.parse_interface(json.dumps({
            'files': ['mcp/x.py', 'hosts/{host}/shell/x.py'], 'names': ['x'], 'uses': {'imports': []},
            'used_by': [{'path': 'hosts/{host}/a.py', 'why': 'w', 'holds': ["'x'"]}, {'path': 'b.py', 'why': 'w'}]}),
            content.host_names(b'{"beta": {}, "alpha": {}}'))
        self.assertEqual(face.files, [('mcp/x.py', ('mcp/x.py',)),
                                      ('hosts/{host}/shell/x.py', ('hosts/alpha/shell/x.py', 'hosts/beta/shell/x.py'))])
        self.assertEqual(content.interface_paths(face), ('mcp/x.py', 'hosts/alpha/shell/x.py', 'hosts/beta/shell/x.py'))
        self.assertEqual(face.used_by, [('hosts/{host}/a.py', ('hosts/alpha/a.py', 'hosts/beta/a.py'), ["'x'"]),
                                        ('b.py', ('b.py',), None)])
        self.assertEqual(content.parse_interface(json.dumps({'files': ['hosts/{host}/x'], 'names': [], 'uses': {},
                                                             'used_by': []}), []).files, [('hosts/{host}/x', ())])

    def test_a_file_not_of_the_shape_refuses_naming_it(self):
        for data in ('{', '[]', '{"files": []}', '{"files": [1], "names": [], "uses": {}, "used_by": []}'):
            with self.subTest(data):
                with self.assertRaises(ContentError) as cm:
                    content.parse_interface(data, [], 'content/packs/x/interface.json')
                self.assertIn('content/packs/x/interface.json', str(cm.exception))


class RealTree(unittest.TestCase):

    def test_every_link_of_the_real_tree_is_in_its_interface(self):
        self.assertEqual(links(KIT_ROOT, tree_files(KIT_ROOT)), [])


class Interface(Tree):
    """links() over a planted tree: a pack `creative` whose interface names one core use of each
    kind, and the one core file that names it. Only the paths add() lists are scanned."""
    FACE = {'files': ['kitlib/artmcp/', 'optional/art/', 'hosts/{host}/shell/art_server.py'],
            'names': ['artmcp', 'optional/art', 'pm-kit-creative'],
            'uses': {'imports': ['kitlib', 'kitlib.proc'], 'scripts': ['machine_lock.py'], 'skills': ['core-a']},
            'used_by': [{'path': 'kitlib/host/registry.py', 'why': 'the plugin id'},
                        {'path': 'kitlib/guard/policy.py', 'why': 'the write tools',
                         'holds': ["'art_exec'", "'art_draw'"]},
                        {'path': 'hosts/{host}/adapter.py', 'why': 'renders the servers'}]}

    def setUp(self):
        super().setUp()
        self.paths = []
        self.add(content.PACKS_REL, {'creative': {}})
        self.add('content/skills/core-a/SKILL.md', 'x\n')
        self.add('content/skills/core-b/SKILL.md', 'x\n')
        self.add(ART + '/SKILL.md', 'Run it under tools/machine_lock.py. Commit (skill core-a).\n')
        self.add('content/packs/creative/' + INTERFACE, self.FACE)
        self.add('kitlib/__init__.py', '')
        self.add('kitlib/proc/__init__.py', '')
        self.add('kitlib/host/__init__.py', '')
        self.add('kitlib/host/registry.py', "PLUGINS = {'creative': 'pm-kit-creative'}\n")
        self.add('kitlib/guard/policy.py', "WRITES = ('art_exec', 'art_draw')\n")
        # Two hosts: each adapter names the pack; only alpha ships the art server.
        self.add('hosts.json', {'alpha': {}, 'beta': {}})
        self.add('hosts/alpha/adapter.py', "SERVER = 'artmcp'\n")
        self.add('hosts/beta/adapter.py', "SERVER = 'artmcp'\n")
        self.add('hosts/alpha/shell/art_server.py', '')
        self.add('kitlib/artmcp/__init__.py', 'import kitlib.proc.tcp\nfrom kitlib.proc import spawn\n')
        self.add('optional/art/art_gen.py', 'import kitlib\n# books tools/machine_lock.py; writes mcp/__init__.py\n')
        self.add('tools/machine_lock.py', '')
        self.add('tools/gate.py', '')
        self.add('mcp/__init__.py', '')

    def add(self, rel, text):
        self.write(rel, text)
        self.paths.append(rel)

    def face(self, **change):
        face = json.loads(json.dumps(self.FACE))
        for key, value in change.items():
            if key in face['uses']:
                face['uses'][key] = value
            else:
                face[key] = value
        self.write('content/packs/creative/' + INTERFACE, face)

    def found(self):
        return links(self.root, self.paths)

    def one(self, check, what, also=None):
        """One `check` line naming `what`, and no other line but `also`'s check (a core import of a
        pack module names the pack in its text too)."""
        got = self.found()
        mine = [g for g in got if g.startswith(check + ':')]
        self.assertEqual(len(mine), 1, got)
        self.assertIn(what, mine[0])
        self.assertEqual([g for g in got if g not in mine and not (also and g.startswith(also + ':'))], [], got)

    def test_the_planted_tree_is_clean(self):
        self.assertEqual(self.found(), [])

    def test_a_core_import_of_a_pack_module_fails(self):
        for i, text in enumerate(('from kitlib.artmcp import server\n', 'from kitlib import artmcp\n',
                                  'import kitlib.artmcp.wire as w\n')):
            with self.subTest(text=text):
                self.paths = [p for p in self.paths if not p.startswith('kitlib/core')]
                self.add('kitlib/core%d.py' % i, text)
                self.one('core-import', 'kitlib.artmcp', also='core-text')

    def test_a_core_import_of_a_pack_script_fails_even_from_a_test(self):
        self.add('tests/test_art.py', 'import art_gen\n')
        self.one('core-import', 'art_gen')

    def test_core_text_naming_the_pack_outside_used_by_fails(self):
        for rel, text in (('reserve_ui.pyw', "PACK = 'artmcp'\n"),
                          ('templates/ci.yml', 'run: python optional/art/art_gen.py\n'),
                          ('content/skills/core-a/more.md', 'Read art/notes.md for the loop.\n'),
                          ('kitlib/tool.py', "SKILL = 'art'\n"),
                          ('githooks/pre-push', '#!/bin/sh\nskip="art"\n')):
            with self.subTest(rel=rel):
                self.paths = [p for p in self.paths if p not in ('reserve_ui.pyw', 'templates/ci.yml',
                                                                 'content/skills/core-a/more.md', 'kitlib/tool.py',
                                                                 'githooks/pre-push')]
                self.add(rel, text)
                self.one('core-text', rel)

    def test_docs_tests_root_markdown_and_a_skill_name_in_prose_are_not_links(self):
        self.add('README.md', 'The artmcp server.\n')
        self.add('docs/art.md', 'optional/art/art_gen.py\n')
        self.add('tests/test_x.py', "PATH = 'optional/art/art_gen.py'\n")
        self.add('content/roles/analyst.md', 'Load skill art.\n')
        self.add('kitlib/lock/kinds.json', '{"render": {}}\n')
        self.assertEqual(self.found(), [])

    def test_a_pack_import_outside_uses_fails_on_dotted_boundaries(self):
        for text, name in (('import kitlib.foo\n', 'kitlib.foo'), ('from kitlib import foo\n', 'kitlib.foo'),
                           ('import kitlib.process\n', 'kitlib.process'),
                           ('from tests import gitfixture\n', 'tests.gitfixture')):
            with self.subTest(text=text):
                self.write('optional/art/art_gen.py', 'import kitlib\n# tools/machine_lock.py\n' + text)
                self.one('pack-import', name)

    def test_a_pack_cite_of_a_core_script_or_skill_outside_uses_fails(self):
        self.write(ART + '/SKILL.md', 'Run it under tools/machine_lock.py. Commit (skill core-a).\n'
                                      'Gate it with tools/gate.py.\n')
        self.one('pack-script', 'gate.py')
        self.write(ART + '/SKILL.md', 'Run it under tools/machine_lock.py. Commit (skill core-a), '
                                      'review (skill core-b).\n')
        self.one('pack-skill', 'core-b')

    def test_each_stale_entry_fails(self):
        for label, change, what in (
                ('used_by with no holds', {'used_by': self.FACE['used_by'] + [{'path': 'tools/gate.py', 'why': 'x'}]},
                 'used_by tools/gate.py'),
                ('a uses entry nothing imports', {'imports': ['kitlib', 'kitlib.proc', 'tests']}, 'uses.imports tests'),
                ('a script nothing names', {'scripts': ['machine_lock.py', 'gate.py']}, 'uses.scripts gate.py'),
                ('a skill nothing cites', {'skills': ['core-a', 'core-b']}, 'uses.skills core-b'),
                ('a files path gone', {'files': self.FACE['files'] + ['kitlib/gone.py']}, 'files kitlib/gone.py'),
                ('a name in no pack path', {'names': self.FACE['names'] + ['nowhere']}, 'names nowhere')):
            with self.subTest(label):
                self.face(**change)
                self.one('stale', what)

    def test_a_host_entry_stands_for_each_hosts_path(self):
        # A third host's adapter that names the pack is covered by the one {host} entry.
        self.add('hosts.json', {'alpha': {}, 'beta': {}, 'gamma': {}})
        self.add('hosts/gamma/adapter.py', "SERVER = 'artmcp'\n")
        self.assertEqual(self.found(), [])
        # Without the entry, each host's adapter is a core-text link of its own.
        self.face(used_by=self.FACE['used_by'][:2])
        self.assertEqual(sorted(g.split(': ')[1] for g in self.found()),
                         ['hosts/alpha/adapter.py', 'hosts/beta/adapter.py', 'hosts/gamma/adapter.py'])

    def test_a_host_entry_goes_stale_per_host(self):
        self.write('hosts/beta/adapter.py', 'SERVER = None\n')
        self.one('stale', 'used_by hosts/beta/adapter.py holds none')
        self.write('hosts/beta/adapter.py', "SERVER = 'artmcp'\n")
        for label, change, what in (
                ('a used_by entry no host has', {'used_by': self.FACE['used_by'] + [
                    {'path': 'hosts/{host}/gone.py', 'why': 'x'}]}, "used_by hosts/{host}/gone.py matches no host"),
                ('a files entry no host has', {'files': self.FACE['files'] + ['hosts/{host}/gone/']},
                 'files hosts/{host}/gone/')):
            with self.subTest(label):
                self.face(**change)
                self.one('stale', what)

    def test_a_host_entry_is_a_pack_file_on_each_host_that_has_it(self):
        self.write('hosts/alpha/shell/art_server.py', 'import kitlib.foo\n')
        self.one('pack-import', 'hosts/alpha/shell/art_server.py: kitlib.foo')
        self.write('hosts/alpha/shell/art_server.py', '')
        self.add('tools/use_art.py', 'import art_server\n')
        self.one('core-import', 'art_server')

    def test_a_holds_entry_is_stale_when_any_one_string_is_missing(self):
        self.write('kitlib/guard/policy.py', "WRITES = ('art_exec',)\n")
        self.one('stale', "'art_draw'")

    def test_a_file_outside_the_path_list_is_never_read(self):
        self.write('.claude/worktrees/other/kitlib/core.py', 'from kitlib import artmcp\n')
        self.write('kitlib/unlisted.py', "PACK = 'artmcp'\n")
        self.assertEqual(self.found(), [])


if __name__ == '__main__':
    unittest.main()
