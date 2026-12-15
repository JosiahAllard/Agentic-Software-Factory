"""kitlib.ownerfiles.approvals: an approval is a delta. delta_result is what the approved change of one
file (base blob B0 to approved blob A) gives on a parent P: A where P is B0 or already A, the clean
three-way merge (`git merge-file -p P B0 A`) where P moved on, and a refusal on a conflict or any
doubt. spent is the commit on main that carries the approval's Owner-Approval trailer: once its
change is on main the approval is used up. applied_error judges a commit as the hub's application
of an approval: the exact signed change, its one carrier on the signed branch. The fast paths,
spent and applied_error run on the fake git; the merges and a mode change on real git (the fake
has no merge-file and no update-index --chmod)."""
import datetime
import os
import unittest

from kitlib.ownerfiles import approvals as ap
from tests.gitfixture import TempRepo
from tests.realgit import real_git

KEY = 'k' * 64                                    # the approval key the documents are signed with
REPO = 'git.example.invalid/owner/repo'
LONG_AGO = datetime.datetime(2020, 1, 2, 3, 4, 5, tzinfo=datetime.timezone.utc)
CFG = '.pm-kit/config.json'
LINES = ''.join('line %d\n' % n for n in range(1, 13))       # twelve lines, one per number


def edit(text, n, new):
    """`text` with its line `n` (1-based) replaced by `new`."""
    rows = text.splitlines(keepends=True)
    rows[n - 1] = new + '\n'
    return ''.join(rows)


class DeltaCase(unittest.TestCase):

    def setUp(self):
        self.repo = TempRepo()
        self.addCleanup(self.repo.cleanup)
        self.root = self.repo.root
        self.n = 0

    def blob(self, text):
        """The blob id of `text`, written into the object database."""
        self.n += 1
        path = self.repo.write(os.path.join('scratch', 'b%d.txt' % self.n), text)
        oid = self.repo.git('hash-object', '-w', path)
        self.assertEqual(oid, ap.blob_id(text))
        return oid

    def result(self, base, parent, approved, content=None):
        """delta_result for blob ids, the approved content given as its UTF-8 bytes."""
        if content is None and approved is not None:
            raise AssertionError('give the approved content')
        data = None if content is None else content.encode('utf-8')
        return ap.delta_result(self.root, base, parent, approved, data)


class FastPaths(DeltaCase):
    """No merge: the parent is the base (today's rule), or holds the approved content already."""

    def test_a_parent_at_the_base_gives_the_approved_blob(self):
        b0, new = self.blob(LINES), edit(LINES, 2, 'two')
        self.assertEqual(self.result(b0, b0, ap.blob_id(new), new), (ap.blob_id(new), None))

    def test_a_parent_that_already_holds_the_approved_content_gives_it(self):
        b0, new = self.blob(LINES), edit(LINES, 2, 'two')
        a = self.blob(new)
        self.assertEqual(self.result(b0, a, a, new), (a, None))

    def test_a_parent_without_the_file_refuses_a_modification(self):
        b0, new = self.blob(LINES), edit(LINES, 2, 'two')
        got, why = self.result(b0, None, ap.blob_id(new), new)
        self.assertIsNone(got)
        self.assertIn('not at the parent', why)

    def test_a_new_file_needs_no_file_at_the_parent_or_the_approved_one(self):
        new = 'fresh\n'
        a = self.blob(new)
        self.assertEqual(self.result(None, None, a, new), (a, None))
        self.assertEqual(self.result(None, a, a, new), (a, None))
        got, why = self.result(None, self.blob('other\n'), a, new)
        self.assertIsNone(got)
        self.assertIn('already at the parent', why)

    def test_a_delete_needs_the_base_or_no_file_at_the_parent(self):
        b0 = self.blob(LINES)
        self.assertEqual(self.result(b0, b0, None), (None, None))
        self.assertEqual(self.result(b0, None, None), (None, None))
        got, why = self.result(b0, self.blob(edit(LINES, 2, 'two')), None)
        self.assertIsNone(got)
        self.assertIn('changed since the approved base', why)

    def test_approved_content_that_is_not_its_blob_is_refused(self):
        b0, new = self.blob(LINES), edit(LINES, 2, 'two')
        got, why = self.result(b0, b0, ap.blob_id(new), new + 'more\n')
        self.assertIsNone(got)
        self.assertIn('not its approved blob', why)
        got, why = ap.delta_result(self.root, b0, b0, ap.blob_id(new), None)
        self.assertIsNone(got)
        self.assertIn('not its approved blob', why)

    def test_a_parent_blob_git_cannot_read_is_refused(self):
        b0, new = self.blob(LINES), edit(LINES, 2, 'two')
        got, why = self.result(b0, '1' * 40, ap.blob_id(new), new)
        self.assertIsNone(got)
        self.assertTrue(why)


