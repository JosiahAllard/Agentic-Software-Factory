"""`complement` (kitlib/backlog/scope.py): the sibling members that cover a scope member minus the
paths removed from it, over the tracked tree, or None when it cannot be done."""
import json
import random
import unittest
from unittest import mock

from kitlib.backlog import check as checkmod
from kitlib.backlog import offer as omod
from kitlib.backlog import plan as pmod
from kitlib.backlog import plan_narrow
from kitlib.backlog import policy
from kitlib.backlog import record as rmod
from kitlib.backlog import roles
from kitlib.backlog import scope as smod
from kitlib.backlog import store as sstore
from kitlib.backlog import store_ref
from kitlib.backlog.errors import Refusal, Usage

from tests import inproc
from tests.backlog.ownertree import setUpModule, tearDownModule  # noqa: F401 - the owner's tree
from tests.backlog import test_cli
from tests.backlog.helpers import (ADD_WHY, BRANCH, TODAY, StoreCase, kit_json_ref, land_files,
                                   parse, priced, rec, record_text)
from tests.backlog.test_offer import snap as osnap


def rparse(one):
    """The parsed record of `{stem: text}`."""
    (stem, text), = one.items()
    return rmod.parse('backlog/%s.md' % stem, text, stem)

TREE = ['kit/a.py', 'kit/b.py', 'kit/sub/c.py', 'kit/sub/d.py', 'kit/deep/e/f.py',
        'kit/deep/e/g.py', 'kit/deep/h.py', 'docs/x.md', 'docs/y.md', 'top.py']


def covered(members, path):
    return any(smod.members_collide(m, path) for m in members)


class Complement(unittest.TestCase):

    def check(self, member, removed, tree=TREE):
        out = smod.complement(member, set(removed), tree)
        self.assertIsNotNone(out)
        for m in out:
            for r in removed:
                self.assertFalse(smod.members_collide(m, r), (m, r))
        expect = set(p for p in tree if smod.members_collide(member, p)) - set(removed)
        self.assertEqual(set(p for p in tree if covered(out, p)), expect)
        return out

    def test_a_folder_member(self):
        out = self.check('kit', ['kit/a.py'])
        self.assertEqual(out, ['kit/b.py', 'kit/deep/**', 'kit/sub/**'])

    def test_a_glob_member(self):
        out = self.check('kit/**', ['kit/sub/c.py'])
        self.assertEqual(out, ['kit/a.py', 'kit/b.py', 'kit/deep/**', 'kit/sub/d.py'])

    def test_nested_removal_descends_level_by_level(self):
        out = self.check('kit/**', ['kit/deep/e/f.py'])
        self.assertEqual(out, ['kit/a.py', 'kit/b.py', 'kit/deep/e/g.py', 'kit/deep/h.py',
                               'kit/sub/**'])

    def test_several_removed_paths(self):
        self.check('kit/**', ['kit/a.py', 'kit/deep/e/g.py'])

    def test_over_the_cap_is_none(self):
        tree = ['big/f%02d.py' % i for i in range(40)]
        self.assertIsNone(smod.complement('big/**', {'big/f00.py'}, tree))
        self.assertIsNotNone(smod.complement('big/**', {'big/f00.py'}, tree[:31]))
        self.assertIsNone(smod.complement('big/**', {'big/f00.py'}, tree[:32]))

    def test_a_file_member_holding_a_removed_path_is_none(self):
        self.assertIsNone(smod.complement('docs/x.md', {'docs/x.md'}, TREE))
        self.assertIsNone(smod.complement('kit/a.py', {'kit/a.py'}, TREE))

    def test_a_file_member_without_a_removed_path_is_unchanged(self):
        self.assertEqual(smod.complement('docs/x.md', {'kit/a.py'}, TREE), ['docs/x.md'])

    def test_nothing_removed_leaves_the_member(self):
        self.assertEqual(smod.complement('kit/**', set(), TREE), ['kit/**'])

    def test_a_removed_path_outside_the_member_leaves_it(self):
        self.assertEqual(smod.complement('kit/**', {'docs/x.md'}, TREE), ['kit/**'])
        self.assertEqual(smod.complement('kit/sub', {'kit/a.py'}, TREE), ['kit/sub'])

    def test_none_is_unchanged(self):
        self.assertEqual(smod.complement('none', {'kit/a.py'}, TREE), ['none'])

    def test_odd_tracked_names_do_not_raise(self):
        tree = TREE + ['pages/[id].js', 'pages/a,b.txt', 'kit/[id].js', 'kit/a,b.txt']
        out = smod.complement('kit/**', {'kit/a.py'}, tree)
        self.assertEqual(out, ['kit/[id].js', 'kit/a,b.txt', 'kit/b.py', 'kit/deep/**',
                               'kit/sub/**'])
        self.assertEqual(smod.complement('kit/**', {'kit/[id].js'}, tree)[:1], ['kit/a,b.txt'])

    def test_malformed_input_raises(self):
        for member, removed in (('kit/*.py', {'kit/a.py'}), ('kit/**', {'kit\\a.py'}),
                                ('kit/**', {'kit/sub/**'}), ('kit/**', {''})):
            with self.subTest(member=member, removed=removed):
                with self.assertRaises(smod.UndecidableScope):
                    smod.complement(member, removed, TREE)

    def test_no_tracked_data_for_the_member_is_none(self):
        self.assertIsNone(smod.complement('kit/**', {'kit/a.py'}, []))
        self.assertIsNone(smod.complement('Kit/**', {'kit/a.py'}, TREE))
        self.assertIsNone(smod.complement('nowhere/**', {'nowhere/a.py'}, TREE))

    def test_removing_every_file_leaves_nothing(self):
        self.assertEqual(smod.complement('docs/**', {'docs/x.md', 'docs/y.md'}, TREE), [])


