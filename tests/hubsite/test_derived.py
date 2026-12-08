"""kitlib.hubsite.derived: notices, repos, usage and agents are read from their source on every call,
stored nowhere, and nothing is written. Temp folders and fakes only."""
import datetime
import json
import os
import shutil
import tempfile
import unittest
from unittest import mock

from kitlib.hubsite import derived

UTC = datetime.timezone.utc
CLOCK = lambda: '2026-01-02T03:04:05+00:00'      # noqa: E731


def snapshot(root):
    out = {}
    for dp, _d, fs in os.walk(root):
        for f in fs:
            p = os.path.join(dp, f)
            with open(p, 'rb') as fh:
                out[p] = (fh.read(), os.path.getmtime(p))
    return out


class Tmp(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)

    def put(self, rel, text, binary=False):
        p = os.path.join(self.d, *rel.split('/'))
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, 'w', encoding='utf-8') as f:
            f.write(text)
        return p


class NoticesTests(Tmp):
    def doc(self, run, phase, at):
        return json.dumps({'id': 'L-%s-%s' % (run, phase), 'title': 't', 'at': at,
                           'kind': 'lock-window', 'run': run, 'phase': phase})

    def test_new_lock_notice_file_appears_with_no_other_tool_run(self):
        notices = os.path.join(self.d, 'n')
        self.assertEqual(derived.notices(notices), [])         # folder not there yet
        os.makedirs(notices)
        self.assertEqual(derived.notices(notices), [])
        self.put('n/r1-start.json', self.doc('r1', 'start', '2026-01-01T10:00:00Z'))
        self.assertEqual([n['id'] for n in derived.notices(notices)], ['L-r1-start'])
        self.put('n/r1-end.json', self.doc('r1', 'end', '2026-01-01T11:00:00Z'))
        self.assertEqual([n['id'] for n in derived.notices(notices)], ['L-r1-start', 'L-r1-end'])

    def test_oldest_first_and_bad_files_skipped(self):
        self.put('n/b-start.json', self.doc('b', 'start', '2026-01-02T00:00:00Z'))
        self.put('n/a-start.json', self.doc('a', 'start', '2026-01-01T00:00:00Z'))
        self.put('n/half.json', '{"id": "L-x')
        self.put('n/noid.json', '{"title": "x"}')
        self.put('n/note.txt', 'not json')
        self.put('n/posted/old-start.json', self.doc('old', 'start', '2025-01-01T00:00:00Z'))
        got = derived.notices(os.path.join(self.d, 'n'))
        self.assertEqual([n['id'] for n in got], ['L-a-start', 'L-b-start'])

    def test_notice_by_id_and_unset_folder(self):
        self.put('n/a-start.json', self.doc('a', 'start', '2026-01-01T00:00:00Z'))
        n = os.path.join(self.d, 'n')
        self.assertEqual(derived.notice(n, 'L-a-start')['run'], 'a')
        self.assertIsNone(derived.notice(n, 'L-zzz-start'))
        self.assertEqual(derived.notices(None), [])

    def test_reading_writes_nothing(self):
        self.put('n/a-start.json', self.doc('a', 'start', '2026-01-01T00:00:00Z'))
        before = snapshot(self.d)
        derived.notices(os.path.join(self.d, 'n'))
        self.assertEqual(snapshot(self.d), before)
        self.assertFalse(os.path.exists(os.path.join(self.d, 'n', 'posted')))


class ReposTests(unittest.TestCase):
    CFG = {'sessions_file': 'S:/sessions.json', 'repos': ['Zeta']}
    READ = staticmethod(lambda p: json.dumps({'a': {'repo': 'alpha'}, 'b': {'repo': 'Beta'}}))

    def call(self, stored=(), cfg=None):
        return derived.repos(cfg or self.CFG, stored, read=self.READ,
                             toplevel=lambda d: None, kit_dir='K')

    def test_names_from_known_repos_with_no_aliases(self):
        self.assertEqual(self.call(), [{'name': 'alpha', 'aliases': []},
                                       {'name': 'Beta', 'aliases': []},
                                       {'name': 'Zeta', 'aliases': []}])

    def test_aliases_joined_by_name_ignoring_case_and_unknown_stored_repo_kept(self):
        got = self.call([{'name': 'beta', 'aliases': ['b', 'bb', 'b']},
                         {'name': 'Gamma', 'aliases': ['g']},
                         {'name': 'alpha', 'aliases': 'oops'}, 'junk', {'aliases': ['x']}])
        self.assertEqual(got, [{'name': 'alpha', 'aliases': []},
                               {'name': 'Beta', 'aliases': ['b', 'bb']},
                               {'name': 'Gamma', 'aliases': ['g']},
                               {'name': 'Zeta', 'aliases': []}])

    def test_config_errors_propagate(self):
        with self.assertRaises(KeyError):
            derived.repos({}, read=self.READ)


