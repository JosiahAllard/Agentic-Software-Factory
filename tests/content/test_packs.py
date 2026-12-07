"""Content packs (docs/content.md "Packs"): content/packs.json read by kitlib.content (parse_packs,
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
        if skill in names:
            continue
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
        for skill in ('core-a', 'art'):
            self.write('content/skills/%s/SKILL.md' % skill, 'x\n')

    def write(self, rel, text):
        path = os.path.join(self.root, *rel.split('/'))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w', encoding='utf-8') as f:
            f.write(text if isinstance(text, str) else json.dumps(text))


class Load(Tree):

    def test_a_tree_with_no_packs_file_has_no_packs(self):
        self.assertEqual(content.load_packs(self.root), ())

    def test_packs_are_read_sorted_with_their_skills_and_servers(self):
        self.write(content.PACKS_REL, {'zeta': {'skills': []}, 'creative': {'skills': ['art'], 'mcp': ['blender']}})
        packs = content.load_packs(self.root, {'core-a', 'art'})
        self.assertEqual([(p.name, p.skills, p.mcp) for p in packs],
                         [('creative', ('art',), ('blender',)), ('zeta', (), ())])

    def test_a_bad_packs_file_refuses(self):
        for label, data in (
                ('missing skill', {'creative': {'skills': ['nope']}}),
                ('unknown key', {'creative': {'skills': ['art'], 'roles': []}}),
                ('skill in two packs', {'a': {'skills': ['art']}, 'b': {'skills': ['art']}}),
                ('server in two packs', {'a': {'mcp': ['blender']}, 'b': {'mcp': ['blender']}}),
                ('not a list', {'creative': {'skills': 'art'}}),
                ('not an object', ['creative']),
                ('bad pack name', {'Creative': {}})):
            with self.subTest(label):
                self.write(content.PACKS_REL, data)
                with self.assertRaises(ContentError):
                    content.load_packs(self.root, {'core-a', 'art'})

    def test_load_reads_the_real_packs_against_the_real_skills(self):
        packs = content.load(KIT_ROOT).packs
        self.assertEqual([p.name for p in packs], ['creative'])


class CoreIndependence(Tree):

    def test_the_kit_core_cites_no_pack_file(self):
        self.assertEqual(core_cites(KIT_ROOT), [])

    def test_the_scan_finds_a_planted_cite(self):
        self.write(content.PACKS_REL, {'creative': {'skills': ['art']}})
        self.write('content/skills/core-a/SKILL.md', 'Load skill `art` first.\n')     # a name: no cite
        self.write('content/skills/art/notes.md', 'x\n')
        self.assertEqual(core_cites(self.root), [])
        self.write('content/skills/core-a/more.md', 'Read art/notes.md for the loop.\n')
        self.write('kitlib/tool.py', "SKILL = 'art'\n")
        self.assertEqual(sorted(core_cites(self.root)),
                         [('content/skills/core-a/more.md', 'art'), ('kitlib/tool.py', 'art')])


if __name__ == '__main__':
    unittest.main()