class InsideBareFolder(unittest.TestCase):
    """`inside_bare_folder`: a bare member (no `/**`) strictly above the other, which narrowing
    reads as a folder; `strictly_inside` (the commit side's) stays the glob's alone."""

    def test_a_member_below_a_bare_folder(self):
        self.assertTrue(smod.inside_bare_folder('kit/sub/c.py', 'kit/sub'))
        self.assertTrue(smod.inside_bare_folder('kit/sub/**', 'kit'))
        self.assertTrue(smod.inside_bare_folder('Kit/Sub/c.py', 'kit/sub'))
        self.assertFalse(smod.strictly_inside('kit/sub/c.py', 'kit/sub'))

    def test_not_strictly_below_or_a_glob_outer_is_false(self):
        for inner, outer in (('kit/sub', 'kit/sub'), ('kit', 'kit/sub'), ('kit/a.py', 'kit/sub'),
                             ('kit/sub/c.py', 'kit/sub/**'), ('kit/subx/c.py', 'kit/sub')):
            with self.subTest(inner=inner, outer=outer):
                self.assertFalse(smod.inside_bare_folder(inner, outer))

    def test_an_illegal_member_raises(self):
        with self.assertRaises(smod.UndecidableScope):
            smod.inside_bare_folder('kit/*.py', 'kit')


class AddBroadScope(StoreCase):
    """`add` warns, never refuses, on a scope broader than the change needs."""

    def setUp(self):
        super().setUp()
        land_files(self.repo, 'docs/backlog.md', 'kitlib/backlog/plan.py')

    def add(self, summary, scopes, body=None):
        return self.verb('add', 'NEW', summary, scopes, found_on='none',
                         why_not_folded='it needs the owner to choose', body=body)

    def warnings(self, change):
        return [l for l in change.lines if l.startswith('WARNING:')]

    def test_a_top_level_glob_warns_and_still_adds(self):
        change = self.add('tidy the module', ['kitlib/**'])
        self.assertEqual(len(self.warnings(change)), 1, change.lines)
        self.assertIn('kitlib/**', self.warnings(change)[0])
        self.assertIsNotNone(self.get('NEW'))

    def test_a_broad_scope_with_paths_named_in_the_summary_suggests_them(self):
        change = self.add('fix kitlib/backlog/plan.py warning', ['kitlib/backlog/**'])
        w = self.warnings(change)
        self.assertEqual(len(w), 1, change.lines)
        self.assertIn('kitlib/backlog/plan.py', w[0])
        self.assertIsNotNone(self.get('NEW'))

    def test_paths_named_in_the_body_count(self):
        change = self.add('fix the warning', ['kitlib/backlog/**'],
                          body='The defect is in kitlib/backlog/scope.py.\n')
        self.assertIn('kitlib/backlog/scope.py', self.warnings(change)[0])

    def test_a_dotted_path_in_the_body_does_not_fail_the_add(self):
        change = self.add('fix the warning', ['kitlib/backlog/**'],
                          body='See ./kitlib/backlog/a.py and ../docs/x.md.\n')
        self.assertNotIn('the text names', ' '.join(self.warnings(change)))   # shape warning only
        self.assertIsNotNone(self.get('NEW'))

    def test_a_literal_md_member_does_not_warn(self):
        change = self.add('fix docs/backlog.md', ['docs/backlog.md'])
        self.assertEqual(self.warnings(change), [])

    def test_a_narrow_scope_does_not_warn(self):
        change = self.add('fix kitlib/backlog/plan.py', ['kitlib/backlog/plan.py'])
        self.assertEqual(self.warnings(change), [])

    def test_a_broad_nested_scope_naming_no_path_gets_the_shape_warning_only(self):
        change = self.add('tidy the backlog', ['kitlib/backlog/**'])
        self.assertEqual(len(self.warnings(change)), 1, change.lines)
        self.assertNotIn('the text names', self.warnings(change)[0])

    def test_a_path_outside_the_broad_scope_is_not_suggested(self):
        change = self.add('fix docs/backlog.md', ['kitlib/backlog/**'])
        self.assertNotIn('docs/backlog.md', self.warnings(change)[0])


# --- shared paths (`.kit.json` "backlog".shared_paths; docs/backlog.md "Shared paths") -----------

