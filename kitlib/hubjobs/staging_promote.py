"""kitlib.hubjobs.staging_promote: the hub server's trigger of a staging branch's promotion
(docs/modules/staging-design.md "The trigger"; docs/hub-push.md "Timed jobs").

  make(sources) -> jobs.Job          the job
  PromoteJob(roots, ...)             its run(ctx): one pass

Every EVERY_S the job looks at each repository launcher.repos names, read at each run (none: a
skip, NO_REPOS) (kitlib.staging.promote.look:
no fetch, the promote lock probed and let go again). Staging off there: nothing, and nothing
said. A promotion run holding the promote lock: nothing. Owed (an attempt a run left unfinished,
or "staging".promote_after_landings untested landings, or the oldest of them
promote_after_hours old, at a tip that has not ended red, refused, diverged or error): one
detached `tools/promote.py -C <repo>` (kitlib.lock.detach), which takes the promote lock itself
before anything else, so two starts never run twice.

An attempt that ended red, refused, diverged, failed or error raises one job event, word
`promote-<end>` (EVENTS), detail `<repo>:<sha10>`, and is marked announced in its record. Only
the words in JOB_EACH are pushed, each owed once per detail to the coordinator of the repository
it names (push.PushWorker.job_event); the rest are pushed to nobody. `promote-red`: its text tells
the coordinator to inspect and fix first (the attempt's `inspect`, kitlib.staging.culprit after_red), naming
`--fixed` and, after one failed fix or for a suspected flake, `--hunt`; it holds for a red that
already hunted too. A red attempt whose culprit hunt prepared a revert branch is word
`promote-revert` instead, detail `<repo>:<culprit's sha10>` (record.Attempt.event): in
JOB_EACH, and its text tells the coordinator to review the branch. A red the machine
window ended (its `machine`, kitlib.staging.promote MACHINE_WINDOW_S) is word
`promote-machine-red` instead, detail `<repo>:<sha10>`: in JOB_EACH, and its text says to fix
the machine or tool, not the tree (`--fixed` and `--hunt` refuse it), with the reasons in
`--status`, and that a new staging tip clears it. A hunt run by hand
(`tools/promote.py --hunt`) on a red already announced posts no item: its revert branch shows in
`--status` and in the run's own output.

Outcomes: a start is a success whose note names it; nothing to start is a skip; a repository
whose config or git cannot be read, whose look raised (an announce that failed: that end stays
unannounced and is pushed again next pass), or whose start failed, is a note on a success when
another repository started, else a failure (health shows it). The pass goes on to the next
repository either way.
"""
import os
import sys

from kitlib.hubsite import jobs

NAME = 'staging-promote'
EVERY_S = 600
EVENTS = ('red', 'refused', 'diverged', 'failed', 'error', 'revert', 'machine-red')  # promote-<word>
NO_REPOS = 'launcher.repos names no repository'


class PromoteFailed(Exception):
    """A repository could not be looked at, or its run could not be started."""


def start_run(root):
    """Start `tools/promote.py -C root` detached: `(pid, None)` or `(None, why)`."""
    from kitlib import kitroot
    from kitlib.lock import detach
    argv = detach.tool_command(sys.executable, kitroot.tool('promote'), ['-C', root])
    why = detach.missing(argv)
    if why:
        return None, why
    return detach.create(argv, root, dict(os.environ))


def _look(root, announce):
    from kitlib import config as kconfig
    from kitlib.staging import promote
    try:
        cfg = kconfig.load(root)
    except Exception as e:          # noqa: BLE001 - one repository's config never stops the pass
        return 'error', 'its .kit.json: %s: %s' % (type(e).__name__, e)
    return promote.look(root, cfg, announce)


class PromoteJob(object):
    """`roots()` -> {name: main checkout}; `look(root, announce)` and `start(root)` are
    _look's and start_run's signatures (tests pass their own)."""

    def __init__(self, roots, look=_look, start=start_run):
        self.roots, self.look, self.start = roots, look, start

    def __call__(self, ctx):
        started, notes, bad = [], [], []
        roots = self.roots()
        if not roots:
            return jobs.Skip(NO_REPOS)
        for name, root in sorted(roots.items()):
            if ctx.stop.is_set():
                break

            def announce(a, name=name):
                word, sha10 = a.event()
                ctx.event('promote-%s' % word, '%s:%s' % (name, sha10))
            try:
                verdict, note = self.look(root, announce)
            except Exception as e:  # noqa: BLE001 - one repository never stops the pass
                verdict, note = 'error', 'its look failed: %s: %s' % (type(e).__name__, e)
            if verdict == 'start':
                pid, why = self.start(root)
                if pid is None:
                    bad.append('%s: the run did not start: %s' % (name, why))
                else:
                    started.append('%s (%s, pid %s)' % (name, note, pid))
            elif verdict == 'error':
                bad.append('%s: %s' % (name, note))
            elif verdict in ('busy', 'idle'):
                notes.append('%s: %s' % (name, note))
        if bad and not started:
            raise PromoteFailed('; '.join(bad))
        if started:
            return 'started ' + ', '.join(started) + ('; ' + '; '.join(bad) if bad else '')
        return jobs.Skip('; '.join(notes) or 'staging is off in every repository')


def repo_roots(s):
    return dict(s.repos)


def make(sources):
    from kitlib.launcher import settings as lsettings
    home = getattr(sources, 'home', None)
    # launcher.repos is read at each run: a repository added after the hub started is looked at
    # on the next one, with no restart
    return jobs.Job(NAME, EVERY_S, PromoteJob(lambda: repo_roots(lsettings.load(home))))
