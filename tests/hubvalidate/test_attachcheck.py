"""kitlib.hubvalidate.attachcheck: what a hub attachment may be, its type by name and by
signature, its size, its name, and the local paths a text names (docs/hub-records.md
"Attachments")."""
import unittest

from kitlib.hubvalidate import attachcheck as ac

PNG = b'\x89PNG\r\n\x1a\n' + b'\x00' * 8


class KindTest(unittest.TestCase):
    def test_each_taken_type_has_its_kind_and_blob_extension(self):
        for name, kind, ext in (('a.png', 'image', 'png'), ('A.JPEG', 'image', 'jpg'),
                                ('a.jpg', 'image', 'jpg'), ('a.gif', 'image', 'gif'),
                                ('a.webp', 'image', 'webp'), ('a.pdf', 'pdf', 'pdf'),
                                ('a.log', 'text', 'txt'), ('a.diff', 'text', 'txt'),
                                ('a.yml', 'text', 'txt')):
            with self.subTest(name=name):
                self.assertEqual((ac.kind(name), ac.blob_ext(name)), (kind, ext))
                self.assertIn(ac.blob_ext(name), ac.TYPES)
                self.assertTrue(ac.BLOB_ID.match('0' * 64 + '.' + ac.blob_ext(name)))

    def test_an_svg_and_an_unknown_type_have_none(self):
        for name in ('a.svg', 'a.html', 'a.exe', 'png', None):
            with self.subTest(name=name):
                self.assertEqual((ac.kind(name), ac.blob_ext(name)), (None, None))
        self.assertIsNone(ac.BLOB_ID.match('0' * 64 + '.svg'))
        self.assertIsNone(ac.BLOB_ID.match('0' * 64 + '.png\n'))     # a trailing newline is no id


class NameTest(unittest.TestCase):
    def test_a_plain_base_name_of_a_taken_type_passes(self):
        for name in ('shot.png', 'my log 2.txt', 'x' * (ac.MAX_NAME - 4) + '.pdf'):
            self.assertIsNone(ac.name_error(name), name)

    def test_a_bad_name_says_why(self):
        for name in ('', None, 3, 'x' * ac.MAX_NAME + '.png', 'a\nb.png', 'dir/a.png',
                     'dir\\a.png', 'C:a.png', '.hidden.png', 'a.svg'):
            with self.subTest(name=name):
                self.assertIsInstance(ac.name_error(name), str)


class SizeTest(unittest.TestCase):
    def test_each_kind_has_its_cap_and_an_empty_file_is_refused(self):
        for name, cap in (('a.png', 8 << 20), ('a.pdf', 8 << 20), ('a.md', 1 << 20)):
            with self.subTest(name=name):
                self.assertIsNone(ac.size_error(name, cap))
                self.assertIn('at most %d' % cap, ac.size_error(name, cap + 1))
                self.assertIn('empty', ac.size_error(name, 0))
        self.assertEqual(ac.MAX_BYTES, 8 << 20)


class SniffTest(unittest.TestCase):
    def test_a_file_of_its_type_passes_and_another_is_refused(self):
        webp = b'RIFF\x00\x00\x00\x00WEBPVP8 '
        good = {'png': PNG, 'jpg': b'\xff\xd8\xff\xe0', 'gif': b'GIF89a', 'webp': webp,
                'pdf': b'%PDF-1.7', 'txt': 'caf\u00e9\n'.encode('utf-8')}
        for ext, data in good.items():
            with self.subTest(ext=ext):
                self.assertTrue(ac.sniff(ext, data))
                other = good['png' if ext != 'png' else 'gif']
                if ext != 'txt':
                    self.assertFalse(ac.sniff(ext, other))
        self.assertTrue(ac.sniff('gif', b'GIF87a'))
        self.assertFalse(ac.sniff('webp', b'RIFF\x00\x00\x00\x00WAVE'))

    def test_a_text_with_a_nul_or_bad_utf8_is_refused(self):
        for data in (b'a\x00b', b'\xff\xfe', PNG):
            self.assertFalse(ac.sniff('txt', data), data)
        self.assertFalse(ac.sniff('svg', b'<svg/>'))


class LocalPathsTest(unittest.TestCase):
    def test_drive_and_rooted_paths_of_a_taken_type_are_found_once_each(self):
        text = ('see C:\\shots\\a.png, then "D:/logs/run.log". Also (/tmp/x/b.pdf) and '
                'C:\\shots\\a.png again; not C:\\tool.exe or /usr/bin/env')
        self.assertEqual(ac.local_paths(text),
                         ['C:\\shots\\a.png', 'D:/logs/run.log', '/tmp/x/b.pdf'])

    def test_a_url_a_unc_path_and_a_relative_path_name_none(self):
        text = ('https://example.invalid/a.png file:///C:/a.png \\\\host\\share\\a.png '
                '//host/share/a.png docs/a.png a.png / ')
        self.assertEqual(ac.local_paths(text), [])
        self.assertEqual(ac.local_paths(None), [])


if __name__ == '__main__':
    unittest.main()
