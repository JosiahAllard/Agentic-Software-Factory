"""The files area of the seam (kitlib.platform.api "Files") on the running platform: fd_path names
the file a descriptor is open on. The lock itself is held through its readers' tests
(tests/fs/test_treelock.py, tests/gate/test_gate_outfile.py)."""
import os
import shutil
import tempfile
import unittest

import kitlib.platform


def same_file(a, b):
    return os.path.normcase(os.path.realpath(a)) == os.path.normcase(os.path.realpath(b))


class FdPath(unittest.TestCase):

    def test_fd_path_names_the_file_the_descriptor_is_open_on(self):
        d = tempfile.mkdtemp(prefix='kit-filelock-')
        self.addCleanup(shutil.rmtree, d, True)
        path = os.path.join(d, 'gate-full.log')
        with open(path, 'w') as f:
            named = kitlib.platform.fd_path(f.fileno())
        self.assertTrue(named and same_file(named, path), named)


if __name__ == '__main__':
    unittest.main()