LIST = 'docs/layer.md'          # a list file many records add a line to
SHARED = (LIST,)
FOLDER = 'docs/ref/'            # a folder of append-only files (an entry ending `/`)


class SharedPathPairs(unittest.TestCase):
    """scope.members_collide and friends with `shared`: a pair where either member IS a shared
    path does not collide; the rest of each scope collides as before."""

    def test_a_pair_sharing_only_a_listed_path_does_not_collide(self):
        a, b = [LIST, 'kit/a.py'], [LIST, 'kit/b.py']
        self.assertTrue(smod.scopes_collide(a, b))                  # as before, without the list
        self.assertFalse(smod.scopes_collide(a, b, SHARED))
        self.assertEqual(smod.colliding_pairs(a, b, SHARED), [])
        self.assertEqual(smod.shared_hits(a, b, SHARED), [LIST])

    def test_a_pair_also_sharing_an_unlisted_file_collides(self):
        a, b = [LIST, 'kit/a.py'], [LIST, 'kit/a.py']
        self.assertTrue(smod.scopes_collide(a, b, SHARED))
        self.assertEqual(smod.colliding_pairs(a, b, SHARED), [('kit/a.py', 'kit/a.py')])

    def test_a_glob_against_a_listed_file_under_it_is_exempt(self):
        for a, b in (('docs/**', LIST), (LIST, 'docs/**'), ('docs/**', 'Docs/Layer.md')):
            self.assertTrue(smod.members_collide(a, b), (a, b))
            self.assertFalse(smod.members_collide(a, b, SHARED), (a, b))
        # The rest of the glob still collides.
        self.assertTrue(smod.members_collide('docs/**', 'docs/other.md', SHARED))
        self.assertTrue(smod.members_collide('docs/**', 'docs/**', SHARED))

    def test_a_glob_is_no_shared_path_and_a_folder_ends_with_a_slash(self):
        self.assertIsNone(smod.shared_path_error(LIST))
        self.assertIsNone(smod.shared_path_error(FOLDER))
        for bad, word in (('docs/**', 'glob'), ('docs/*.md', 'glob'), ('docs/ref/**', 'glob'),
                          ('none', 'none'), ('/abs.md', ''), ('/', '')):
            why = smod.shared_path_error(bad)
            self.assertIsNotNone(why, bad)
            self.assertIn(word, why, bad)
        # A glob in the set exempts nothing.
        self.assertTrue(smod.members_collide('docs/**', 'docs/a.md', ('docs/**',)))

    def test_a_folder_entry_exempts_every_member_inside_it(self):
        shared = (FOLDER,)
        for a, b in (('docs/ref/a.md', 'docs/ref/a.md'), ('docs/ref/**', 'docs/ref/b.md'),
                     ('docs/**', 'Docs/Ref/A.md'), ('docs/ref', 'docs/ref/**'),
                     ('docs/ref/**', 'docs/**')):
            self.assertTrue(smod.members_collide(a, b), (a, b))
            self.assertFalse(smod.members_collide(a, b, shared), (a, b))
        # Over the folder, or beside it, still collides.
        for a, b in (('docs/**', 'docs/other.md'), ('docs/**', 'docs/**'),
                     ('docs/reference.md', 'docs/reference.md'), ('docs', 'docs/x.md')):
            self.assertTrue(smod.members_collide(a, b, shared), (a, b))
        # A path no scope member may be (a changed file) is read, never raised on.
        self.assertTrue(smod.is_shared('docs/ref/[id].js', shared))
        self.assertFalse(smod.is_shared('pages/[id].js', shared))
        self.assertFalse(smod.is_shared('docs/ref/a.md', (LIST,)))

    def test_the_set_is_read_only_for_a_pair_that_collides_without_it(self):
        def boom():
            raise AssertionError('read the shared paths for a pair that does not collide')
        lazy = pmod.SharedPaths(boom)
        self.assertFalse(smod.members_collide('kit/a.py', 'kit/b.py', lazy))
        self.assertEqual(smod.colliding_pairs(['kit/**'], ['docs/**'], lazy), [])
        self.assertEqual(smod.shared_hits(['kit/**'], ['docs/**'], lazy), [])
        read = pmod.SharedPaths(lambda: [LIST])
        self.assertFalse(smod.members_collide('docs/**', LIST, read))


def pulled(rid, scope, by='kit/holder'):
    return priced(rid, state='pulled', pulled_at=TODAY, pulled_by=by, scope=scope)


