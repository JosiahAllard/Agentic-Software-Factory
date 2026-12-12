"""kitlib.hubjobs.demo_feedback: the hub server's job that brings new demo feedback to the
coordinator of the repository its project is bound to (docs/hub-push.md "Timed jobs";
docs/hub-mcp.md "Demo versions").

  make(sources) -> jobs.Job | None     the job; None when the hub serves no demo artifact store
  FeedbackJob(untriaged, repo_name)    its run(ctx): one pass

The job imports nothing from kitlib.demosite: the server hands it Sources.demo_untriaged, a
callable giving each project of the opened store as (project, repo_id, untriaged, total,
problem) (kitlib.demosite.triage.counts), and Sources.repo_name, the Api's own map from a
repo_id to the configured repository name.

Every EVERY_S a project with an entry not yet marked raises one job event, word EVENT, detail
`<repo>:<total>:<project>`: `repo` the configured name of the repository whose origin is the
project's manifest repo, `total` the project's entry count, which only grows. The push worker
sends it to that repository's coordinator (push.JOB_EACH, whose text is the triage steps). The
push's header cuts the detail at 64 characters and writes any other character as `_`, so the
count comes before the project: a long or unusual project name is what the header loses, and
demo_versions names it. A detail is raised once by this job object (`told`, in memory): a hub
restart raises each project still untriaged once more, and new feedback (a new count) raises
again.

Outcomes: an event raised is a success whose note names the details; nothing new is a skip
(with a note for a project whose repository is not configured here); a project whose feedback
cannot be read is a note, and a failure when no event was raised (health shows it). A project
whose every version's kind is switched off is not in the store's projects, so it is never raised.
"""
from kitlib.hubsite import jobs

NAME = 'demo-feedback'
EVENT = 'demo-feedback'
EVERY_S = 300


class FeedbackJob(object):
    def __init__(self, untriaged, repo_name):
        self.untriaged = untriaged
        self.repo_name = repo_name
        self.told = set()

    def __call__(self, ctx):
        raised, notes, failed = [], [], 0
        for project, repo_id, open_n, total, problem in self.untriaged():
            if ctx.stop.is_set():
                break
            if problem is not None:
                notes.append('%s: %s' % (project, problem))
                failed += 1
                continue
            if not open_n:
                continue
            try:
                name = self.repo_name(repo_id) if self.repo_name is not None else None
            except Exception:       # noqa: BLE001 - no name: the project is noted, not raised
                name = None
            if not name:
                notes.append('%s: no configured repository has origin %s' % (project, repo_id))
                continue
            detail = '%s:%d:%s' % (name, total, project)
            if detail in self.told:
                continue
            ctx.event(EVENT, detail)
            self.told.add(detail)
            raised.append(detail)
        if raised:
            return '; '.join(['raised ' + ', '.join(raised)] + notes)
        if failed:
            raise RuntimeError('; '.join(notes))
        return jobs.Skip('; '.join(notes) or 'no new feedback')


def make(sources):
    untriaged = getattr(sources, 'demo_untriaged', None)
    if untriaged is None:
        return None                     # the demo artifact store is off on this hub
    return jobs.Job(NAME, EVERY_S, FeedbackJob(untriaged, getattr(sources, 'repo_name', None)))
