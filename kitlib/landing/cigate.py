"""A kit landing's merged gate on GitHub Actions (docs/gate-landing.md "A kit landing's merged gate
on GitHub Actions"): the landing pushes a tag naming its mode, base and merge, the owner's
LAND_WORKFLOW runs the base's own pinned gate.py (`gate.py land-job`, kitlib.loadnode.landgate
ci_job) on the merge, and main takes the record that run wrote only after checking it as a load
node's (landgate.check_record, its kit by commit). When no run starts, main gates the merge
itself; once one started, any end but a checked pass is NOT LANDED.

  plan(root, cfg, base, ...)   step 2b, before the booking: (Route, None) to gate on Actions,
                               (None, None) quiet (not the kit, a test's merged gate, or the base
                               holds no LAND_WORKFLOW: the load-node plan goes on), or (None, why)
                               to gate here, said
  route_line(route)            `gating on GitHub Actions: <why>`
  run(root, tree, cfg, merge, base, full, say, ...)
                               step 7: the gate Outcome (landroute.record_outcome on a pass,
                               landroute.failed_outcome otherwise), or landroute.Fallback when
                               no run started

The route, all of it checked at the plan and again at the turn: a kit checkout (oncommit.is_kit);
no test merged gate; not a staging landing (the land job has no staging mode); the base holds
LAND_WORKFLOW; the remote is a github.com owner/repo whose LAND_WORKFLOW GitHub calls active (one
read before the push); the running kit is a clean commit whose KIT_TREES are the base's (main's
own selection, which the record is checked against, is then the code the run ran); and, at the
turn, the merge's `.github` tree is the base's (ghactions.github_why: a tag push runs the
merge's own workflow), and GitHub still calls LAND_WORKFLOW active, read again just before the
push.

Not started, main may gate the merge itself (Fallback): the tag push failed; no run of the tag yet,
or only runs in NOT_STARTED, START_WAIT_S after the push; gh failing, or a run of another
repository, before any run started; a run that concluded STARTUP_FAILURE. Before a start the
newest run of the tag is followed, whichever it is. Started (the newest run seen in any other
status, a completed one included, so a run cancelled while queued counts), there is no fallback:
the started run's id is kept, and a red run, a refused answer, a record main does not take, a
newer run id than the started run's for the tag, or the ceiling (landroute.CEILING_S from the
push) is NOT LANDED. A run still queued when main falls back may start later; it is never read or
cancelled, and it can change nothing but its own artifact. The tag is deleted at the end; a
failed delete is a WARNING only. Nothing here prints: `say(text)` gets every line.
"""
import time

from kitlib.content import oncommit
from kitlib.gate import ghactions, runner
from kitlib.git import cmd, refs

LAND_WORKFLOW = '.github/workflows/kit-land.yml'
JOB = 'land'            # the job's name as the API gives it: its id, with no `name:` of its own
STEP = 'land'           # the step that runs gate.py land-job
ARTIFACT = 'kit-land-ok'
MARK = ghactions.NODE   # Route.where, and ran_on's node
WHERE = 'GitHub Actions'
EVENTS = ('push',)
START_WAIT_S = 900      # from the tag push to a run in a started status, else main gates it
KIT_TREES = ('kitlib', 'tools', 'boot')
NOT_STARTED = ('queued', 'requested', 'waiting', 'pending', 'action_required')
STARTUP_FAILURE = 'startup_failure'
STARTED = 'the run started on GitHub Actions'
MAX_FAILED = 0          # no failed job before a landing's pass: its run is one attempt


def _subtree(root, rev, path):
    """The object id of `rev:path` in the checkout `root`, or None."""
    out, _why = cmd.run_text(['rev-parse', '--verify', '--quiet', '%s:%s' % (rev, path)], root)
    return out or None


def kit_why(root, base, kit):
    """Why the running kit (`kit`: runner.kit_identity()) cannot check a run of the base's kit,
    or None: it must be a clean commit whose KIT_TREES are the base's."""
    commit = kit.get('commit')
    if not refs.is_sha(commit) or kit.get('clean') is not True:
        return ('the kit running this landing is %s, clean %r: no clean commit to compare with '
                'the base' % (str(commit)[:12], kit.get('clean')))
    if commit == base:
        return None
    differ = []
    for path in KIT_TREES:
        mine = _subtree(root, commit, path)
        if mine is None or mine != _subtree(root, base, path):
            differ.append(path)
    if differ:
        return ("the kit running this landing (%s) is not the base %s in %s: main's checks would "
                "not be the code the run ran" % (commit[:10], base[:10], ', '.join(differ)))
    return None


