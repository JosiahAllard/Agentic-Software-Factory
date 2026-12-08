"""Content packs (docs/content.md "Packs"): content/packs.json and the pack skill folders
(content/packs/<pack>/skills/) read by kitlib.content (skill_layout, skill_of, skill_folders,
load_packs, load), and the core's independence from the packs (the record's Done-when 3): no core
skill file, past the one exempt by name, cites a path into a pack skill's folder, and no tools/ or
kitlib/ source names a pack skill's folder."""
import json
import os
import re
import shutil
import tempfile
import unittest

from kitlib import content
from kitlib.host.content import ContentError

KIT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
# The one core file that speaks for the creative pack: the dispatch skill's creative brief, read only
# when a creative brief is written (it stays with the dispatch skill, where coordinators find it).
EXEMPT = ('content/skills/coordinator-dispatch/creative.md',)
SOURCE_DIRS = ('tools', 'kitlib')
ART = content.PACK_SKILLS_REL % 'creative' + '/art'


def _files(root, top, exts):
    for dirpath, dirs, files in os.walk(os.path.join(root, top)):
        dirs[:] = [d for d in dirs if d != '__pycache__']
        for f in files:
            if f.endswith(exts):
                path = os.path.join(dirpath, f)
                yield os.path.relpath(path, root).replace(os.sep, '/'), path


def core_cites(root):
    """[(file, pack skill)] of each core file under `root` that depends on a pack: a core skill's
    file, past EXEMPT, citing a path into a pack skill's folder (`<skill>/`), or a tools/ or kitlib/
    source naming a pack skill's folder at all."""
    packs = content.load_packs(root)
    names = sorted({s for p in packs for s in p.skills})
    if not names:
        return []
    alt = '|'.join(re.escape(n) for n in names)
    in_folder, named = re.compile(r'(?<![\w-])(%s)/' % alt), re.compile(r'(?<![\w-])(%s)(?![\w-])' % alt)
    out = []
    skills = os.path.join(root, *content.SKILLS_REL.split('/'))
    for skill in sorted(os.listdir(skills)) if os.path.isdir(skills) else ():
        for rel, path in _files(root, '%s/%s' % (content.SKILLS_REL, skill), ('.md', '.json', '.py')):
            if rel in EXEMPT:
                continue
            with open(path, encoding='utf-8') as f:
                out += [(rel, m.group(1)) for m in in_folder.finditer(f.read())]
    for top in SOURCE_DIRS:
        for rel, path in _files(root, top, ('.py', '.json')):
            with open(path, encoding='utf-8') as f:
                out += [(rel, m.group(1)) for m in named.finditer(f.read())]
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


class CoreIndependence(Tree):

    def test_the_kit_core_cites_no_pack_file(self):
        self.assertEqual(core_cites(KIT_ROOT), [])

    def test_the_scan_finds_a_planted_cite(self):
        self.write(content.PACKS_REL, {'creative': {}})
        self.write('content/skills/core-a/SKILL.md', 'Load skill `art` first.\n')     # a name: no cite
        self.write(ART + '/notes.md', 'x\n')
        self.assertEqual(core_cites(self.root), [])
        self.write('content/skills/core-a/more.md', 'Read art/notes.md for the loop.\n')
        self.write('kitlib/tool.py', "SKILL = 'art'\n")
        self.assertEqual(sorted(core_cites(self.root)),
                         [('content/skills/core-a/more.md', 'art'), ('kitlib/tool.py', 'art')])


if __name__ == '__main__':
    unittest.main()