@real_git('git merge-file: the fake has none')
class Merges(DeltaCase):
    """A parent that moved on: the clean merge of the approved change onto it, or a refusal."""

    def test_a_change_far_from_the_approved_one_merges_cleanly(self):
        new = edit(LINES, 2, 'two')
        moved = edit(LINES, 11, 'eleven')
        both = edit(moved, 2, 'two')
        self.assertEqual(self.result(self.blob(LINES), self.blob(moved), ap.blob_id(new), new),
                         (ap.blob_id(both), None))

    def test_the_approved_blob_need_not_be_in_the_object_database(self):
        new = edit(LINES, 2, 'two')                 # never written: its bytes come from the doc
        moved = edit(LINES, 11, 'eleven')
        got, why = self.result(self.blob(LINES), self.blob(moved), ap.blob_id(new), new)
        self.assertEqual((got, why), (ap.blob_id(edit(moved, 2, 'two')), None))

    def test_delta_content_gives_the_merged_bytes_that_commit_py_writes(self):
        new = edit(LINES, 2, 'two')
        moved = edit(LINES, 11, 'eleven')
        b0, par = self.blob(LINES), self.blob(moved)
        self.assertEqual(ap.delta_content(self.root, b0, par, ap.blob_id(new), new.encode()),
                         (edit(moved, 2, 'two').encode(), None))
        self.assertEqual(ap.delta_content(self.root, b0, b0, ap.blob_id(new), new.encode()),
                         (new.encode(), None))
        self.assertEqual(ap.delta_content(self.root, b0, b0, None, None), (None, None))

    def test_a_change_to_the_same_line_is_a_conflict(self):
        new = edit(LINES, 2, 'two')
        got, why = self.result(self.blob(LINES), self.blob(edit(LINES, 2, 'TWO')),
                               ap.blob_id(new), new)
        self.assertIsNone(got)
        self.assertIn('does not merge cleanly', why)

    def test_a_delete_of_a_file_that_moved_on_is_refused_unmerged(self):
        got, why = self.result(self.blob(LINES), self.blob(edit(LINES, 11, 'eleven')), None)
        self.assertIsNone(got)
        self.assertIn('changed since the approved base', why)


class Spent(DeltaCase):
    """spent(checkout, doc_id, rev): the newest commit `rev` reaches that carries exactly
    `Owner-Approval: hub:<doc_id>`, or None."""

    def landed(self, message):
        self.repo.write('a.txt', message)
        self.repo.git('add', 'a.txt')
        self.repo.git('commit', '-q', '-m', message)
        return self.repo.git('rev-parse', 'HEAD')

    def test_an_approval_whose_commit_is_on_main_is_spent(self):
        sha = self.landed('edit\n\nOwner-Approval: hub:A-001\n')
        self.landed('later work\n')
        self.assertEqual(ap.spent(self.root, 'A-001', 'main'), (sha, None))

    def test_an_approval_not_on_main_is_not_spent(self):
        self.landed('edit\n\nOwner-Approval: hub:A-002\n')
        self.assertEqual(ap.spent(self.root, 'A-001', 'main'), (None, None))
        self.assertEqual(ap.spent(self.root, 'A-001', self.repo.initial), (None, None))

    def test_only_the_exact_value_of_the_trailer_counts(self):
        self.landed('edit\n\nOwner-Approval: hub:A-1000\n')
        self.landed('names hub:A-100 in passing\n\nOwner-Approval: hub:A-1001\n')
        self.landed('hub:A-100 in the subject alone\n')
        self.assertEqual(ap.spent(self.root, 'A-100', 'main'), (None, None))

    def test_a_rev_git_cannot_read_is_a_why(self):
        got, why = ap.spent(self.root, 'A-001', 'refs/remotes/origin/nothing')
        self.assertIsNone(got)
        self.assertTrue(why)


