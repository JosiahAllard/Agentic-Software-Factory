"""kitlib.fs.names: the Windows device-name test, and the one plain name and path rule."""
import unittest

from kitlib.fs import names


class DeviceNameTest(unittest.TestCase):
    def test_the_list_is_the_merged_strictest_set(self):
        expected = {'con', 'prn', 'aux', 'nul', 'conin$', 'conout$'}
        for stem in ('com', 'lpt'):
            expected |= {stem + d for d in '0123456789\u00b9\u00b2\u00b3'}
        self.assertEqual(names.DEVICES, expected)

    def test_a_stricter_name_is_a_device(self):
        for segment in ('com0', 'LPT0.x', 'CONIN$', 'conout$.txt', 'COM\u00b9', 'lpt\u00b3.a',
                        'con .txt'):
            with self.subTest(segment=segment):
                self.assertTrue(names.device_name(segment))

    def test_a_device_stem_is_a_device_whatever_its_case_or_extension(self):
        for segment in ('con', 'CON', 'con.txt', 'com1.tar.gz', 'Lpt9', 'nul.'):
            with self.subTest(segment=segment):
                self.assertTrue(names.device_name(segment))

    def test_a_name_that_only_starts_like_one_is_not(self):
        for segment in ('console', 'icon.png', 'com10', 'xcon', 'conin', 'com$', 'aux_', 'v1.con'):
            with self.subTest(segment=segment):
                self.assertFalse(names.device_name(segment))


class PlainNameTest(unittest.TestCase):
    def test_plain_names_pass(self):
        for segment in ('index.html', 'a', '_x', '0', 'c++.js', 'v1.2-rc.3', 'A_b-C.d',
                        'a' * names.MAX_NAME, 'console', 'icon.png', 'a.b.c'):
            with self.subTest(segment=segment):
                self.assertTrue(names.plain_name(segment))

    def test_names_that_are_not_plain_fail(self):
        for segment in ('', '.', '..', '.hidden', '-x', '+x', 'a..b', 'app.js.', 'app.js ',
                        'a b', 'a/b', 'a\\b', 'C:', 'app.js:stream', 'a*', 'a?', 'a%2e',
                        'a\x00', 'a\n', '\u00e4pp', 'APP~1', 'con', 'nul.js', 'Lpt9.txt',
                        'a' * (names.MAX_NAME + 1), None, 7, b'app.js'):
            with self.subTest(segment=segment):
                self.assertFalse(names.plain_name(segment))


class PlainPathTest(unittest.TestCase):
    def test_paths_of_plain_names_pass(self):
        long = '/'.join(['a' * 127] * 4)                                # 511 characters
        for path in ('index.html', 'web/app.js', 'a/b/c/d.txt', 'c++/x.js', long,
                     long + 'b'):
            with self.subTest(path=path):
                self.assertTrue(names.plain_path(path))

    def test_paths_that_are_not_plain_fail(self):
        too_long = '/'.join(['a' * 127] * 4) + 'bc'                     # 513 characters
        for path in ('', '/', '/a', 'a/', 'a//b', '../a', 'a/../b', 'a/./b', 'a\\b',
                     'C:/a', 'a/con', 'a/.git/x', 'a/b.', too_long, None, 7, ['a']):
            with self.subTest(path=path):
                self.assertFalse(names.plain_path(path))


if __name__ == '__main__':
    unittest.main()