def _repo(root, cfg):
    """`(owner/repo, None)` of the remote, or `(None, why)`."""
    url, why = cmd.run_text(['remote', 'get-url', cfg.remote], root)
    repo = ghactions.repo_of(url) if url else None
    if repo is None:
        return None, 'the remote %s (%s) is no %s owner/repo' % (cfg.remote, url or why,
                                                                 ghactions.HOST)
    return repo, None


def _route_why(root, cfg, base, staging, kit):
    """`(owner/repo, None)` when the parts of the route git can tell hold, else `(None, why)`."""
    if staging:
        return None, 'a staging landing gates here: GitHub Actions runs no staging mode'
    repo, why = _repo(root, cfg)
    if why:
        return None, why
    why = kit_why(root, base, kit)
    return (None, why) if why else (repo, None)


def _state_why(actions, repo):
    """Why GitHub does not run LAND_WORKFLOW of `repo` now, or None when it calls it active (one
    gh read)."""
    try:
        state = actions.workflow_state(repo, LAND_WORKFLOW)
    except ghactions.GhError as e:
        return 'GitHub gave no answer for %s: %s' % (LAND_WORKFLOW, e)
    if state != 'active':
        return '%s of %s is %s on GitHub, not active' % (LAND_WORKFLOW, repo, state)
    return None


def plan(root, cfg, base, merged_gate_fn=None, staging=False, actions=None, kit=None):
    """Step 2b (module docstring): `(Route, None)`, `(None, None)` quiet, or `(None, why)`. `base`:
    the base as known before the booking; `kit`: runner.kit_identity() (tests)."""
    from kitlib.loadnode import landroute
    if merged_gate_fn is not None or not oncommit.is_kit(root):
        return None, None
    if not ghactions.has_workflow(root, base, LAND_WORKFLOW):
        return None, None
    repo, why = _route_why(root, cfg, base, staging, kit or runner.kit_identity())
    if why:
        return None, why
    why = _state_why(actions or ghactions.Actions(), repo)
    if why:
        return None, why
    return landroute.Route(MARK, None, 'the base holds %s, active on %s' % (LAND_WORKFLOW, repo),
                           False, [], None), None


def route_line(route):
    return 'gating on %s: %s' % (WHERE, route.why)


def push_ref(root, remote, refspec, git_env=None):
    """`git push <remote> <refspec>` from `root`, never forced, with cmd.NETWORK_ENV: None when it
    exited 0, else why."""
    r = cmd.call(['push', '--quiet', remote, refspec], root, timeout=cmd.PUSH_TIMEOUT,
                 env=cmd.with_network_env(git_env))
    if r.rc == 0:
        return None
    return ' '.join((r.err or 'exit %s' % r.rc).split())[:300]


def run(root, tree, cfg, merge, base, full, say, git_env=None, actions=None, kit=None,
        push=None, clock=time.monotonic, sleep=time.sleep, start_wait_s=START_WAIT_S,
        ceiling_s=None, poll_s=ghactions.POLL_S):
    """Step 7 (module docstring): the merged gate of `merge`, checked out in `tree`, on `base` (the
    landing's expect_main), --full when `full`, run by LAND_WORKFLOW. The gate Outcome, or
    landroute.Fallback when no run started. actions, kit, push, clock, sleep and the waits: for
    tests."""
    from kitlib.loadnode import landgate, landroute
    from kitlib.loadnode.job import RecordRefused
    from kitlib.records import place
    fallback = landroute.Fallback
    push = push or push_ref
    actions = actions or ghactions.Actions()
    ceiling_s = landroute.CEILING_S if ceiling_s is None else ceiling_s
    if not ghactions.has_workflow(root, base, LAND_WORKFLOW):
        raise fallback('the base %s has no %s' % (base[:10], LAND_WORKFLOW))
    repo, why = _route_why(root, cfg, base, False, kit or runner.kit_identity())
    why = why or ghactions.github_why(root, merge, base, base[:10])
    if why:
        raise fallback(why)
    try:
        check = landgate.checker(root, merge, base, cfg, place.repo_name(cfg, root), full, True,
                                 tree=tree, kit_commit=base)
    except RecordRefused as e:
        raise fallback(str(e))
    why = _state_why(actions, repo)      # read again at the turn, the last thing before the push
    if why:
        raise fallback(why)
    tag = landgate.tag_name('full' if full else 'select', base, merge)
    blob = _subtree(root, merge, LAND_WORKFLOW)
    start = clock()
    failed = push(root, cfg.remote, '%s:refs/tags/%s' % (merge, tag), git_env)
    if failed:
        push(root, cfg.remote, ':refs/tags/%s' % tag, git_env)     # it may have reached the remote
        raise fallback('the push of the tag %s failed: %s' % (tag, failed))
    say('pushed the tag %s to %s; waiting up to %d s for its %s run to start'
        % (tag, cfg.remote, start_wait_s, LAND_WORKFLOW))
    try:
        w = _Wait(actions, repo, merge, tag, blob, say, clock, sleep, start, start_wait_s,
                  ceiling_s, poll_s)
        rec, got = w.wait()
        if rec is None:
            return landroute.failed_outcome(WHERE, got, STARTED, node=MARK, job=w.job(),
                                            url=w.url)
        try:
            check(rec)
        except RecordRefused as e:
            return landroute.failed_outcome(
                WHERE, 'the merged gate passed there, and main did not take its record (%s): '
                '%s' % (got.url, e), STARTED, node=MARK, job=w.job(), url=got.url)
        return landroute.record_outcome(rec, merge, '%s as run %s (%s)' % (
            WHERE, got.ran_on['job'], got.url), got.ran_on, MARK, got.ran_on['job'])
    finally:
        gone = push(root, cfg.remote, ':refs/tags/%s' % tag, git_env)
        if gone:
            say('WARNING: the tag %s was not deleted from %s (%s); it starts nothing again, and '
                'the landing stands as said' % (tag, cfg.remote, gone))