class Landed(DeltaCase):
    """landed(checkout, base, tip): {A-<n>: sha} of the commits `tip` reaches and `base` does not
    that carry exactly one `Owner-Approval: hub:A-<n>`: what a landing puts on main (its feed
    event, kitlib.landing.lander.Lander.post_landing)."""

    landed = Spent.landed

    def test_the_approvals_a_range_lands_each_with_its_commit(self):
        before = self.landed('edit\n\nOwner-Approval: hub:A-001\n')
        one = self.landed('edit again\n\nOwner-Approval: hub:A-002\n')
        self.landed('later work\n')
        two = self.landed('more\n\nOwner-Approval: hub:A-003\n')
        self.assertEqual(ap.landed(self.root, before, 'main'), ({'A-002': one, 'A-003': two}, None))
        self.assertEqual(ap.landed(self.root, two, 'main'), ({}, None))

    def test_only_one_exact_hub_value_counts(self):
        base = self.landed('start\n')
        self.landed('names hub:A-100 in passing\n')
        self.landed('two\n\nOwner-Approval: hub:A-4\nOwner-Approval: hub:A-5\n')
        self.landed('not the hub\n\nOwner-Approval: A-6\n')
        self.landed('not an id\n\nOwner-Approval: hub:Q-7\n')
        self.assertEqual(ap.landed(self.root, base, 'main'), ({}, None))

    def test_the_newest_commit_of_one_approval_is_its_commit(self):
        base = self.landed('start\n')
        self.landed('first\n\nOwner-Approval: hub:A-001\n')
        newer = self.landed('rebuilt\n\nOwner-Approval: hub:A-001\n')
        self.assertEqual(ap.landed(self.root, base, 'main'), ({'A-001': newer}, None))

    def test_a_range_git_cannot_read_is_a_why(self):
        for base, tip in (('1' * 40, 'main'), ('main', 'refs/remotes/origin/nothing'),
                          ('-x', 'main'), ('main', None)):
            with self.subTest(base=base, tip=tip):
                got, why = ap.landed(self.root, base, tip)
                self.assertIsNone(got)
                self.assertTrue(why)


class _AppliedCase(DeltaCase):
    """A base commit holding CFG and an approval A-7 of one change to it, on main."""

    def setUp(self):
        DeltaCase.setUp(self)
        self.repo.write(CFG, LINES)
        self.repo.write('other.txt', 'other\n')
        self.head = self.repo.commit('base', CFG, 'other.txt')
        self.doc = self.approve('A-7', {CFG: edit(LINES, 2, 'two')})

    def approve(self, doc_id, files, key=KEY, branch='main'):
        base = self.repo.git('rev-parse', '%s:%s' % (self.head, CFG))
        doc = ap.new_doc(REPO, 'group change', self.head, [
            {'path': p, 'base_blob': base, 'content': c} for p, c in sorted(files.items())],
            LONG_AGO, branch=branch)
        doc.update(ap.decide_fields(key, doc_id, doc, ap.APPROVE, LONG_AGO))
        return doc

    def commit(self, files, values=('hub:A-7',), mode=None):
        for p, text in files.items():
            self.repo.write(p, text)
        self.repo.git('add', '--', *files)
        if mode:
            self.repo.git('update-index', '--chmod=' + mode, *files)
        trailers = ''.join('Owner-Approval: %s\n' % v for v in values)
        self.repo.git('commit', '-q', '-m', 'apply\n\n' + trailers)
        return self.repo.head()

    def judge(self, sha, doc=None, key=KEY):
        return ap.applied_error(key, 'A-7', doc or self.doc, self.root, sha)


