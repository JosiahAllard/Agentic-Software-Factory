"""The GitHub Actions side of an external gate run (docs/gate-run.md "An external run"): every fact
that is GitHub's lives here; kitlib.gate.external, the local side, takes an Actions as its adapter
and knows no pipeline.

  workflow_base(remote, main)
                            `refs/remotes/<remote>/<main>`: the one ref whose WORKFLOW is trusted,
                            by fetch and by the landing's advice alike
  has_workflow(root, rev)   whether rev's tree holds WORKFLOW
  repo_of(url)              "owner/repo" of a github.com remote URL (kitlib.git.defaults.web_repo:
                            exactly two parts), else None
  gh_env(environ)           gh's environment: GH_HOST and GH_REPO removed, so only --hostname and
                            the path below say where it asks
  gh_api(path)              `gh api --hostname github.com <path>`'s stdout (bytes), through
                            kitlib.proc with a timeout; GhError when gh fails or is not there
  Actions(api=gh_api).fetch(root, tip, branch, remote, main, wait_s, say)
                            the Answer for the tip: its run found, checked and its record read

fetch refuses, before it asks GitHub anything: a remote that is no github.com owner/repo; a base
(`<remote>/<main>` as last fetched) with no WORKFLOW; a tip whose `.github` tree is not the base's
(on a push Actions runs the tip's own workflow, so it must be the owner's file as main has it now).
Then run_for finds the newest run of WORKFLOW for the tip (event push or workflow_dispatch, ref the
branch): its repository and head repository are the remote's (no fork), it is completed with its
latest attempt a success, and in that attempt job JOB's step STEP concluded success. Failed jobs
(FAILED) are counted per job per attempt over every run of WORKFLOW for the tip, any event and
ref: one is a flake the Answer names, two are refused. The record is the ARTIFACT of that run
only: a zip of at most MAX_ZIP bytes holding exactly `<tip>.json`, at most MAX_RECORD bytes, a
JSON object; an expired one is refused. No run yet, or one still going, is asked again every
POLL_S seconds up to wait_s. Nothing here writes or prints; the evidence is what gh and git on
PATH answer.
"""
import io
import json
import os
import subprocess
import time
import zipfile

from kitlib.git import cmd, defaults
from kitlib.proc import spawn

WORKFLOW = '.github/workflows/kit-gate.yml'
JOB = 'gate'            # the job's name as the API gives it: the job id, with no `name:` of its own
STEP = 'gate'           # the name of the step that runs gate.py
ARTIFACT = 'kit-gate-ok'
NODE = 'github-actions'     # ran_on's node
HOST = 'github.com'
EVENTS = ('push', 'workflow_dispatch')
FAILED = ('failure', 'timed_out')
MAX_FAILED = 1          # failed jobs allowed before a pass (one, as one targeted rerun is locally)
POLL_S = 30
GH_TIMEOUT_S = 60
PER_PAGE = 100
MAX_ZIP = 1 << 20
MAX_RECORD = 256 << 10
DROPPED_ENV = ('GH_HOST', 'GH_REPO')

PASS, RED, REFUSED, NONE = 'pass', 'red', 'refused', 'none'


class GhError(Exception):
    """gh could not answer: not on PATH, timed out, or exited non-zero."""


class Answer(object):
    """What fetch found. `state`: PASS (`record`, `ran_on`, `url`, `failed`: the failed jobs
    before it, each {run, attempt, url, job, conclusion}), RED (the latest attempt of the run at
    `url`, `attempt`, did not pass: `why`), REFUSED (`why`; `local`: the advice is a local gate)
    or NONE (no finished run yet: `why`)."""

    def __init__(self, state, why=None, record=None, ran_on=None, url=None, failed=(),
                 attempt=None, local=False):
        self.state, self.why, self.record, self.ran_on = state, why, record, ran_on
        self.url, self.failed, self.attempt, self.local = url, list(failed), attempt, local

    def __repr__(self):
        return 'Answer(%s, %r)' % (self.state, self.why)