class _Wait(object):
    """The wait for the tag's run (module docstring): wait() is `(record, Answer)` on a pass,
    `(None, why)` on NOT LANDED, or raises landroute.Fallback."""

    def __init__(self, actions, repo, merge, tag, blob, say, clock, sleep, start, start_wait_s,
                 ceiling_s, poll_s):
        self.actions, self.repo, self.merge, self.tag, self.blob = actions, repo, merge, tag, blob
        self.say, self.clock, self.sleep, self.start = say, clock, sleep, start
        self.start_wait_s, self.ceiling_s, self.poll_s = start_wait_s, ceiling_s, poll_s
        self.run_id = self.url = self.attempt = None
        self.started = False

    def job(self):
        return None if self.run_id is None else '%d.%d' % (self.run_id, self.attempt or 1)

    def ask(self):
        """The Answer for the tag's newest run, or the GhError's text."""
        try:
            return self.actions.run_for(self.repo, self.merge, EVENTS, self.tag, JOB, self.blob,
                                        workflow=LAND_WORKFLOW, step=STEP, artifact=ARTIFACT,
                                        max_failed=MAX_FAILED), None
        except ghactions.GhError as e:
            return None, str(e)

    def wait(self):
        from kitlib.loadnode import landroute
        while True:
            a, err = self.ask()
            out = self.judge(a, err)
            if out is not None:
                return out
            left = self.start + (self.ceiling_s if self.started else self.start_wait_s) \
                - self.clock()
            if left <= 0:
                if self.started:
                    return None, ('the run %s ran past the ceiling of %d s from the tag push; it '
                                  'is not stopped, and its result is never read'
                                  % (self.url, self.ceiling_s))
                raise landroute.Fallback(
                    'no run of %s for the tag %s started within %d s (%s)'
                    % (LAND_WORKFLOW, self.tag, self.start_wait_s,
                       err or (a.why if a is not None else 'no answer')))
            self.sleep(min(self.poll_s, left))

    def start_run(self, a, say=True):
        """The run `a` names has started: its id is the one kept from now on."""
        self.started = True
        self.run_id, self.url = a.run, a.url
        if say:
            self.say('the run %s started on %s' % (a.url, WHERE))

    def judge(self, a, err):
        """One answer judged: None to ask again, `(record, Answer)`, `(None, why)`, or Fallback.
        Before a start the newest run is followed; once one started, only its id is."""
        from kitlib.loadnode import landroute
        if a is None:                   # gh gave no answer: ask again until the wait ends
            return None
        if a.state == ghactions.REFUSED and a.kind == ghactions.KIND_REPOSITORY \
                and not self.started:
            return None                 # not this repository's run: ask again until the wait ends
        if self.started and a.run is not None and a.run != self.run_id:
            return None, ('the newest run for the tag is %s, not %s, the run that started; '
                          'neither is read' % (a.url, self.url))
        if a.attempt is not None:
            self.attempt = a.attempt
        if a.state == ghactions.NONE:
            if a.run is not None and a.status not in NOT_STARTED and not self.started:
                self.start_run(a)
            return None
        if a.state == ghactions.RED and a.conclusion == STARTUP_FAILURE and not self.started:
            raise landroute.Fallback('the run %s concluded %s: nothing ran' % (a.url,
                                                                                STARTUP_FAILURE))
        if not self.started:            # an end seen first: the run started and ended
            self.start_run(a, say=False)
        if a.state == ghactions.PASS:
            return a.record, a
        if a.state == ghactions.RED:
            return None, 'the run %s: %s' % (a.url, a.why)
        return None, a.why
