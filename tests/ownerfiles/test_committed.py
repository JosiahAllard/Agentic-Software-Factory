"""kitlib.ownerfiles.committed: the owner-commit check of an owner-only file (the machine config's
integrity line, the group rules the kit header serves): never committed, dirty, last committed by
someone other than the owner unless it is the hub's apply, an owner that cannot be told; the hub
is asked only through the caller's `confirm`. Fake git only."""
import os
import shutil
import tempfile
import unittest

from kitlib.config import owner
from kitlib.git.cmd import Result
from kitlib.ownerfiles import committed
from kitlib.ownerfiles.apply import AUTHOR as HUB

OWNER = 'owner@example.com'
OTHER = 'agent@example.com'
REL = '.pm-kit/groups/g/rules.md'
SHA = 'c' * 40


def git(status='', author=OWNER, tracked=REL, rc=0, trailers=None, made=(HUB, HUB)):
    """A fake kitlib.git.cmd.call: `tracked` for ls-files, `status` for status --porcelain,
    `author` for log -1 --format=%ae, and for the maker and trailer log the commit SHA, its
    author and committer `made` (two (name, email) pairs, the hub's by default) and the values
    `trailers` (a list) when given."""
    calls = []

    def run(args, cwd):
        calls.append(list(args))
        if rc:
            return Result(rc, b'', 'fatal: not a git repository')
        out = {'ls-files': tracked, 'status': status}.get(args[0], author)
        if trailers is not None and args[:2] == ['log', '-1'] and '%H' in args[2]:
            out = '\0'.join([SHA] + [x for pair in made for x in pair] + ['\x01'.join(trailers)]) + '\n'
        return Result(0, out.encode('utf-8'), '')
    run.calls = calls
    return run


class Confirm(object):
    """A stand-in `confirm`: answers `answer` (or raises it), each call recorded."""

    def __init__(self, answer):
        self.answer, self.calls = answer, []

    def __call__(self, doc_id, sha):
        self.calls.append((doc_id, sha))
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


class ProblemTest(unittest.TestCase):
    def setUp(self):
        self.pm = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.pm, True)
        self.rules = owner.Rules(owner_email=OWNER)

    def problem(self, run, rules=None, confirm=None):
        return committed.problem(self.pm, REL, 'rules (g)', run, rules or self.rules, confirm)

    def test_an_owner_commit_that_is_clean_passes(self):
        run = git()
        self.assertIsNone(self.problem(run))
        self.assertEqual(run.calls, [['ls-files', '--', REL], ['status', '--porcelain', '--', REL],
                                     ['log', '-1', '--format=%ae', '--', REL]])

    def test_an_untracked_file_is_never_committed_and_no_file_is_no_problem(self):
        self.assertIsNone(self.problem(git(tracked='')))
        path = os.path.join(self.pm, *REL.split('/'))
        os.makedirs(os.path.dirname(path))
        with open(path, 'w', encoding='utf-8') as fh:
            fh.write('x')
        self.assertEqual(self.problem(git(tracked='')), committed.NEVER % 'rules (g)')

    def test_a_tracked_file_with_no_commit_was_never_committed(self):
        self.assertEqual(self.problem(git(author='')), committed.NEVER % 'rules (g)')

    def test_a_dirty_file_is_dirty(self):
        self.assertEqual(self.problem(git(status=' M ' + REL)),
                         committed.DIRTY % ('rules (g)', self.pm, REL))

    def test_an_unknown_owner_is_said_not_guessed(self):
        line = self.problem(git(), owner.Rules())
        self.assertIn('cannot check', line)
        self.assertIn('identity is not configured', line)

    def test_another_author_with_no_hub_trailer_is_not_the_owners_and_asks_no_one(self):
        for trailers in ([], ['hub:A-1', 'hub:A-2'], ['A-1'], ['hub:'], ['owner']):
            with self.subTest(trailers=trailers):
                ask = Confirm({'valid': True})
                line = self.problem(git(author=OTHER, trailers=trailers), confirm=ask)
                self.assertEqual(line, committed.NOT_OWNER % ('rules (g)', self.pm, REL))
                self.assertEqual(ask.calls, [])
                self.assertNotIn('@', line)

    def test_a_hub_trailer_on_a_commit_the_hub_did_not_make_is_not_the_owners(self):
        other = ('someone', OTHER)
        for made in ((other, other), (HUB, other), (other, HUB), (('PM kit hub', OTHER), HUB)):
            with self.subTest(made=made):
                for ask in (None, Confirm({'valid': True})):
                    line = self.problem(git(author=OTHER, trailers=['hub:A-9'], made=made),
                                        confirm=ask)
                    self.assertEqual(line, committed.NOT_OWNER % ('rules (g)', self.pm, REL))
                    self.assertEqual(ask.calls if ask else [], [])

    def test_confirm_is_asked_about_the_one_hub_trailer(self):
        ask = Confirm({'valid': True})
        self.assertIsNone(self.problem(git(author=OTHER, trailers=['hub:A-12']), confirm=ask))
        self.assertEqual(ask.calls, [('A-12', SHA)])

    def test_the_hubs_why_is_said_when_it_does_not_take_the_commit(self):
        line = self.problem(git(author=OTHER, trailers=['hub:A-3']),
                            confirm=Confirm({'valid': False, 'why': 'not signed'}))
        self.assertTrue(line.endswith(committed.NOT_APPLIED % ('A-3', 'not signed')), line)

    def test_a_hub_that_cannot_be_asked_is_said_not_guessed(self):
        line = self.problem(git(author=OTHER, trailers=['hub:A-4']),
                            confirm=Confirm(ConnectionRefusedError('no listener')))
        self.assertIn('cannot check', line)
        self.assertIn('ConnectionRefusedError: no listener', line)

    def test_with_no_confirm_the_hub_trailer_passes_locally(self):
        self.assertIsNone(self.problem(git(author=OTHER, trailers=['hub:A-5'])))

    def test_git_failing_raises(self):
        with self.assertRaises(RuntimeError):
            self.problem(git(rc=128))


if __name__ == '__main__':
    unittest.main()