class _UsEastern(datetime.tzinfo):
    """US Eastern rules without an IANA database (the kit is stdlib-only): -04:00 from the 2nd Sunday
    of March 02:00 to the 1st Sunday of November 02:00 local, else -05:00; PEP 495 folds."""
    H = datetime.timedelta(hours=1)

    @staticmethod
    def _sunday(year, month, nth):
        first = datetime.datetime(year, month, 1)
        return first + datetime.timedelta(days=(6 - first.weekday()) % 7 + 7 * (nth - 1))

    def _edges(self, year):
        return (self._sunday(year, 3, 2).replace(hour=2),            # wall clock, standard time
                self._sunday(year, 11, 1).replace(hour=1))           # the repeated hour starts here

    def utcoffset(self, dt):
        start, amb = self._edges(dt.year)
        n = dt.replace(tzinfo=None)
        dst = start <= n < amb or (amb <= n < amb + self.H and not dt.fold)
        return datetime.timedelta(hours=-4 if dst else -5)

    def dst(self, dt):
        return self.utcoffset(dt) + datetime.timedelta(hours=5)

    def tzname(self, dt):
        return 'EDT' if self.dst(dt) else 'EST'

    def fromutc(self, dt):
        start, amb = self._edges(dt.year)
        u = dt.replace(tzinfo=None)
        start_utc, end_utc = start + 5 * self.H, amb + 5 * self.H     # end: 02:00 EDT = 06:00Z
        if start_utc <= u < end_utc:
            return (u - 4 * self.H).replace(tzinfo=self)
        return (u - 5 * self.H).replace(tzinfo=self, fold=int(end_utc <= u < end_utc + self.H))