class SharedPathCallers(unittest.TestCase):
    """Every caller of the collision check agrees: the offer, `pull`'s live hits, `check`."""

    def test_the_offer_takes_a_record_that_shares_only_a_listed_path_and_names_it(self):
        s = osnap(pulled('HOLD', [LIST, 'area/hold/**']), priced('AAA', scope='docs/**'),
                  priced('BBB', scope=[LIST, 'area/hold/x.py']))
        holding = [s.get('HOLD')]
        (offers, passed), _bad, _r = omod.next_offer(s, holding)
        self.assertEqual(offers, [])
        self.assertEqual(sorted(p.rec.id for p in passed), ['AAA', 'BBB'])
        (offers, passed), _bad, _r = omod.next_offer(s, holding, shared=SHARED)
        self.assertEqual([o.rec.id for o in offers], ['AAA'])
        self.assertEqual(offers[0].shares, [(LIST, 'HOLD')])
        self.assertEqual(omod.shares_line(LIST, 'HOLD'), 'shares %s with HOLD (shared path)' % LIST)
        self.assertEqual([p.rec.id for p in passed], ['BBB'])
        self.assertIn('scope area/hold/x.py collides with area/hold/**', passed[0].why)

    def test_records_sharing_only_a_shared_folder_are_offered_without_a_wait(self):
        # P (p4, live) and H (p3, open) share only a file in the shared folder: without the list
        # H waits on the lower pull; with it H is offered and pullable. A shared ordinary file
        # still holds.
        p = priced('P', priority='4', state='pulled', pulled_at=TODAY, pulled_by='kit/p',
                   scope=['docs/ref/census.tsv', 'kit/p.py'])
        for other, held in (('docs/ref/census.tsv', False), ('kit/p.py', True)):
            with self.subTest(other=other):
                s = osnap(p, priced('H', priority='3', scope=[other, 'kit/h.py']))
                live = [s.get('P')]
                (offers, passed), _b, _r = omod.next_offer(s, live)
                self.assertEqual(offers, [])
                self.assertIn('p3 waits on p4 pull P on kit/p', passed[0].why)
                (offers, passed), _b, _r = omod.next_offer(s, live, shared=(FOLDER,))
                self.assertEqual([o.rec.id for o in offers], [] if held else ['H'])
                self.assertEqual([r.id for x in passed for r in x.waits], ['P'] if held else [])
                hits = plan_narrow.live_hits([other, 'kit/h.py'], live, shared=(FOLDER,))
                self.assertEqual(len(hits), 1 if held else 0)

    def test_split_all_keeps_a_shared_folder_and_reads_an_unscopable_protected_path(self):
        # The candidate also collides outside the folder (docs/x.md), so split_all runs; the
        # live branch changed docs/ref/[id].js, a path no scope member may be.
        tree = TREE + ['docs/ref/[id].js', 'docs/ref/a.md']
        held = osnap(pulled('HOLD', ['docs/x.md', 'docs/ref/a.md'])).get('HOLD')
        protected = ['docs/x.md', 'docs/ref/[id].js']
        out, why = omod.split_all(['docs/**'], [(held, protected, True)], tree,
                                  shared=(FOLDER,))
        self.assertIsNone(why)
        self.assertEqual(out.keep, ['docs/ref/**', 'docs/y.md'])
        self.assertEqual(out.c_changes, [('docs/**', ['docs/x.md'], out.keep)])

    def test_pull_live_hits_exempt_the_listed_path_and_report_the_share(self):
        held = rparse(pulled('HOLD', LIST))
        self.assertEqual(len(plan_narrow.live_hits(['docs/**'], [held])), 1)
        self.assertEqual(plan_narrow.live_hits(['docs/**'], [held], shared=SHARED), [])
        self.assertEqual(plan_narrow.live_shares(['docs/**'], [held], shared=SHARED),
                         ['shares %s with HOLD (shared path)' % LIST])
        self.assertEqual(len(plan_narrow.live_hits(['docs/**', 'area/hold/**'],
                                                   [rparse(pulled('HOLD', [LIST, 'area/hold/a.py']))],
                                                   shared=SHARED)), 1)

    def test_check_refuses_a_glob_or_a_folder_and_exempts_a_good_entry(self):
        s = osnap(pulled('ONE', [LIST, 'kit/a.py'], by='kit/one'),
                  pulled('TWO', [LIST, 'kit/b.py'], by='kit/two'))
        by = {r.name: r for r in checkmod.check_store(s)}
        self.assertEqual(len(by[checkmod.PULL_RECORDS].warnings), 1)
        self.assertNotIn(checkmod.SHARED_PATHS, by)
        entries = [(LIST, None), ('docs/**', smod.shared_path_error('docs/**')),
                   ('docs', '`docs` is a folder: a shared path is one literal file')]
        by = {r.name: r for r in checkmod.check_store(s, shared=entries)}
        self.assertEqual(by[checkmod.PULL_RECORDS].warnings, [])
        res = by[checkmod.SHARED_PATHS]
        self.assertTrue(res.red)
        self.assertEqual([f.line for f in res.findings], [2, 3])
        self.assertIn('glob', res.findings[0].message)
        self.assertIn('folder', res.findings[1].message)

    def test_split_all_narrows_a_broad_scope_off_the_live_pull_but_keeps_the_listed_path(self):
        tree = TREE + [LIST]
        held = osnap(pulled('HOLD', [LIST, 'docs/x.md'])).get('HOLD')
        for plan, protected in ((False, ['docs/x.md']), (True, [LIST, 'docs/x.md'])):
            with self.subTest(plan=plan):
                out, why = omod.split_all(['docs/**'], [(held, protected, plan)], tree)
                self.assertIsNone(why)
                self.assertNotIn(LIST, out.keep)        # without the list, it is given up
                out, why = omod.split_all(['docs/**'], [(held, protected, plan)], tree,
                                          shared=SHARED)
                self.assertIsNone(why)
                self.assertEqual(out.keep, [LIST, 'docs/y.md'])     # narrows off docs/x.md only
                self.assertEqual(out.c_changes,
                                 [('docs/**', ['docs/x.md'], [LIST, 'docs/y.md'])])
                self.assertEqual(out.parts[0].other_keep, [LIST, 'docs/x.md'])