def workflow_base(remote, main):
    """The ref fetch trusts the workflow of: `<remote>/<main>` as last fetched (module docstring);
    the main branch, not the work base, since the workflow is the owner's file as main has it."""
    return 'refs/remotes/%s/%s' % (remote, main)


def has_workflow(root, rev):
    """Whether `rev`'s tree in the checkout `root` holds WORKFLOW; False when git cannot say."""
    out, _why = cmd.run(['cat-file', '-e', '%s:%s' % (rev, WORKFLOW)], root)
    return out is not None


def repo_of(url):
    """"owner/repo" of the remote URL `url` when its host is github.com and its path is exactly
    owner/repo, else None."""
    got = defaults.web_repo(url)
    if got is None or got[0] != HOST or len(got[1]) != 2:
        return None
    return '/'.join(got[1])


def gh_env(environ=None):
    """A copy of `environ` (default os.environ) without DROPPED_ENV."""
    env = dict(os.environ if environ is None else environ)
    for k in DROPPED_ENV:
        env.pop(k, None)
    return env


def gh_argv(path):
    return ['gh', 'api', '--hostname', HOST, '-H', 'Accept: application/vnd.github+json', path]


def gh_api(path, timeout=GH_TIMEOUT_S):
    """`gh api` of `path` (no leading slash): its stdout bytes, or GhError."""
    try:
        r = spawn.run(gh_argv(path), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                      stderr=subprocess.PIPE, timeout=timeout, env=gh_env())
    except FileNotFoundError:
        raise GhError('gh is not on PATH')
    except subprocess.TimeoutExpired:
        raise GhError('gh api %s gave no answer within %d s' % (path, timeout))
    except OSError as e:
        raise GhError('gh api %s could not start: %s' % (path, e))
    if r.returncode != 0:
        err = (r.stderr or b'').decode('utf-8', 'replace').strip().splitlines()
        raise GhError('gh api %s exited %d: %s' % (path, r.returncode, err[-1] if err else ''))
    return r.stdout


def _tree(root, rev, path):
    """The object id of `rev:path`, or None."""
    out, _why = cmd.run_text(['rev-parse', '--verify', '--quiet', '%s:%s' % (rev, path)], root)
    return out or None


def _full(obj, key):
    """`obj[key]['full_name']`, or None."""
    sub = obj.get(key) if isinstance(obj, dict) else None
    return sub.get('full_name') if isinstance(sub, dict) else None