class UsageTests(unittest.TestCase):
    LINES = ['account 1: five_hour=40% (resets Sun 10:00)  seven_day=71% (resets Mon 09:00)  [updated 3 min ago]',
             'account 2: no usage file',
             'current account: 1',
             'account codex: five_hour=reset  seven_day=12% (resets Tue 09:00)  [updated 5 min ago]']

    def test_parsed_accounts(self):
        got = derived.usage(lambda: self.LINES, CLOCK, tz=UTC)
        self.assertTrue(got['available'])
        self.assertEqual(got['accounts'], {
            '1': {'five': 40, 'week': 71, 'age': 3, 'stale': False, 'missing': False,
                  'five_reset': '2026-01-04T10:00:00+00:00', 'week_reset': '2026-01-05T09:00:00+00:00'},
            '2': {'five': None, 'week': None, 'age': None, 'stale': True, 'missing': True},
            'codex': {'five': 0, 'week': 12, 'age': 5, 'stale': False, 'missing': False,
                      'week_reset': '2026-01-06T09:00:00+00:00'}})
        self.assertEqual(got['as_of'], CLOCK())

    def test_stale_missing_and_unknown_readings_reach_the_hub_from_the_files(self):
        # End to end: usage-status.json files -> kitlib.launcher.usage lines -> parse_usage -> the hub view.
        import datetime
        from kitlib.launcher import usage as launcher_usage
        from tests.launcher.fakes import NOW, Home
        h = Home(self, accounts=('1', '2', '3', '4'))
        day = datetime.timedelta(days=1)
        h.usage('1', week=(98, NOW + day), updated=NOW - datetime.timedelta(minutes=3735))   # five_hour null
        h.usage('2', five=(8, NOW + day / 8), week=(18, NOW + 5 * day))
        h.usage('3', five=(70, NOW - day), week=(None, NOW + day), updated=NOW - datetime.timedelta(minutes=668))
        got = derived.usage(lambda: launcher_usage.report(h.settings, NOW), lambda: NOW.isoformat())
        self.assertTrue(got['available'])
        acc = {n: {k: v for k, v in a.items() if not k.endswith('_reset')} for n, a in got['accounts'].items()}
        iso = lambda d: d.isoformat()      # noqa: E731
        self.assertEqual({n: {k: v for k, v in a.items() if k.endswith('_reset')} for n, a in got['accounts'].items() if n != 'codex'},   # codex: the machine's own
                         {'1': {'week_reset': iso(NOW + day)},
                          '2': {'five_reset': iso(NOW + day / 8), 'week_reset': iso(NOW + 5 * day)},
                          '3': {}, '4': {}})   # 3: week has no percentage, so no time
        self.assertEqual(acc['1'], {'five': None, 'week': 98, 'age': 3735, 'stale': True, 'missing': False})
        self.assertEqual(acc['2'], {'five': 8, 'week': 18, 'age': 0, 'stale': False, 'missing': False})
        self.assertEqual(acc['3'], {'five': 0, 'week': None, 'age': 668, 'stale': True, 'missing': False})
        self.assertEqual(acc['4'], {'five': None, 'week': None, 'age': None, 'stale': True, 'missing': True})

    def test_next_resets_are_the_next_occurrence_after_as_of_in_utc(self):
        # CLOCK is Fri 2026-01-02 03:04 (+00:00). Sun 10:00 is 2026-01-04, Mon 09:00 is 2026-01-05, Tue 09:00 is 2026-01-06.
        acc = derived.usage(lambda: self.LINES, CLOCK, tz=UTC)['accounts']
        self.assertEqual((acc['1']['five_reset'], acc['1']['week_reset']),
                         ('2026-01-04T10:00:00+00:00', '2026-01-05T09:00:00+00:00'))
        self.assertEqual(acc['codex']['week_reset'], '2026-01-06T09:00:00+00:00')

    def test_a_window_with_no_reset_time_has_none_never_a_guess(self):
        acc = derived.usage(lambda: self.LINES, CLOCK, tz=UTC)['accounts']
        self.assertNotIn('five_reset', acc['codex'])           # five_hour=reset: no time printed
        self.assertFalse({'five_reset', 'week_reset'} & set(acc['2']))   # no usage file
        lines = ['account 3: five_hour=?  seven_day=50% (resets Mon 09:00)  [updated ? min ago]']
        got = derived.usage(lambda: lines, CLOCK, tz=UTC)['accounts']['3']
        self.assertEqual((got.get('five_reset'), got.get('week_reset')), (None, '2026-01-05T09:00:00+00:00'))

    def test_a_reset_within_the_current_minute_is_not_pushed_a_week_on(self):
        clock = lambda: '2026-01-02T10:00:30+00:00'       # noqa: E731   Fri 10:00:30
        lines = ['account 1: five_hour=10% (resets Fri 10:00)  seven_day=1% (resets Fri 10:00)  [updated 1 min ago]']
        got = derived.usage(lambda: lines, clock, tz=UTC)['accounts']['1']
        self.assertEqual(got['five_reset'], '2026-01-02T10:00:00+00:00')

    def test_resets_across_a_clock_change_are_not_an_hour_off(self):
        ny = _UsEastern()
        def reset(as_of, text):
            lines = ['account 1: five_hour=10%% (resets %s)  seven_day=1%% (resets %s)  [updated 1 min ago]' % (text, text)]
            return derived.usage(lambda: lines, lambda: as_of, tz=ny)['accounts']['1']['five_reset']
        # Fall back (2026-11-01 02:00 EDT -> 01:00 EST): the second 01:30 is 06:30Z, 45 minutes on.
        self.assertEqual(reset('2026-11-01T01:45:00-04:00', 'Sun 01:30'), '2026-11-01T06:30:00+00:00')
        # ... and the first 01:30 (05:30Z) while it is still to come.
        self.assertEqual(reset('2026-11-01T01:15:00-04:00', 'Sun 01:30'), '2026-11-01T05:30:00+00:00')
        # Across the change: Sat evening to Sun 09:00 EST is 14:00Z (not 13:00Z).
        self.assertEqual(reset('2026-10-31T20:00:00-04:00', 'Sun 09:00'), '2026-11-01T14:00:00+00:00')
        # Spring forward (2026-03-08 02:00 EST -> 03:00 EDT): Sun 09:00 is EDT, 13:00Z.
        self.assertEqual(reset('2026-03-07T20:00:00-05:00', 'Sun 09:00'), '2026-03-08T13:00:00+00:00')
        self.assertEqual(reset('2026-03-08T01:45:00-05:00', 'Sun 03:30'), '2026-03-08T07:30:00+00:00')

    def test_no_source_is_not_available(self):
        got = derived.usage(None, CLOCK)
        self.assertFalse(got['available'])
        self.assertIn('no launcher', got['reason'])
        self.assertNotIn('accounts', got)

    def test_source_that_fails_or_prints_nothing_is_not_available(self):
        def boom():
            raise OSError('disk gone')
        self.assertIn('disk gone', derived.usage(boom, CLOCK)['reason'])
        self.assertFalse(derived.usage(lambda: ['current account: unknown'], CLOCK)['available'])
        only = derived.usage(lambda: ['account 2: no usage file'], CLOCK)       # listed as missing, not dropped
        self.assertEqual(only['accounts']['2']['missing'], True)