class SharedPathWrites(StoreCase):
    """The writes on a ref store: `set --scope` widening a pulled record onto a listed file the
    live pull holds (and its branch changed) is free; `add --found-on` that branch is still
    refused, as the add-time fold-in guard exempts no shared path."""

    def setUp(self):
        super().setUp()
        self.repo.git('checkout', '-q', '-b', 'kit/holder')
        self.repo.write(LIST, 'one line\n')
        self.repo.git('add', '-A')
        self.repo.git('commit', '-q', '-m', 'work on kit/holder')
        self.repo.git('checkout', '-q', '-f', 'main')
        self.seed(pulled('HOLD', LIST), pulled('MINE', 'kit/mine.py', by=BRANCH))

    def share(self):
        self.ctx = pmod.Context(self.store, self.repo.root, branch=BRANCH, today=TODAY,
                                shared=lambda: [(LIST, None)])

    def test_set_scope_widening_onto_a_listed_file_is_free(self):
        with self.assertRaises(Refusal) as cm:
            self.verb('set', 'MINE', [('scope', ['kit/mine.py', LIST])])
        self.assertIn('widens its scope into a live pull', str(cm.exception))
        self.share()
        self.verb('set', 'MINE', [('scope', ['kit/mine.py', LIST])])
        self.assertEqual(self.get('MINE').all('scope'), ['kit/mine.py', LIST])

    def test_set_add_scope_takes_the_same_collision_refusal_as_scope(self):
        with self.assertRaises(Refusal) as want:
            self.verb('set', 'MINE', [('scope', ['kit/mine.py', LIST])])
        with self.assertRaises(Refusal) as got:
            self.verb('set', 'MINE', [], add_scope=[LIST])
        self.assertEqual(str(got.exception).split('. Narrowing')[0],
                         str(want.exception).split('. Narrowing')[0])
        self.assertEqual(self.get('MINE').all('scope'), ['kit/mine.py'])

    def test_add_found_on_a_branch_that_changed_a_listed_file_warns_and_files(self):
        self.share()
        for i, scope in enumerate(([LIST], ['docs/**'])):
            with self.subTest(scope=scope):
                change = self.verb('add', 'NEW%d' % i, 'a defect found while working', scope,
                                   found_on='kit/holder', why_not_folded=ADD_WHY)
                warning = '\n'.join(x for x in change.lines if x.startswith('WARNING:'))
                self.assertIn('scope overlaps the work of kit/holder', warning)
                self.assertIn('(changed on kit/holder)', warning)
                self.assertIn('(scope of HOLD, pulled by kit/holder)', warning)
                self.assertIsNotNone(self.get('NEW%d' % i))


class ScopeEdit(StoreCase):
    """`set --add-scope` / `--drop-scope` (plan_edit._scope_edit): the list edited in place, then
    every `--scope` check on the result."""

    def setUp(self):
        super().setUp()
        self.seed(priced('OPEN', scope=['kit/a.py', 'kit/b.py', 'Docs/sub/**', 'kit/c.py']))

    def scope(self):
        return self.get('OPEN').all('scope')

    def test_a_drop_keeps_the_rest_in_order_and_an_add_appends(self):
        change = self.verb('set', 'OPEN', [], drop_scope=['kit/b.py'])
        self.assertEqual(self.scope(), ['kit/a.py', 'Docs/sub/**', 'kit/c.py'])
        self.assertIn('removed 1 scope entry: kit/b.py', '\n'.join(change.lines))
        self.verb('set', 'OPEN', [], add_scope=['kit/d.py'], drop_scope=['kit/a.py'])
        self.assertEqual(self.scope(), ['Docs/sub/**', 'kit/c.py', 'kit/d.py'])

    def test_an_add_the_list_covers_is_a_no_op(self):
        for covered_path in ('kit/a.py', 'KIT/A.py', 'docs/sub/x.md'):
            with self.subTest(path=covered_path):
                self.verb('set', 'OPEN', [], add_scope=[covered_path])
                self.assertEqual(self.scope(), ['kit/a.py', 'kit/b.py', 'Docs/sub/**', 'kit/c.py'])

    def test_the_edits_the_list_cannot_take_are_usage(self):
        cases = {
            'absent drop': dict(drop_scope=['kit/zzz.py']),
            'drop by another case': dict(drop_scope=['KIT/a.py']),
            'mixed with --scope': dict(changes=[('scope', ['kit/x.py'])], add_scope=['kit/y.py']),
            'added and dropped': dict(add_scope=['kit/a.py'], drop_scope=['kit/a.py']),
            'bad add member': dict(add_scope=['kit/*.py']),
            'none added to a list': dict(add_scope=['none']),
            'every path dropped': dict(drop_scope=['kit/a.py', 'kit/b.py', 'Docs/sub/**', 'kit/c.py']),
        }
        for name, kw in cases.items():
            with self.subTest(name):
                with self.assertRaises(Usage):
                    self.verb('set', 'OPEN', kw.pop('changes', []), **kw)
                self.assertEqual(self.scope(), ['kit/a.py', 'kit/b.py', 'Docs/sub/**', 'kit/c.py'])

    def test_a_drop_names_the_path_and_a_bad_add_names_its_flag(self):
        with self.assertRaises(Usage) as cm:
            self.verb('set', 'OPEN', [], drop_scope=['KIT/a.py'])
        self.assertIn('`--drop-scope KIT/a.py`', str(cm.exception))
        self.assertIn('did you mean `kit/a.py`', str(cm.exception))
        with self.assertRaises(Usage) as cm:
            self.verb('set', 'OPEN', [], add_scope=['kit/*.py'])
        self.assertIn('bad `--add-scope kit/*.py`', str(cm.exception))

    def test_none_is_dropped_then_a_path_added(self):
        self.verb('set', 'OPEN', [('scope', ['none'])])
        with self.assertRaises(Usage):
            self.verb('set', 'OPEN', [], add_scope=['kit/a.py'])
        self.verb('set', 'OPEN', [], add_scope=['kit/a.py'], drop_scope=['none'])
        self.assertEqual(self.scope(), ['kit/a.py'])


