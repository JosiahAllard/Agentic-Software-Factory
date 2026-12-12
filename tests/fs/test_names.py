"""kitlib.fs.names: the Windows device-name test."""
import unittest

from kitlib.fs import names


class DeviceNameTest(unittest.TestCase):
    def test_a_device_stem_is_a_device_whatever_its_case_or_extension(self):
        for segment in ('con', 'CON', 'con.txt', 'com1.tar.gz', 'Lpt9', 'nul.'):
            with self.subTest(segment=segment):
                self.assertTrue(names.device_name(segment))

    def test_a_name_that_only_starts_like_one_is_not(self):
        for segment in ('console', 'icon.png', 'com10', 'com0', 'xcon', 'aux_', 'v1.con'):
            with self.subTest(segment=segment):
                self.assertFalse(names.device_name(segment))


if __name__ == '__main__':
    unittest.main()
