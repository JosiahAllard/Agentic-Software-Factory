"""kitlib.pinnedfeed.verify and tools/pinned_feed.py: a pinned feed folder, as the publisher writes it."""
import hashlib
import io
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout

from kitlib.fs import rmtree
from kitlib.pinnedfeed import verify
from tools import pinned_feed

FILES = {'buildscripts/_common.ps1': b'common\n', 'build-logic/a.kts': b'a\n', 'log-tokens.json': b'{}\n'}


def sha(data):
    return hashlib.sha256(data).hexdigest()


class FeedFolder(unittest.TestCase):
    """A feed folder as the publisher writes it, with its SHA256SUMS and pin."""

    def setUp(self):
        self.root = tempfile.mkdtemp(prefix='kit-pinned-')
        self.addCleanup(rmtree.rmtree_force, self.root, True)
        for rel, data in FILES.items():
            self.put(rel, data)
        self.sums(''.join('%s  %s\n' % (sha(FILES[n]), n) for n in sorted(FILES)))

    def put(self, rel, data):
        path = os.path.join(self.root, *rel.split('/'))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'wb') as fh:
            fh.write(data)

    def sums(self, text):
        """Writes SHA256SUMS and sets self.pin to its sha256."""
        data = text.encode('utf-8')
        self.put('SHA256SUMS', data)
        self.pin = sha(data)



class VerifyTest(FeedFolder):
    def refused(self, files, pin=None):
        with self.assertRaises(verify.Refused) as cm:
            verify.verify(self.root, pin or self.pin, files)
        return str(cm.exception)

    def test_named_files_matching_their_lines_verify_and_the_rest_are_not_read(self):
        self.put('log-tokens.json', b'changed, but not named')
        self.assertEqual(verify.verify(self.root, self.pin, ['buildscripts/_common.ps1', 'build-logic/a.kts']),
                         ['build-logic/a.kts', 'buildscripts/_common.ps1'])

    def test_a_changed_file_is_refused_naming_it(self):
        self.put('build-logic/a.kts', b'tampered\n')
        self.assertIn('a.kts', self.refused(['build-logic/a.kts']))

    def test_a_missing_file_and_an_unlisted_name_are_refused(self):
        os.remove(os.path.join(self.root, 'log-tokens.json'))
        self.assertIn('log-tokens.json', self.refused(['log-tokens.json']))
        self.put('extra.txt', b'x')
        self.assertIn('not listed', self.refused(['extra.txt']))

    def test_sums_that_are_not_the_pin_or_are_missing_are_refused(self):
        self.assertIn('not the pinned', self.refused(['log-tokens.json'], pin='0' * 64))
        self.assertIn('64 lowercase hex', self.refused(['log-tokens.json'], pin='ABC'))
        self.assertIn('nothing to verify', self.refused([]))
        os.remove(os.path.join(self.root, 'SHA256SUMS'))
        self.assertIn('missing', self.refused(['log-tokens.json']))

    def test_a_malformed_line_and_a_duplicate_path_are_refused(self):
        self.sums('not a sums line\n')
        self.assertIn('not "<sha256>  <path>"', self.refused(['log-tokens.json']))
        line = '%s  log-tokens.json\n' % sha(FILES['log-tokens.json'])
        self.sums(line + line.replace('log-tokens', 'LOG-tokens'))
        self.assertIn('twice', self.refused(['log-tokens.json']))

    def test_sums_that_are_not_utf8_text_are_refused(self):
        data = b'\xff\xfe not text\n'
        self.put('SHA256SUMS', data)
        self.assertIn('not UTF-8', self.refused(['log-tokens.json'], pin=sha(data)))

    def test_a_star_line_and_blank_lines_are_read(self):
        self.sums('\n%s *log-tokens.json\n\n' % sha(FILES['log-tokens.json']))
        self.assertEqual(verify.verify(self.root, self.pin, ['log-tokens.json']), ['log-tokens.json'])

    def test_a_path_that_is_not_plain_is_refused(self):
        for rel in ('../x', 'a\\b', 'C:x', '//h/s', 'a\x00b', 'a/./b', 'a/', '/a', 'a.', 'a b'):
            with self.subTest(rel=rel):
                self.assertIn('not a plain path', self.refused([rel]))


class CliTest(FeedFolder):
    def run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        try:
            with redirect_stdout(out), redirect_stderr(err):
                code = pinned_feed.main(list(args))
        except SystemExit as e:
            code = e.code
        return code, out.getvalue(), err.getvalue()

    def test_exit_0_on_a_match_1_on_a_refusal_2_on_usage(self):
        code, out, _ = self.run_cli('verify', self.root, '--pin', self.pin, '--file', 'log-tokens.json')
        self.assertEqual((code, out), (0, 'OK 1 files\nlog-tokens.json\n'))
        code, out, _ = self.run_cli('verify', self.root, '--pin', '0' * 64, '--file', 'log-tokens.json')
        self.assertEqual(code, 1)
        self.assertTrue(out.startswith('REFUSED: '))
        code, out, err = self.run_cli('verify', self.root, '--pin', self.pin)
        self.assertEqual((code, out), (2, ''))
        self.assertIn('USAGE:', err)