class ScopeEditPolicy(unittest.TestCase):
    """The role check sees the edit as a `scope` write (policy.given_of), as it sees `--scope`."""

    def given(self, **kw):
        ch = policy.Changes([('scope', kw['f_scope'])] if 'f_scope' in kw else [], [],
                            kw.get('add_scope', []), kw.get('drop_scope', []))
        return policy.given_of(policy.request('set', 'OPEN', ch))

    def test_a_drop_or_add_only_call_sorts_as_a_scope_write_a_builder_may_take(self):
        snap = parse(scope=['kit/a.py'])
        want = policy.sort('set', self.given(f_scope=['kit/a.py']), snap)
        self.assertEqual(want, ['set-text'])
        for kw in (dict(drop_scope=['kit/a.py']), dict(add_scope=['kit/b.py'])):
            with self.subTest(**kw):
                self.assertEqual(policy.sort('set', self.given(**kw), snap), want)
        self.assertIsNone(policy.refusal('worker', want, (roles.OWN_PULL,)))
        self.assertIsNotNone(policy.refusal('worker', want))        # not on a record it holds

    def test_the_guards_reader_reads_the_flags_as_a_scope_field(self):
        words = [(w, True) for w in ('set', 'OPEN', '--drop-scope', 'kit/a.py', '--add-scope', 'x.py')]
        got = policy.read_argv(words)
        self.assertEqual(got.given['fields'], ['scope', 'scope'])
        self.assertNotIn(policy.UNKNOWN, got.given)


