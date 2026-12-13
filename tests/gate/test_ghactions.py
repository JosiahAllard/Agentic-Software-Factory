"""kitlib.gate.ghactions: the GitHub Actions side of `gate.py external`, against a temp repository
and an injected gh answer function (FakeGh), never the network."""
import io
import json
import re
import subprocess
import unittest
import zipfile
from unittest import mock

from kitlib.gate import ghactions as gha
from tests import gitfixture

URL = 'https://github.com/o/r.git'
REPO = 'o/r'
BRANCH = 'kit/x'
WORKFLOW_TEXT = 'on: push\n'


def zip_of(files):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w') as z:
        for name, data in files.items():
            z.writestr(name, data)
    return buf.getvalue()


class FakeGh(object):
    """The gh answer function: runs, each attempt's jobs, each run's artifacts and each
    artifact's zip, as GitHub's REST API gives them; every path asked is kept in `asked`.
    `more_runs`: runs past this page, added to the runs list's total_count."""

    def __init__(self):
        self.runs, self.jobs, self.artifacts, self.zips, self.asked = [], {}, {}, {}, []
        self.more_runs = 0

    def add_run(self, run_id, sha, branch=BRANCH, event='push', status='completed',
                conclusion='success', attempt=1, repo=REPO, head_repo=None, path=gha.WORKFLOW,
                jobs=None):
        """A run whose every attempt but the last has a failed `gate` job (unless `jobs` gives
        {attempt: [jobs]}) and whose last attempt's jobs follow `conclusion`."""
        self.runs.append({
            'id': run_id, 'head_sha': sha, 'head_branch': branch, 'event': event,
            'status': status, 'conclusion': conclusion if status == 'completed' else None,
            'run_attempt': attempt, 'path': path,
            'html_url': 'https://github.com/%s/actions/runs/%d' % (REPO, run_id),
            'repository': {'full_name': repo},
            'head_repository': {'full_name': head_repo or repo}})
        for n in range(1, attempt + 1):
            last = n == attempt
            c = conclusion if last else 'failure'
            self.jobs[(run_id, n)] = (jobs or {}).get(n, [job(c)])

    def add_record(self, run_id, sha, record=None, art_id=None, expired=False, files=None,
                   size=None, listed_under=None):
        """Run `run_id`'s artifact holding `record`; `listed_under`: the run whose artifacts
        endpoint lists it (its own by default), as a wrong answer would."""
        art_id = art_id or run_id * 10
        data = zip_of(files if files is not None else {
            sha + '.json': json.dumps(record if record is not None else {'commit': sha})})
        self.artifacts.setdefault(listed_under or run_id, []).append({
            'id': art_id, 'name': gha.ARTIFACT, 'expired': expired,
            'size_in_bytes': len(data) if size is None else size,
            'workflow_run': {'id': run_id}})
        self.zips[art_id] = data

    def __call__(self, path):
        self.asked.append(path)
        m = re.fullmatch(r'repos/o/r/actions/workflows/kit-gate\.yml/runs\?head_sha=(\w+)'
                         r'&per_page=100', path)
        if m:
            runs = [r for r in self.runs if r['head_sha'] == m.group(1)]
            return json.dumps({'total_count': len(runs) + self.more_runs,
                               'workflow_runs': runs}).encode()
        m = re.fullmatch(r'repos/o/r/actions/runs/(\d+)/attempts/(\d+)/jobs\?per_page=100', path)
        if m:
            return json.dumps({'jobs': self.jobs.get((int(m.group(1)), int(m.group(2))), [])}
                              ).encode()
        m = re.fullmatch(r'repos/o/r/actions/runs/(\d+)/artifacts\?name=kit-gate-ok'
                         r'&per_page=100', path)
        if m:
            return json.dumps({'artifacts': self.artifacts.get(int(m.group(1)), [])}).encode()
        m = re.fullmatch(r'repos/o/r/actions/artifacts/(\d+)/zip', path)
        if m and int(m.group(1)) in self.zips:
            return self.zips[int(m.group(1))]
        raise gha.GhError('gh api %s exited 1: HTTP 404' % path)


def job(conclusion='success', name=gha.JOB, step=gha.STEP, step_conclusion=None):
    return {'name': name, 'conclusion': conclusion,
            'steps': [{'name': 'checkout', 'conclusion': 'success'},
                      {'name': step, 'conclusion': step_conclusion or conclusion}]}


