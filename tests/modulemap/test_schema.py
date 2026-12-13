"""The .kit.json "modules" section (docs/kit-json.md, docs/module-map.md "Configuring")."""
import unittest

from kitlib.config import schema


class ModulesSectionTest(unittest.TestCase):
    def test_the_section_names_the_map_and_the_ceilings(self):
        self.assertEqual(sorted(schema.SECTIONS['modules']), ['ceilings', 'deps', 'map', 'page'])

    def test_deps_names_the_lists_by_path_or_piece_and_refuses_an_unknown_key(self):
        t = schema.section_type('modules')
        for deps in ({'lists': 'a/lists.txt'},
                     {'lists': {'piece': 'p', 'path': 'lists.txt'}, 'test_configs': ['classInitProbe'],
                      'probe': {'script': 'buildSrc/p.gradle.kts', 'plugins': ['x.probe']}}):
            with self.subTest(deps=deps):
                errs = []
                t.check({'deps': deps}, 'modules', errs)
                self.assertEqual(errs, [])
        for bad in ({}, {'lists': '../x'}, {'lists': 'x', 'other_kinds': []}, {'lists': 'x', 'probe': {'script': 'x'}}):
            with self.subTest(bad=bad):
                errs = []
                t.check({'deps': bad}, 'modules', errs)
                self.assertTrue(errs)

    def test_a_file_cannot_repoint_the_module_map(self):
        self.assertNotIn('modules', schema.FILE_OK)


if __name__ == '__main__':
    unittest.main()