class SharedPathsCli(unittest.TestCase):
    """Through tools/backlog.py on a ref store: `next` and `pull` print the share, `check`
    refuses a glob or a folder in the list."""
    setUp_cli = test_cli.Cli.setUp
    run_tool = test_cli.Cli.run_tool
    ok = test_cli.Cli.ok

    def setUp(self):
        self.setUp_cli()
        backend = store_ref.RefBackend(self.repo.root, 'origin', sstore.STORE_REF, sstore.STORE_REF)
        snap = sstore.Store(backend, rmod.Rules()).load()
        backend.publish(snap, {
            'HOLD': record_text(id='HOLD', priority='2', priority_by='agent', state='pulled',
                                pulled_at=TODAY, pulled_by='tools/hold', scope=LIST),
            'AAA': record_text(id='AAA', priority='2', priority_by='agent', scope='docs/**'),
        }, 'seed\n')
        self.repo.git('branch', 'tools/hold')
        self.repo.git('branch', 'tools/take')

    def test_next_and_pull_print_the_share(self):
        # The holder's branch has changed the listed file, so the fold checks of `next` and
        # `pull` (_offer_folds, _pull_fold_hits) see it too, and exempt it as the scope check does.
        self.repo.git('checkout', '-q', 'tools/hold')
        self.repo.write(LIST, 'one line\n')
        self.repo.git('add', '-A')
        self.repo.git('commit', '-q', '-m', 'work on tools/hold')
        self.repo.git('checkout', '-q', '-f', 'main')
        self.assertIn('passed over AAA', self.ok('next'))
        kit_json_ref(self.repo, {'backlog': {'shared_paths': [LIST]}})
        out = self.ok('next')
        self.assertNotIn('passed over AAA', out)
        self.assertIn('    shares %s with HOLD (shared path)' % LIST, out)
        rc, out = self.run_tool('--as', 'tools/take', 'pull', 'AAA')
        self.assertEqual(rc, 0, out)
        self.assertIn('shares %s with HOLD (shared path)' % LIST, out)
        self.assertIn('pulled_by: tools/take', self.ok('show', 'AAA'))

    def test_check_reports_an_unreadable_config_as_one_fail_and_the_rest(self):
        wt = self.repo.worktree('wt', branch='tools/wt')
        # The main checkout's file now fails to load; the worktree's own is fine.
        self.repo.write('.kit.json', json.dumps({'backlog': {'store': 'ref', 'cap': 0}}) + '\n')
        rc, out, err = inproc.run_main(test_cli.BACKLOG.main, ['-C', wt, 'check'], self.env, wt)
        out += err
        self.assertEqual(rc, 1, out)
        self.assertNotIn('ERROR', out)
        self.assertIn('blocked_on', out)                # the other results still print
        fails = [l for l in out.splitlines() if l.startswith('    FAIL')]
        self.assertEqual(len(fails), 1, out)
        self.assertIn('.kit.json "backlog".shared_paths:0 cannot read: ', fails[0])
        self.assertTrue(out.rstrip().endswith('RED'), out)

    def test_check_refuses_a_glob_or_a_folder_without_its_slash(self):
        self.repo.write('docs/layer.md', 'one line\n')
        kit_json_ref(self.repo, {'backlog': {'shared_paths': ['docs/**', 'docs']}})
        rc, out = self.run_tool('check')
        self.assertEqual(rc, 1, out)
        self.assertIn('`docs/**` is a glob', out)
        self.assertIn('`docs` is a folder: write it `docs/`', out)
        self.assertIn('passed over AAA', self.ok('next'))     # neither exempts anything
        for entry in (LIST, 'docs/'):
            with self.subTest(entry=entry):
                kit_json_ref(self.repo, {'backlog': {'shared_paths': [entry]}})
                rc, out = self.run_tool('check')
                self.assertEqual(rc, 0, out)
                self.assertIn('shared paths', out)

    def test_a_shared_folder_frees_next_and_pull_against_a_changed_file_in_it(self):
        # HOLD's branch changed a file in the folder, so the fold checks read it too.
        self.repo.git('checkout', '-q', 'tools/hold')
        self.repo.write(LIST, 'one line\n')
        self.repo.git('add', '-A')
        self.repo.git('commit', '-q', '-m', 'work on tools/hold')
        self.repo.git('checkout', '-q', '-f', 'main')
        kit_json_ref(self.repo, {'backlog': {'shared_paths': ['docs/']}})
        out = self.ok('next')
        self.assertNotIn('passed over AAA', out)
        self.assertIn('    shares docs/** with HOLD (shared path)', out)     # AAA's member is in it
        rc, out = self.run_tool('--as', 'tools/take', 'pull', 'AAA')
        self.assertEqual(rc, 0, out)
        self.assertIn('pulled_by: tools/take', self.ok('show', 'AAA'))


# --- the indexed collision and complement against the pairwise code they replaced ------------

GEN_TOPS = ('brain', 'node', 'docs', 'kit')
GEN_TREE = ['%s/s%d/t%d/f%d.py' % (t, i, j, k)
            for t in GEN_TOPS for i in range(5) for j in range(4) for k in range(6)]


def pairwise_pull_warnings(subjects, shared):
    """check_pull_records' warning loop as it was before scope.pull_collisions: the oracle."""
    warned = []
    for i, a in enumerate(subjects):
        for b in subjects[i + 1:]:
            try:
                why = None
                if smod.scopes_collide(b.all('scope'), a.all('scope'), shared):
                    hit = smod.colliding_pairs(b.all('scope'), a.all('scope'), shared)
                    why = 'scope %s collides with %s' % hit[0]
            except smod.UndecidableScope as exc:
                why = 'the scope comparison could not be decided, so it is a collision: %s' % exc
            if why:
                warned.append((b.path, b.line_of('scope'), 'in flight alongside `%s`, and its %s'
                               % (a.id, why)))
    return warned


def walk_complement(member, removed, tree, cap=smod.COMPLEMENT_CAP):
    """scope.complement as it was before its removed-path index: the oracle."""
    err = smod.scope_member_error(member, tab_ok=True)
    if err is not None:
        raise smod.UndecidableScope('%s: %s' % (member, err))
    for r in removed:
        err = ('a glob, not a path' if r.endswith(smod.GLOB_SUFFIX)
               else smod.path_shape_error(r, 'removed path', tab_ok=True, comma_ok=True))
        if err is not None:
            raise smod.UndecidableScope('%s: %s' % (r, err))
    base = smod.member_base(member)
    if member == smod.NONE or not any(smod.paths_related(base, r) for r in removed):
        return [member]
    below = base + '/'
    under = [p for p in tree if smod.paths_related(base, p)]
    if not under or any(not smod.path_within(base, p) for p in under):
        return None
    if not member.endswith(smod.GLOB_SUFFIX) and not any(p.startswith(below) for p in tree):
        return None
    out = []

    def descend(prefix):
        names = {}
        for p in tree:
            if p.startswith(prefix + '/'):
                head, _, rest = p[len(prefix) + 1:].partition('/')
                names[head] = names.get(head, False) or bool(rest)
        for name in sorted(names):
            path = prefix + '/' + name
            if names[name]:
                if any(smod.paths_related(path, r) for r in removed):
                    descend(path)
                else:
                    out.append(path + smod.GLOB_SUFFIX)
            elif not any(smod.paths_related(path, r) for r in removed):
                out.append(path)
            if len(out) > cap:
                return
    descend(base)
    return None if len(out) > cap else sorted(out)