class ActionsRepo(object):
    """A temp repository whose origin is URL and whose origin/main holds the workflow, with a
    branch BRANCH one commit on: `tip`."""

    def __init__(self, case, workflow=True):
        self.repo = gitfixture.TempRepo()
        case.addCleanup(self.repo.cleanup)
        r = self.repo
        r.git('remote', 'add', 'origin', URL)
        if workflow:
            r.write(gha.WORKFLOW, WORKFLOW_TEXT)
            r.commit('workflow', gha.WORKFLOW)
        self.main = r.head()
        r.git('update-ref', 'refs/remotes/origin/main', self.main)
        r.git('checkout', '-q', '-b', BRANCH)
        r.write('a.txt', 'a\n')
        self.tip = r.commit('work', 'a.txt')
        self.root = r.root


class Basics(unittest.TestCase):

    def test_repo_of_takes_only_github_owner_repo(self):
        self.assertEqual(gha.repo_of('git@github.com:o/r.git'), 'o/r')
        self.assertEqual(gha.repo_of('https://github.com/o/r'), 'o/r')
        for url in ('https://gitlab.com/o/r', 'https://gitlab.com/g/s/r', 'Z:/x/r', None,
                    'https://github.com/o'):
            with self.subTest(url=url):
                self.assertIsNone(gha.repo_of(url))

    def test_gh_env_drops_gh_host_and_gh_repo(self):
        env = gha.gh_env({'GH_HOST': 'evil.example', 'GH_REPO': 'x/y', 'PATH': 'p',
                          'GH_TOKEN': 't'})
        self.assertEqual(env, {'PATH': 'p', 'GH_TOKEN': 't'})

    def test_gh_api_names_the_host_and_runs_with_that_env(self):
        seen = {}

        def fake_run(argv, **kw):
            seen.update(argv=argv, env=kw['env'], timeout=kw['timeout'])
            return subprocess.CompletedProcess(argv, 0, b'{}', b'')
        with mock.patch.dict('os.environ', {'GH_HOST': 'evil.example', 'GH_REPO': 'x/y'}), \
                mock.patch.object(gha.spawn, 'run', fake_run):
            self.assertEqual(gha.gh_api('repos/o/r'), b'{}')
        self.assertEqual(seen['argv'][:4], ['gh', 'api', '--hostname', 'github.com'])
        self.assertEqual(seen['argv'][-1], 'repos/o/r')
        self.assertNotIn('GH_HOST', seen['env'])
        self.assertNotIn('GH_REPO', seen['env'])
        self.assertEqual(seen['timeout'], gha.GH_TIMEOUT_S)

    def test_gh_api_failures_are_gh_errors(self):
        def failed(argv, **kw):
            return subprocess.CompletedProcess(argv, 1, b'', b'x\nHTTP 404: Not Found\n')

        def missing(argv, **kw):
            raise FileNotFoundError('gh')

        def slow(argv, **kw):
            raise subprocess.TimeoutExpired(argv, 60)
        for fake, want in ((failed, 'exited 1: HTTP 404'), (missing, 'not on PATH'),
                           (slow, 'no answer within')):
            with self.subTest(want=want), mock.patch.object(gha.spawn, 'run', fake):
                with self.assertRaises(gha.GhError) as cm:
                    gha.gh_api('repos/o/r')
                self.assertIn(want, str(cm.exception))


