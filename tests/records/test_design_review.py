"""kitlib.records.design_review: the three design files of a linked worktree's git dir, read and written in a temp
folder standing for one."""
import hashlib
import os
import shutil
import tempfile
import unittest

from kitlib.records import design_review as dr


class DesignReview(unittest.TestCase):

    def setUp(self):
        self.git_dir = tempfile.mkdtemp(prefix='kit-design-review-')
        self.addCleanup(shutil.rmtree, self.git_dir, True)

    def put(self, name, data):
        with open(os.path.join(self.git_dir, name), 'wb') as f:
            f.write(data)

    def test_pointer_pass_and_hash_read_their_shapes(self):
        self.assertIsNone(dr.read_pointer(self.git_dir))                        # missing
        for data, want in ((b' a0123456789abcdef\r\n', 'a0123456789abcdef'), (b'', None), (b' \n', None),
                           (b'a b', None), (b'x' * dr.POINTER_MAX, 'x' * dr.POINTER_MAX),
                           (b'x' * (dr.POINTER_MAX + 1), None), (b'\xff', None)):
            with self.subTest(data=data[:20]):
                self.put(dr.POINTER, data)
                self.assertEqual(dr.read_pointer(self.git_dir), want)

        self.assertIsNone(dr.read_pass(self.git_dir))                           # missing
        dr.write_pass(self.git_dir, 'a1', 'kit/b', 'C:/t/design.md', 'f' * 64)
        self.assertEqual(dr.read_pass(self.git_dir),
                         {'reviewer': 'a1', 'branch': 'kit/b', 'file': 'C:/t/design.md', 'sha256': 'f' * 64})
        self.assertEqual(sorted(os.listdir(self.git_dir)), [dr.PASS_FILE, dr.POINTER])   # no temp file left
        for data in (b'{}', b'[]', b'{', b'{"reviewer": "a1", "branch": "kit/b", "file": "f", "sha256": 1}'):
            self.put(dr.PASS_FILE, data)
            self.assertIsNone(dr.read_pass(self.git_dir), data)

        design = os.path.join(self.git_dir, 'design.md')
        self.put('design.md', b'# design\n')
        self.assertEqual(dr.file_sha256(design), (hashlib.sha256(b'# design\n').hexdigest(), None))
        drive, rest = os.path.splitdrive(design)
        # a path that leaves its drive or its folder to the cwd (a Python before 3.13 calls `\x` absolute)
        if drive:
            for path in ('\\' + rest.lstrip('\\/'), drive + os.path.basename(design)):
                with self.subTest(path):
                    self.assertEqual(dr.file_sha256(path), (None, 'it is not an absolute path'))
        self.put('design.md', b'x' * (dr.HASH_MAX + 1))
        refused = {'relative': 'design.md', 'UNC': '\\\\server\\share\\design.md', 'gone': design + '.gone',
                   'over 1 MiB': design, 'a folder': self.git_dir}
        for name, path in refused.items():
            with self.subTest(name):
                got, why = dr.file_sha256(path)
                self.assertIsNone(got)
                self.assertTrue(why, name)

    def test_write_pointer_writes_one_token_and_never_the_pass(self):
        dr.write_pointer(self.git_dir, 'a0123456789abcdef')
        with open(os.path.join(self.git_dir, dr.POINTER), 'rb') as f:
            self.assertEqual(f.read(), b'a0123456789abcdef')
        self.assertEqual(dr.read_pointer(self.git_dir), 'a0123456789abcdef')
        dr.write_pointer(self.git_dir, 'x' * dr.POINTER_MAX)                     # replaced; the cap fits
        self.assertEqual(dr.read_pointer(self.git_dir), 'x' * dr.POINTER_MAX)
        for rid in ('', 'a b', ' a', 'a\n', 'x' * (dr.POINTER_MAX + 1), None):
            with self.subTest(rid=str(rid)[:20]):
                self.assertTrue(dr.pointer_token_why(rid))
                with self.assertRaises(ValueError):
                    dr.write_pointer(self.git_dir, rid)
        self.assertEqual(os.listdir(self.git_dir), [dr.POINTER])                 # no pass file, no temp
        self.assertEqual(dr.read_pointer(self.git_dir), 'x' * dr.POINTER_MAX)

    def test_pointer_of_names_a_checkout_of_the_repository_only(self):
        common = self.git_dir                                       # standing for <main>/.git
        wt, bare = os.path.join(common, 'worktrees', 'wt'), os.path.join(common, 'worktrees', 'bare')
        os.makedirs(wt)
        os.makedirs(bare)
        self.put(os.path.join('worktrees', 'wt', 'commondir'), b'../..\n')
        for path, want in ((os.path.join(common, dr.POINTER), True),             # the main checkout's
                           (os.path.join(wt, dr.POINTER), True),                 # a linked worktree's
                           (os.path.join(bare, dr.POINTER), False),              # no commondir: no git dir
                           (os.path.join(wt, dr.PASS_FILE), False),
                           (os.path.join(wt, 'sub', dr.POINTER), False),
                           (os.path.join(common, 'worktrees', dr.POINTER), False)):
            with self.subTest(path=path):
                self.assertIs(dr.pointer_of(common, path), want)
        self.assertIs(dr.pointer_of(None, os.path.join(wt, dr.POINTER)), False)
        seen = []
        self.assertIs(dr.pointer_of(common, os.path.join(wt, dr.POINTER), lambda p: seen.append(p) or p), True)
        self.assertEqual(seen, [common, os.path.join(wt, dr.POINTER)])          # both through `real`


if __name__ == '__main__':
    unittest.main()
