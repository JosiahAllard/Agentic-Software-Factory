"""kitlib.hubjobs.demo_feedback: the hub server's job that brings new demo feedback to the
coordinator of the repository its project is bound to (docs/hub-push.md "Timed jobs";
docs/hub-mcp.md "Demo versions").

  make(sources) -> jobs.Job | None   the job; None when the hub serves no demo artifact store
  FeedbackJob(store, repo_name)      its run(ctx): one pass

Every EVERY_S the job reads each project the store serves (artifacts.Store.projects) and its
feedback with each entry's triage mark (kitlib.demosite.triage.annotated). A project with an
entry not yet marked raises one job event, word EVENT, detail `<repo>:<project>:<entry count>`:
`repo` the configured name of the repository whose origin is the project's manifest repo (the
Api's own repo_name, Sources.repo_name), the count the project's entries, which only grows. The
push worker sends it to that repository's coordinator (push.JOB_EACH, whose text is the
triage steps). A detail is raised once by this job object (`told`, in memory): a hub restart
raises each project still untriaged once more, and new feedback (a new count) raises again.

Outcomes: an event raised is a success whose note names the details; nothing new is a skip
(with a note for a project whose repository is not configured here); a project whose feedback
cannot be read is a note, and a failure when no event was raised (health shows it). A project
whose every version's kind is switched off is not in Store.projects(), so it is never raised.
"""
from kitlib.demosite import feedback, triage
from kitlib.hubsite import jobs

NAME = 'demo-feedback'
EVENT = 'demo-feedback'
EVERY_S = 300


class FeedbackJob(object):
    def __init__(self, store, repo_name):
        self.store = store
        self.repo_name = repo_name
        self.told = set()

    def __call__(self, ctx):
        raised, notes, failed = [], [], 0
        for project, repo_id, _versions in self.store.projects():
            if ctx.stop.is_set():
                break
            try:
                entries = triage.annotated(self.store.root, project)
            except feedback.Refused as e:
                notes.append('%s: %s' % (project, e.message))
                failed += 1
                continue
            if all(e['triage'] is not None for e in entries):
                continue
            try:
                name = self.repo_name(repo_id) if self.repo_name is not None else None
            except Exception:       # noqa: BLE001 - no name: the project is noted, not raised
                name = None
            if not name:
                notes.append('%s: no configured repository has origin %s' % (project, repo_id))
                continue
            detail = '%s:%s:%d' % (name, project, len(entries))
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
    store = getattr(sources, 'demo_store', None)
    if store is None:
        return None                     # the demo artifact store is off on this hub
    return jobs.Job(NAME, EVERY_S, FeedbackJob(store, getattr(sources, 'repo_name', None)))