class Fetch(unittest.TestCase):

    def setUp(self):
        self.r = ActionsRepo(self)
        self.gh = FakeGh()
        self.clock = [0.0]
        self.sleeps = []

    def sleep(self, s):
        self.sleeps.append(s)
        self.clock[0] += s

    def fetch(self, wait_s=0, branch=BRANCH, tip=None):
        a = gha.Actions(api=self.gh, clock=lambda: self.clock[0], sleep=self.sleep)
        return a.fetch(self.r.root, tip or self.r.tip, branch, 'origin', 'main', wait_s)

    def blob(self):
        return self.r.repo.git('rev-parse', '%s:%s' % (self.r.tip, gha.WORKFLOW))

    def test_a_green_run_gives_its_record_and_ran_on(self):
        self.gh.add_run(7, self.r.tip)
        self.gh.add_record(7, self.r.tip, {'commit': self.r.tip, 'x': 1})
        got = self.fetch()
        self.assertEqual(got.state, gha.PASS, got.why)
        self.assertEqual(got.record, {'commit': self.r.tip, 'x': 1})
        self.assertEqual(got.ran_on, {'node': 'github-actions',
                                      'host_key': 'o/r:%s@%s' % (gha.WORKFLOW, self.blob()),
                                      'job': '7.1'})
        self.assertEqual(got.url, 'https://github.com/o/r/actions/runs/7')
        self.assertEqual(got.failed, [])

    def test_a_manual_run_counts_too(self):
        self.gh.add_run(7, self.r.tip, event='workflow_dispatch')
        self.gh.add_record(7, self.r.tip)
        self.assertEqual(self.fetch().state, gha.PASS)

    def test_no_run_is_none_and_it_polls_until_the_wait_ends(self):
        got = self.fetch(wait_s=70)
        self.assertEqual(got.state, gha.NONE)
        self.assertEqual(self.sleeps, [30, 30, 10])
        self.assertEqual(self.fetch(wait_s=0).state, gha.NONE)

    def test_a_run_still_going_is_none_then_its_answer(self):
        self.gh.add_run(7, self.r.tip, status='in_progress')
        self.gh.add_record(7, self.r.tip)
        calls = []

        def sleep(s):
            calls.append(s)
            self.gh.runs[0].update(status='completed', conclusion='success')
        a = gha.Actions(api=self.gh, clock=lambda: 0.0, sleep=sleep)
        got = a.fetch(self.r.root, self.r.tip, BRANCH, 'origin', 'main', 60)
        self.assertEqual((got.state, calls), (gha.PASS, [30]))

    def test_runs_of_another_event_ref_workflow_or_sha_are_not_the_tips(self):
        self.gh.add_run(1, self.r.tip, event='pull_request')
        self.gh.add_run(2, self.r.tip, branch='kit/other')
        self.gh.add_run(3, self.r.tip, path='.github/workflows/other.yml')
        self.gh.add_run(4, self.r.main)
        for i in (1, 2, 3, 4):
            self.gh.add_record(i, self.r.tip)
        self.assertEqual(self.fetch().state, gha.NONE)

    def test_a_fork_run_is_refused(self):
        self.gh.add_run(7, self.r.tip, head_repo='evil/r')
        self.gh.add_record(7, self.r.tip)
        got = self.fetch()
        self.assertEqual(got.state, gha.REFUSED)
        self.assertIn('from evil/r, not of o/r', got.why)
        self.gh.runs[0].update(head_repository={'full_name': REPO},
                               repository={'full_name': 'evil/r'})
        self.assertEqual(self.fetch().state, gha.REFUSED)

    def test_a_newer_red_run_wins_over_an_older_green_one(self):
        self.gh.add_run(7, self.r.tip)
        self.gh.add_record(7, self.r.tip)
        self.gh.add_run(8, self.r.tip, conclusion='failure')
        got = self.fetch()
        self.assertEqual((got.state, got.url, got.attempt),
                         (gha.RED, 'https://github.com/o/r/actions/runs/8', 1))
        self.assertIn('concluded failure', got.why)

    def test_one_failed_attempt_then_a_pass_is_a_pass_naming_it(self):
        self.gh.add_run(7, self.r.tip, attempt=2)
        self.gh.add_record(7, self.r.tip)
        got = self.fetch()
        self.assertEqual(got.state, gha.PASS, got.why)
        self.assertEqual(got.ran_on['job'], '7.2')
        self.assertEqual(got.failed, [{'run': 7, 'attempt': 1, 'job': 'gate',
                                       'conclusion': 'failure',
                                       'url': 'https://github.com/o/r/actions/runs/7/attempts/1'}])

    def test_two_failed_jobs_across_attempts_or_refs_are_refused(self):
        self.gh.add_run(7, self.r.tip, attempt=3)
        self.gh.add_record(7, self.r.tip)
        got = self.fetch()
        self.assertEqual(got.state, gha.REFUSED)
        self.assertIn('2 failed jobs', got.why)
        gh = self.gh = FakeGh()
        gh.add_run(5, self.r.tip, branch='kit/old', conclusion='timed_out')
        gh.add_run(7, self.r.tip, attempt=2)
        gh.add_record(7, self.r.tip)
        self.assertIn('2 failed jobs', self.fetch().why)

    def test_a_skipped_or_missing_gate_step_is_refused(self):
        for jobs in ([job(step_conclusion='skipped')], [job(step='other')], [job(name='other')],
                     [job(), job()]):
            with self.subTest(jobs=jobs):
                self.gh = FakeGh()
                self.gh.add_run(7, self.r.tip, jobs={1: jobs})
                self.gh.add_record(7, self.r.tip)
                got = self.fetch()
                self.assertEqual(got.state, gha.REFUSED)
                self.assertIn('job gate step gate did not conclude success', got.why)

    def test_the_artifact_must_be_this_runs_one_file_of_the_tip(self):
        tip = self.r.tip
        cases = [
            ({}, 'no kit-gate-ok artifact'),
            ({'expired': True}, 'has expired'),
            ({'files': {tip + '.json': '{}', 'x.txt': ''}}, 'not exactly'),
            ({'files': {self.r.main + '.json': '{}'}}, 'not exactly'),
            ({'record': {'commit': self.r.main}}, 'no gate-OK record of'),
            ({'files': {tip + '.json': 'nope'}}, 'no JSON'),
            ({'files': {tip + '.json': ' ' * (gha.MAX_RECORD + 1)}}, 'over'),
            ({'size': gha.MAX_ZIP + 1}, 'over'),
        ]
        for kw, want in cases:
            with self.subTest(want=want, kw=sorted(kw)):
                self.gh = FakeGh()
                self.gh.add_run(7, tip)
                if kw:
                    self.gh.add_record(7, tip, **kw)
                got = self.fetch()
                self.assertEqual(got.state, gha.REFUSED)
                self.assertIn(want, got.why)

    def test_another_runs_artifact_is_never_read(self):
        self.gh.add_run(7, self.r.tip)
        self.gh.add_record(6, self.r.tip, listed_under=7)   # run 7's list names run 6's artifact
        got = self.fetch()
        self.assertEqual(got.state, gha.REFUSED)
        self.assertIn('no kit-gate-ok artifact', got.why)
        self.assertIn('repos/o/r/actions/runs/7/artifacts?name=kit-gate-ok&per_page=100',
                      self.gh.asked)
        self.assertFalse(any('artifacts/60/zip' in p for p in self.gh.asked))

    def test_runs_past_one_page_are_refused(self):
        self.gh.add_run(7, self.r.tip)
        self.gh.add_record(7, self.r.tip)
        self.gh.more_runs = 1
        got = self.fetch()
        self.assertEqual(got.state, gha.REFUSED)
        self.assertIn('2 runs of %s for %s: more than one page' % (gha.WORKFLOW, self.r.tip[:10]),
                      got.why)
        self.assertFalse(any(p.endswith('/zip') for p in self.gh.asked))

    def test_a_tip_whose_github_tree_differs_from_the_base_is_refused_before_asking(self):
        r = self.r.repo
        r.write(gha.WORKFLOW, 'on: [push, pull_request]\n')
        tip = r.commit('my own workflow', gha.WORKFLOW)
        got = self.fetch(tip=tip)
        self.assertEqual(got.state, gha.REFUSED)
        self.assertIn(".github tree", got.why)
        self.assertEqual(self.gh.asked, [])

    def test_a_base_that_moved_its_workflow_after_the_merge_base_is_refused(self):
        r = self.r.repo
        r.git('checkout', '-q', '--detach', self.r.main)
        r.write(gha.WORKFLOW, 'on: workflow_dispatch\n')
        moved = r.commit('owner changes the workflow', gha.WORKFLOW)
        r.git('update-ref', 'refs/remotes/origin/main', moved)
        r.git('checkout', '-q', BRANCH)
        self.assertIn('.github tree', self.fetch().why)

    def test_a_base_with_no_workflow_or_a_remote_off_github_is_refused(self):
        bare = ActionsRepo(self, workflow=False)
        a = gha.Actions(api=self.gh)
        got = a.fetch(bare.root, bare.tip, BRANCH, 'origin', 'main', 0)
        self.assertEqual(got.state, gha.REFUSED)
        self.assertIn('has no %s' % gha.WORKFLOW, got.why)
        self.assertFalse(gha.has_workflow(bare.root, 'refs/remotes/origin/main'))
        self.assertTrue(gha.has_workflow(self.r.root, 'refs/remotes/origin/main'))
        self.r.repo.git('remote', 'set-url', 'origin', 'https://gitlab.com/o/r.git')
        got = self.fetch()
        self.assertEqual(got.state, gha.REFUSED)
        self.assertIn('is no github.com owner/repo', got.why)
        self.assertEqual(self.gh.asked, [])

    def test_a_gh_failure_is_refused(self):
        def down(path):
            raise gha.GhError('gh api %s exited 1: HTTP 401' % path)
        a = gha.Actions(api=down)
        got = a.fetch(self.r.root, self.r.tip, BRANCH, 'origin', 'main', 0)
        self.assertEqual(got.state, gha.REFUSED)
        self.assertIn('HTTP 401', got.why)


if __name__ == '__main__':
    unittest.main()
