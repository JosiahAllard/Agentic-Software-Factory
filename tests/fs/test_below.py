"""kitlib.fs.below: the regular file a plain path names below a folder, links seen through and
held inside it."""
import os
import tempfile
import unittest

from kitlib.fs import below, rmtree


class FileBelowTest(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix='kit-below-')
        self.addCleanup(rmtree.rmtree_force, self.root, True)
        self.static = os.path.join(self.root, 'site', 'web')
        os.makedirs(os.path.join(self.static, 'sub'))
        self.put('app.js', 'js')
        self.put('sub/x.css', 'css')
        self.put('../outside.js', 'outside')

    def put(self, rel, text):
        with open(os.path.join(self.static, *rel.split('/')), 'w', newline='') as f:
            f.write(text)

    def test_a_plain_path_to_a_regular_file_names_its_real_path(self):
        self.assertEqual(below.file_below(self.static, 'app.js'),
                         os.path.realpath(os.path.join(self.static, 'app.js')))
        self.assertEqual(below.file_below(self.static, 'sub/x.css'),
                         os.path.realpath(os.path.join(self.static, 'sub', 'x.css')))

    def test_the_folder_itself_a_subfolder_and_a_missing_file_name_nothing(self):
        for path in ('sub', 'missing.js', 'sub/missing.css'):
            with self.subTest(path=path):
                self.assertIsNone(below.file_below(self.static, path))

    def test_a_path_that_is_not_plain_names_nothing(self):
        for path in ('', '.', '../outside.js', 'sub/../app.js', '/app.js', 'sub\\x.css',
                     'sub//x.css', 'app.js/', self.static.replace('\\', '/') + '/app.js',
                     'app.js.', 'app.js::$DATA', None):
            with self.subTest(path=path):
                self.assertIsNone(below.file_below(self.static, path))

    def test_no_folder_names_nothing(self):
        for folder in (None, '', os.path.join(self.root, 'absent')):
            with self.subTest(folder=folder):
                self.assertIsNone(below.file_below(folder, 'app.js'))

    # moved from tests/hubsite/test_httpd.py (StaticCase), where httpd.static_file held this check
    def test_a_link_that_leaves_the_folder_names_nothing(self):
        try:
            import _winapi
            _winapi.CreateJunction(os.path.dirname(self.static), os.path.join(self.static, 'out'))
        except (ImportError, AttributeError, OSError) as e:
            self.skipTest('no junction could be made here: %s' % type(e).__name__)
        self.assertTrue(os.path.isfile(os.path.join(self.static, 'out', 'outside.js')))
        self.assertIsNone(below.file_below(self.static, 'out/outside.js'))
        self.assertIsNotNone(below.file_below(self.static, 'out/web/app.js'),
                             'a link that comes back inside the folder is the folder')


if __name__ == '__main__':
    unittest.main()