class AgentsTests(Tmp):
    def test_agents_from_frontmatter(self):
        self.put('a/worker.md', '---\nname: worker\ndescription: Does work.\nmodel: sonnet\neffort: medium\n---\nbody\n')
        self.put('a/lander.md', '---\nname: lander\ndescription: Lands.\nmodel: haiku\n---\nbody\n')
        self.put('a/bare.md', 'no frontmatter\n')
        self.put('a/readme.txt', 'ignored')
        got = derived.agents(os.path.join(self.d, 'a'))
        self.assertTrue(got['available'])
        self.assertEqual(got['agents'], [
            {'name': 'bare', 'description': '', 'model': '', 'effort': '-'},
            {'name': 'lander', 'description': 'Lands.', 'model': 'haiku', 'effort': '-'},
            {'name': 'worker', 'description': 'Does work.', 'model': 'sonnet', 'effort': 'medium'}])

    def test_missing_folder_is_not_available(self):
        got = derived.agents(os.path.join(self.d, 'nope'))
        self.assertFalse(got['available'])
        self.assertIn('reason', got)

    def test_the_server_reads_the_selected_hosts_rendered_agents(self):
        from kitlib.host import registry
        from kitlib.hubsite import servesources
        for name in registry.names():
            with self.subTest(host=name):
                want = os.path.join(servesources.kitroot.root(), os.path.normpath(registry.host(name).shell), 'agents')
                self.assertEqual(servesources.agents_dir({registry.ENV: name}), want)
        default = registry.host(registry.default()).shell
        got = derived.agents(servesources.agents_dir({}))
        self.assertTrue(got['available'], (default, got))
        self.assertIn('worker', [a['name'] for a in got['agents']])
        self.assertIsNone(servesources.agents_dir({registry.ENV: 'no-such-host'}))


class SkillsTests(Tmp):
    def tree(self):
        self.put('s/builder/SKILL.md', '---\nname: builder\ndescription: Builds.\n---\n\n# Builder\n\nStep one.\n')
        self.put('s/bare/SKILL.md', 'no frontmatter\n')
        self.put('s/builder/extra.md', 'not a skill file')
        self.put('s/stray.txt', 'a file, not a skill folder')
        os.makedirs(os.path.join(self.d, 's', 'empty'))
        self.put('p/art/SKILL.md', '---\nname: art\ndescription: Draws.\n---\n\nDraw.\n')
        self.put('p/builder/SKILL.md', '---\nname: builder\ndescription: The second.\n---\n\nNo.\n')
        return [(os.path.join(self.d, 's'), 'content/skills'),
                (os.path.join(self.d, 'p'), 'content/packs/creative/skills')]

    def test_the_list_is_every_folders_names_descriptions_and_sources_with_no_body(self):
        got = derived.skills(self.tree())
        self.assertTrue(got['available'])
        self.assertEqual(got['skills'], [
            {'name': 'art', 'description': 'Draws.', 'source': 'content/packs/creative/skills/art/SKILL.md'},
            {'name': 'bare', 'description': '', 'source': 'content/skills/bare/SKILL.md'},
            {'name': 'builder', 'description': 'Builds.', 'source': 'content/skills/builder/SKILL.md'}])

    def test_one_skill_has_its_body_and_only_a_listed_name_is_read(self):
        dirs = self.tree()
        got = derived.skill(dirs, 'builder')
        self.assertEqual((got['name'], got['description']), ('builder', 'Builds.'))   # the first folder's
        self.assertEqual(got['body'].replace('\r\n', '\n'), '# Builder\n\nStep one.')
        self.assertEqual(derived.skill(dirs, 'bare')['body'], 'no frontmatter')
        self.assertEqual(derived.skill(dirs, 'art')['body'].replace('\r\n', '\n'), 'Draw.')
        self.assertEqual(derived.skill_source(dirs, 'art')['name'], 'art')
        self.put('secret/SKILL.md', 'outside')
        for bad in ('empty', 'nope', '..', '../secret', '..' + os.sep + 'secret', 's', 'stray.txt', '', None, 7):
            with self.subTest(name=bad):
                self.assertIsNone(derived.skill(dirs, bad))
                self.assertIsNone(derived.skill_source(dirs, bad))
        self.assertIsNone(derived.skill([(os.path.join(self.d, 'nope'), 'content/skills')], 'builder'))

    def test_no_folder_that_can_be_listed_is_not_available(self):
        for dirs in ([(os.path.join(self.d, 'nope'), 'content/skills')], [], None):
            with self.subTest(dirs=dirs):
                got = derived.skills(dirs)
                self.assertFalse(got['available'])
                self.assertIn('reason', got)
        got = derived.skills([(os.path.join(self.d, 'nope'), 'content/skills')] + self.tree()[1:])
        self.assertEqual([s['name'] for s in got['skills']], ['art', 'builder'])

    def test_the_server_reads_the_kits_skill_folders_never_a_rendered_copy(self):
        from kitlib import content
        from kitlib.hubsite import servesources
        root = servesources.kitroot.root()
        dirs = servesources.skills_dirs()
        self.assertEqual(dirs, tuple((os.path.join(root, *rel.split('/')), rel)
                                     for rel, _pack in content.skill_folders(root)))
        self.assertEqual(dirs[:2], ((os.path.join(root, 'content', 'skills'), 'content/skills'),
                                    (os.path.join(root, 'content', 'packs', 'creative', 'skills'),
                                     'content/packs/creative/skills')))
        got = derived.skills(dirs)
        self.assertTrue(got['available'], got)
        by = {s['name']: s for s in got['skills']}
        self.assertEqual(sorted(by['builder']), ['description', 'name', 'source'])
        self.assertTrue(by['builder']['description'])
        self.assertEqual(by['specialty-sound']['source'], 'content/packs/creative/skills/specialty-sound/SKILL.md')
        one = derived.skill(dirs, 'builder')
        self.assertTrue(one['body'].startswith('# Builder'))
        self.assertNotIn('name: builder', one['body'])


