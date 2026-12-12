"""kitlib.hubsite.apidemo: the api's demo reviewer routes ("Demo reviewers" below), the owner's
admin of the demo listener's roster (kitlib.hubsite.reviewers). kitlib.hubsite.api re-exports
every name here.

Demo reviewers. Every route is OWNER: a reviewer's email is the owner's to see and no agent's,
so the listing is no ANY read either. The roster is the Api's `reviewers` (an ApiConfig field,
a reviewers.Roster that kitlib.hubsite.serve makes); with none, every route is `unavailable`.
  GET demo/reviewers                   {reviewers: [{name, email, projects}]}, by name
  POST demo/reviewers                  {email, projects}: a new reviewer, under a pseudonym the
                                       roster draws; answers {name}. `conflict` when the email
                                       is on the roster already or it is full
  POST demo/reviewers/{id}/projects    {projects}: that reviewer's projects, in place of theirs
  POST demo/reviewers/{id}/delete      {}: that reviewer is removed and refused from then on
`projects` is a list of project names (kitlib.demosite.artifacts.PROJECT). A pseudonym that is on no row
is `not_found`. A roster file that cannot be written is `store`, and nothing changed, except for
a delete: the reviewer is out at once and stays out until the hub restarts (the message says
so). The Access application's own email list is changed in Cloudflare, never here.
"""
from .apibase import _fields
from .store import HubError

UNAVAILABLE = 'the demo reviewer list is not available on this server'


def _roster(api):
    roster = getattr(api, 'reviewers', None)
    if roster is None:
        raise HubError('unavailable', UNAVAILABLE)
    return roster


def demo_reviewers_list(api, req):
    return {'reviewers': _roster(api).listing()}


def demo_reviewers_add(api, req):
    roster = _roster(api)
    b = _fields(req, ('email', 'projects'), required=('email', 'projects'))
    return {'name': roster.add(b['email'], b['projects'])}


def demo_reviewers_projects(api, req):
    roster = _roster(api)
    b = _fields(req, ('projects',), required=('projects',))
    name = req.params['id']
    roster.set_projects(name, b['projects'])
    return {'name': name}


def demo_reviewers_delete(api, req):
    roster = _roster(api)
    _fields(req, ())
    name = req.params['id']
    roster.remove(name)
    return {'name': name}