def gen_member(rnd):
    t, i, j = rnd.choice(GEN_TOPS), rnd.randrange(5), rnd.randrange(4)
    return rnd.choice([
        '%s/s%d/t%d/f%d.py' % (t, i, j, rnd.randrange(6)), '%s/s%d/t%d/**' % (t, i, j),
        '%s/s%d' % (t, i), '%s/s%d/**' % (t, i), '%s/**' % t, t, '%s/S%d/**' % (t.title(), i),
        'none', LIST, 'docs/a\tb.md', 'docs/a\tb.md/**', '*.java', 'a/[x].py', 'kit/x,y.py'])


class IndexedCollisionsMatchPairwise(unittest.TestCase):
    """check_pull_records (scope.pull_collisions) gives the warnings the pairwise loop gave, in
    order, on generated stores with broad `**` globs, bare folders, files, letter case, tabs,
    `none`, shared paths, unreadable members anywhere in a set and empty sets."""

    def test_generated_stores(self):
        for seed in range(12):
            rnd = random.Random(seed)
            recs = []
            for n in range(30):
                size = rnd.choice([0, 1, 1, 2, 3, 5, 8])
                scope = [gen_member(rnd) for _ in range(size)]
                if rnd.random() < 0.7:          # most records read cleanly
                    scope = [m for m in scope if smod.scope_member_error(m, True) is None]
                over = dict(scope=scope) if scope else dict(drop=('scope',))
                recs.append(priced('G%02d' % n, state='pulled', pulled_at=TODAY,
                                   pulled_by='kit/g%d' % (n % 4), **over))
            s = osnap(*recs)
            subjects = [r for r in s.readable if r.get('state') == 'pulled']
            for shared in ((), SHARED):
                with self.subTest(seed=seed, shared=shared):
                    got = [(f.path, f.line, f.message)
                           for f in checkmod.check_pull_records(s, shared).warnings]
                    self.assertEqual(got, pairwise_pull_warnings(subjects, shared))
                    self.assertTrue(got)


class WritesSkipTheCollisionWarnings(unittest.TestCase):
    """A write's check (check.fail_findings) leaves out the colliding-scope pass, which makes
    WARNs only: every FAIL `check` reports is still there, and `check` still warns."""

    def test_a_write_keeps_every_fail_and_check_keeps_the_warnings(self):
        s = osnap(pulled('ONE', 'kit/a.py', by='kit/one'), pulled('TWO', 'kit/**', by='kit/two'),
                  rec('BAD', state='pulled', pulled_at=TODAY, pulled_by='kit/bad',
                      scope='kit/b.py'))
        results = checkmod.check_store(s)
        fails = [f for r in results for f in r.findings]
        self.assertIn('BAD', ' '.join(f.path for f in fails if f.check == checkmod.PULL_RECORDS))
        self.assertEqual(len({r.name: r for r in results}[checkmod.PULL_RECORDS].warnings), 2)
        with mock.patch.object(smod, 'pull_collisions',
                               side_effect=AssertionError('a write ran the collision pass')):
            self.assertEqual(checkmod.fail_findings(s), fails)


class IndexedComplementMatchesWalk(unittest.TestCase):
    """scope.complement with its removed-path and child index returns what the tree walk did,
    on a generated tree with broad members and large removed sets, the cap included."""

    def test_generated_trees(self):
        rnd = random.Random(3)
        members = ['brain/**', 'brain', 'brain/s1/**', 'brain/s1', 'node/s2/t3/f1.py',
                   'Brain/**', 'kit/s0/t0/**', 'docs/**', 'none']
        removals = [[], ['elsewhere/x.py'], ['brain/s1/t2/f3.py'],
                    [p for p in GEN_TREE if p.startswith('brain/s1/')],
                    [p for p in GEN_TREE if p.startswith('brain/') and not p.startswith('brain/s4')],
                    [p for p in GEN_TREE if p.startswith('brain/')], ['BRAIN/s0/t0/f0.py']]
        removals += [rnd.sample(GEN_TREE, k) for k in (5, 40, 200)]
        for member in members:
            for removed in removals:
                for cap in (1, smod.COMPLEMENT_CAP, 1000):
                    with self.subTest(member=member, removed=len(removed), cap=cap):
                        self.assertEqual(smod.complement(member, removed, GEN_TREE, cap),
                                         walk_complement(member, removed, GEN_TREE, cap))


if __name__ == '__main__':
    unittest.main()