class Applied(_AppliedCase):
    """applied_error(key, doc_id, doc, checkout, commit): '' only for the exact signed change, made
    by a single-parent commit that alone on the signed branch carries hub:<doc_id>. It reads no
    clock and no unsigned field."""

    def test_the_hub_commit_on_a_later_parent_passes_however_old_the_approval(self):
        self.repo.write('other.txt', 'moved on\n')
        self.repo.commit('gitsync', 'other.txt')
        self.assertEqual(self.judge(self.commit({CFG: edit(LINES, 2, 'two')})), '')

    def test_unsigned_store_fields_change_no_answer(self):
        sha = self.commit({CFG: edit(LINES, 2, 'two')})
        edited = dict(self.doc, status=ap.PENDING, commit='0' * 40)
        self.assertEqual(self.judge(sha, edited), '')
        self.assertEqual(self.judge(sha, key='x' * 64), ap.WHY_UNSIGNED)

    def test_an_op_approval_is_refused(self):
        doc = ap.new_op_doc('D-001', 'kit', 'run D-001', 'an op', LONG_AGO)
        doc.update(ap.decide_fields(KEY, 'A-7', doc, ap.APPROVE, LONG_AGO))
        self.assertEqual(self.judge(self.commit({CFG: edit(LINES, 2, 'two')}), doc), ap.WHY_KIND_OP)

    def test_a_commit_not_in_the_repository_is_refused(self):
        self.assertIn('is not a commit of', self.judge('1' * 40))
        self.assertIn('40 lowercase hex', self.judge('HEAD'))

    def test_a_second_carrier_on_the_branch_refuses_both(self):
        first = self.commit({CFG: edit(LINES, 2, 'two')})
        second = self.commit({CFG: edit(LINES, 3, 'three')})
        for sha in (first, second):
            self.assertIn('is not the one commit on main', self.judge(sha))

    def test_a_merged_replay_on_a_moved_parent_is_refused(self):
        self.repo.write(CFG, edit(LINES, 11, 'eleven'))
        self.repo.commit('owner edit', CFG)
        sha = self.commit({CFG: edit(edit(LINES, 11, 'eleven'), 2, 'two')})
        self.assertIn('is not the signed blob', self.judge(sha))

    def test_other_content_at_the_approved_path_is_refused(self):
        never_applied = self.approve('A-8', {CFG: edit(LINES, 2, 'TWO')})
        sha = self.commit({CFG: edit(LINES, 2, 'two')}, values=('hub:A-8',))
        why = ap.applied_error(KEY, 'A-8', never_applied, self.root, sha)
        self.assertIn('is not the signed blob', why)

    def test_a_commit_that_changes_another_path_is_refused(self):
        sha = self.commit({CFG: edit(LINES, 2, 'two'), 'other.txt': 'more\n'})
        self.assertIn('other.txt is not in the approval', self.judge(sha))

    def test_a_second_trailer_is_refused(self):
        sha = self.commit({CFG: edit(LINES, 2, 'two')}, values=('hub:A-7', 'hub:A-9'))
        self.assertIn('as its only one', self.judge(sha))

    def test_a_commit_with_two_parents_is_refused(self):
        one = self.commit({CFG: edit(LINES, 2, 'two')})
        tree = self.repo.git('rev-parse', one + '^{tree}')
        sha = self.repo.git('commit-tree', tree, '-p', one, '-p', self.head, '-m',
                            'merge\n\nOwner-Approval: hub:A-7\n')
        self.assertIn('does not have exactly one parent', self.judge(sha))

    def test_a_commit_off_the_signed_branch_is_refused(self):
        sha = self.commit({CFG: edit(LINES, 2, 'two')})
        doc = self.approve('A-7', {CFG: edit(LINES, 2, 'two')}, branch='pmdata')
        self.assertTrue(self.judge(sha, doc))
        self.repo.git('branch', 'pmdata', self.head)
        self.assertIn('is not the one commit on pmdata', self.judge(sha, doc))


@real_git('update-index --chmod: the fake has none')
class AppliedMode(_AppliedCase):
    """delta_error inside applied_error: the approved blob in another mode is not the change."""

    def test_a_commit_that_changes_the_mode_is_refused(self):
        sha = self.commit({CFG: edit(LINES, 2, 'two')}, mode='+x')
        self.assertIn('changes its mode', self.judge(sha))


if __name__ == '__main__':
    unittest.main()