class Actions(object):
    """The adapter kitlib.gate.external takes. `api(path) -> bytes` asks GitHub (gh_api; a test's
    answer function); `clock` and `sleep` time the polling."""

    def __init__(self, api=None, clock=time.monotonic, sleep=time.sleep, poll_s=POLL_S):
        self.api, self.clock, self.sleep, self.poll_s = api or gh_api, clock, sleep, poll_s

    def _json(self, path):
        data = self.api(path)
        try:
            got = json.loads((data or b'').decode('utf-8'))
        except ValueError as e:
            raise GhError('gh api %s gave no JSON: %s' % (path, e))
        if not isinstance(got, dict):
            raise GhError('gh api %s gave no JSON object' % path)
        return got

    def fetch(self, root, tip, branch, remote, main, wait_s, say=None):
        """The Answer for `tip` of `branch` in the checkout `root`, whose remote is `remote` and
        main branch `main`, waiting up to `wait_s` seconds for a finished run (module docstring)."""
        url, why = cmd.run_text(['remote', 'get-url', remote], root)
        repo = repo_of(url) if url else None
        if repo is None:
            return Answer(REFUSED, 'the remote %s (%s) is no %s owner/repo' % (
                remote, url or why, HOST))
        base = workflow_base(remote, main)
        if not has_workflow(root, base):
            return Answer(REFUSED, 'the base %s/%s has no %s: this repository has no external '
                          'gate' % (remote, main, WORKFLOW), local=True)
        mine, theirs = _tree(root, tip, '.github'), _tree(root, base, '.github')
        if mine is None or mine != theirs:
            return Answer(REFUSED, "the tip's .github tree (%s) is not the base %s/%s's (%s): on "
                          'a push the run is the tip\'s own workflow, so it must be the base\'s'
                          % ((mine or 'none')[:12], remote, main, (theirs or 'none')[:12]),
                          local=True)
        blob = _tree(root, tip, WORKFLOW)
        end = self.clock() + max(0, wait_s or 0)
        while True:
            try:
                got = self.run_for(repo, tip, EVENTS, branch, JOB, blob)
            except GhError as e:
                return Answer(REFUSED, str(e))
            if got.state != NONE or self.clock() >= end:
                return got
            if say:
                say('external gate: %s; asking again in %d s' % (got.why, self.poll_s))
            self.sleep(min(self.poll_s, max(0.0, end - self.clock())))

    def runs(self, repo, sha):
        """Every run of WORKFLOW for `sha` (any event and ref), newest first."""
        got = self._json('repos/%s/actions/workflows/%s/runs?head_sha=%s&per_page=%d' % (
            repo, os.path.basename(WORKFLOW), sha, PER_PAGE))
        runs = got.get('workflow_runs')
        if not isinstance(runs, list):
            raise GhError('the runs of %s for %s are not a list' % (WORKFLOW, sha[:10]))
        if isinstance(got.get('total_count'), int) and got['total_count'] > len(runs):
            raise GhError('%d runs of %s for %s: more than one page' % (
                got['total_count'], WORKFLOW, sha[:10]))
        runs = [r for r in runs if isinstance(r, dict) and r.get('head_sha') == sha
                and r.get('path') == WORKFLOW and isinstance(r.get('id'), int)]
        return sorted(runs, key=lambda r: r['id'], reverse=True)

    def jobs(self, repo, run_id, attempt):
        got = self._json('repos/%s/actions/runs/%d/attempts/%d/jobs?per_page=%d' % (
            repo, run_id, attempt, PER_PAGE))
        jobs = got.get('jobs')
        if not isinstance(jobs, list):
            raise GhError('the jobs of run %d attempt %d are not a list' % (run_id, attempt))
        return [j for j in jobs if isinstance(j, dict)]

    def failures(self, repo, runs):
        """[{run, attempt, url, job, conclusion}]: every FAILED job of every attempt of `runs`."""
        out = []
        for r in runs:
            n = r.get('run_attempt') if isinstance(r.get('run_attempt'), int) else 1
            for attempt in range(1, n + 1):
                for j in self.jobs(repo, r['id'], attempt):
                    if j.get('conclusion') in FAILED:
                        out.append({'run': r['id'], 'attempt': attempt,
                                    'url': '%s/attempts/%d' % (r.get('html_url'), attempt),
                                    'job': j.get('name'), 'conclusion': j.get('conclusion')})
        return out

    def run_for(self, repo, sha, events, ref, job, blob=None):
        """The Answer for the newest run of WORKFLOW for `sha` with an event of `events` on
        `ref`, its job `job` (step STEP) and its ARTIFACT (module docstring). `blob`: the
        workflow's blob id, for ran_on."""
        every = self.runs(repo, sha)
        mine = [r for r in every if r.get('event') in events and r.get('head_branch') == ref]
        if not mine:
            return Answer(NONE, 'no %s run of %s for %s on %s yet' % (
                '/'.join(events), WORKFLOW, sha[:10], ref))
        run = mine[0]
        url = run.get('html_url') or 'run %s' % run['id']
        if _full(run, 'repository') != repo or _full(run, 'head_repository') != repo:
            return Answer(REFUSED, 'the run %s is of %s from %s, not of %s' % (
                url, _full(run, 'repository'), _full(run, 'head_repository'), repo), url=url)
        if run.get('status') != 'completed':
            return Answer(NONE, 'the run %s is %s' % (url, run.get('status')), url=url)
        attempt = run.get('run_attempt') if isinstance(run.get('run_attempt'), int) else 1
        if run.get('conclusion') != 'success':
            return Answer(RED, 'its latest attempt, %d, concluded %s' % (
                attempt, run.get('conclusion')), url=url, attempt=attempt)
        gate = [j for j in self.jobs(repo, run['id'], attempt) if j.get('name') == job]
        steps = [s for j in gate for s in (j.get('steps') or []) if isinstance(s, dict)
                 and s.get('name') == STEP]
        if len(gate) != 1 or gate[0].get('conclusion') != 'success' or len(steps) != 1 \
                or steps[0].get('conclusion') != 'success':
            return Answer(REFUSED, 'in attempt %d of the run %s, job %s step %s did not conclude '
                          'success (%s)' % (attempt, url, job, STEP, steps[0].get('conclusion')
                                            if len(steps) == 1 else 'not found'),
                          url=url, local=True)
        failed = self.failures(repo, every)
        if len(failed) > MAX_FAILED:
            return Answer(REFUSED, '%d failed jobs for %s: %s; at most %d before a pass' % (
                len(failed), sha[:10], ', '.join(f['url'] for f in failed), MAX_FAILED),
                url=url, local=True)
        rec, why = self.record(repo, run['id'], sha)
        if rec is None:
            return Answer(REFUSED, '%s of the run %s' % (why, url), url=url, local=True)
        ran_on = {'node': NODE, 'host_key': '%s:%s@%s' % (repo, WORKFLOW, blob or 'unknown'),
                  'job': '%d.%d' % (run['id'], attempt)}
        return Answer(PASS, record=rec, ran_on=ran_on, url=url, failed=failed, attempt=attempt)

    def record(self, repo, run_id, sha):
        """`(record, None)`: the one `<sha>.json` in the run's ARTIFACT; else `(None, why)`."""
        got = self._json('repos/%s/actions/runs/%d/artifacts?name=%s&per_page=%d' % (
            repo, run_id, ARTIFACT, PER_PAGE))
        arts = [a for a in got.get('artifacts') or [] if isinstance(a, dict)
                and a.get('name') == ARTIFACT and isinstance(a.get('id'), int)
                and (a.get('workflow_run') or {}).get('id') in (None, run_id)]
        if not arts:
            return None, 'no %s artifact' % ARTIFACT
        art = max(arts, key=lambda a: a['id'])
        if art.get('expired') is not False:
            return None, 'the %s artifact has expired (kept 7 days)' % ARTIFACT
        size = art.get('size_in_bytes')
        if not isinstance(size, int) or size > MAX_ZIP:
            return None, 'the %s artifact is %s bytes, over %d' % (ARTIFACT, size, MAX_ZIP)
        data = self.api('repos/%s/actions/artifacts/%d/zip' % (repo, art['id']))
        if not data or len(data) > MAX_ZIP:
            return None, 'the %s artifact zip is %d bytes: empty or over %d' % (
                ARTIFACT, len(data or b''), MAX_ZIP)
        name = sha + '.json'
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                infos = z.infolist()
                if [i.filename for i in infos] != [name]:
                    return None, 'the %s artifact holds %s, not exactly %s' % (
                        ARTIFACT, ', '.join(i.filename for i in infos) or 'nothing', name)
                if infos[0].file_size > MAX_RECORD:
                    return None, '%s is %d bytes, over %d' % (name, infos[0].file_size,
                                                             MAX_RECORD)
                with z.open(infos[0]) as f:
                    raw = f.read(MAX_RECORD + 1)
        except (zipfile.BadZipFile, OSError, RuntimeError, EOFError) as e:
            return None, 'the %s artifact is no readable zip: %s' % (ARTIFACT, e)
        if len(raw) > MAX_RECORD:
            return None, '%s is over %d bytes' % (name, MAX_RECORD)
        try:
            rec = json.loads(raw.decode('utf-8'))
        except ValueError as e:
            return None, '%s is no JSON: %s' % (name, e)
        if not isinstance(rec, dict) or rec.get('commit') != sha:
            return None, '%s is no gate-OK record of %s' % (name, sha[:10])
        return rec, None