class LintRunsTests(Tmp):
    """derived.lint_runs: each repository's last maintenance lint run and its skip marker, from
    <lint_dir>/<repo>/ (KIT-HUB-FINDINGS-LINT-RUNS); what is on disk never makes it raise."""
    SKIP = {'reason': 'busy', 'at': '2026-01-09T03:00:00Z', 'code': 3}

    def run_file(self, repo, run):
        return self.put('%s/result.json' % repo, run if isinstance(run, str) else json.dumps(run))

    def test_a_run_shows_its_start_and_ledger_and_a_marker_shows_beside_it(self):
        led = {'stale_cites': 1, 'superseded': 0}
        self.run_file('kit', {'repo': 'kit', 'started': '2026-01-02T03:04:05Z', 'ledger': led,
                              'findings': []})
        self.put('Alpha/skipped.json', json.dumps(self.SKIP))
        self.assertEqual(derived.lint_runs(self.d), [
            {'repo': 'Alpha', 'started': None, 'ledger': None, 'skip': self.SKIP},
            {'repo': 'kit', 'started': '2026-01-02T03:04:05Z', 'ledger': led, 'skip': None}])

    def test_wrong_types_read_as_none(self):
        self.run_file('kit', {'repo': 5, 'started': 7, 'ledger': [1]})
        self.assertEqual(derived.lint_runs(self.d),
                         [{'repo': 'kit', 'started': None, 'ledger': None, 'skip': None}])

    def test_nothing_readable_is_no_run_and_never_an_error(self):
        self.assertEqual(derived.lint_runs(None), [])
        self.assertEqual(derived.lint_runs(''), [])
        self.assertEqual(derived.lint_runs(os.path.join(self.d, 'missing')), [])
        self.assertEqual(derived.lint_runs(self.put('a-file', 'x')), [])      # not a folder
        self.run_file('garbage', '{not json')
        self.run_file('list', '[1, 2]')
        os.makedirs(os.path.join(self.d, 'dir', 'result.json'))             # a folder by its name
        self.put('badskip/skipped.json', '{"reason": 3}')
        self.put('stray.txt', 'not a repo folder')
        os.makedirs(os.path.join(self.d, 'empty'))
        self.assertEqual(derived.lint_runs(self.d), [])

    def test_an_unreadable_folder_is_no_run(self):
        self.run_file('kit', {'repo': 'kit'})
        with mock.patch.object(derived.os, 'listdir', side_effect=PermissionError('denied')):
            self.assertEqual(derived.lint_runs(self.d), [])


if __name__ == '__main__':
    unittest.main()
