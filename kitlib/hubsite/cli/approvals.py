"""kitlib.hubsite.cli.approvals: the approvals verb of tools/hub.py.

  hub.py approvals [--status S] [--repo R]          `A-1 pending [repo] title` for each request
                                                     for the owner's approval, its status read
                                                     now (an expired one says expired;
                                                     kitlib.ownerfiles.approvals status_at)
  hub.py approvals show A-1                         its status, repo, head, the branch it is
                                                     committed on, title and reason, what a
                                                     policy-file change widens (`widens ...`),
                                                     then `<path> <base_blob> -> <blob>` per file
  hub.py approvals add --title T (--file PATH CONTENT_FILE [--file ...] | --from-template G
        [--field K=V ...]) [--checkout DIR] [--repo R] [--head SHA] [--reason TEXT] [--record REPO:ID] [--attach FILE ...] [--onboard NAME]
                                                     `REQUESTED A-001`: asks the owner to approve
                                                     writing each PATH (relative to the repo top)
                                                     as CONTENT_FILE's exact UTF-8 bytes; its base
                                                     is PATH's blob at --head (default: HEAD of
                                                     the checkout DIR, default .), none for a new
                                                     file; --repo defaults to DIR's origin.
                                                     --from-template G: the files are group G's
                                                     template (the data repo's .pm-kit/groups/G/repo/,
                                                     each checked as an owner file) rendered with
                                                     DIR's own .kit.json fields and each --field
                                                     (kitlib.machinesetup.repo). It only
                                                     asks: no delete, no --from (kitlib.ownerfiles.request);
                                                     --record: the record waits on the owner until
                                                     the request is decided (the hub parks it);
                                                     --attach: a file the card shows (as for a
                                                     question), repeatable; --onboard: the
                                                     approval also adds NAME = DIR's main checkout
                                                     to launcher.repos (docs/hub-approvals.md
                                                     "Onboarding a repository")
  hub.py approvals apply A-1 [--if-version V]       `APPLIED A-1 <commit>`, or `UNAPPLIED A-1:
                                                     <why>` and exit 1: the owner has the hub
                                                     apply an approved change again, on the
                                                     request's branch in its linked worktree
                                                     (docs/hub-approvals.md "Applying"; an
                                                     approve applies it the first time)
  hub.py approvals withdraw A-1 --from KEY --if-version V    `WITHDRAWN A-1`
                                                     the requester takes back a request still
                                                     undecided, expired or not (KEY: a
                                                     coordinator session of its repo, since
                                                     approvals store no from); a decided one is
                                                     refused; its record's line is dropped
  hub.py approvals supersede A-1 --by A-2|SHA --from KEY --if-version V
                                                    `SUPERSEDED A-1 by A-2`: a coordinator
                                                     session of its repo (any sessions.json key
                                                     whose agent is set and whose repo is the
                                                     approval's) marks a decided
                                                     approval nobody consumed superseded by
                                                     approval A-2 or commit SHA (40 hex, on main
                                                     as last fetched); it leaves pending, keeps
                                                     the owner's decision and is never consumed
"""
import datetime
import os
import re
import shutil
import tempfile

from kitlib import hubvalidate
from kitlib.hubclient import client
from kitlib.hubclient import errors as huberrors
from kitlib.hubsite.cli import common
from kitlib.ownerfiles import approvals as ownerapprovals

GROUP = re.compile(r'^[A-Za-z0-9_-]+$')


def _template_files(a, scratch):
    """[(path, content_file)] for `approvals add --from-template`: the group's template files
    (kitlib.config.user TEMPLATE_DIR, tracked in the data worktree) each checked as an owner file
    (kitlib.ownerfiles.committed problem, the hub asked as the coordinator start asks), rendered by
    kitlib.machinesetup.repo with the member's own fields, and written under `scratch`."""
    from kitlib.config import user as kuser
    from kitlib.git import cmd
    from kitlib.machinesetup import repo as setup
    from kitlib.ownerfiles import committed
    group, pm = a.from_template, kuser.locate().pm      # pm: the data worktree
    if not GROUP.match(group):
        raise huberrors.ServeError("--from-template '%s' is not a group name" % group)
    if not pm:
        raise huberrors.ServeError('no data repo: the group template cannot be read')
    hub = common.hub(a)

    def confirm(doc_id, sha):
        return hub.get('/approvals/%s/applied' % client.part(doc_id), client.AGENT, {'commit': sha})
    prefix = kuser.GROUPS_DIR + group + '/' + kuser.TEMPLATE_DIR
    try:
        tracked = committed.git(cmd.call, ['ls-files', '--', prefix], pm).splitlines()
        lines = [l for l in (committed.problem(pm, rel, rel, confirm=confirm) for rel in tracked) if l]
        top = committed.git(cmd.call, ['rev-parse', '--show-toplevel'], a.checkout)
    except RuntimeError as e:
        raise huberrors.ServeError(str(e))
    if lines:
        raise huberrors.ServeError('the %s template is not the owner\'s: %s' % (group, '; '.join(lines)))
    head = a.head or 'HEAD'

    def head_files(rel):
        r = cmd.call(['show', '%s:%s' % (head, rel)], top)
        return cmd.text(r.out or b'') if r.rc == 0 else None
    try:
        out = setup.render_template(os.path.join(pm, *prefix.split('/')),
                                    [rel[len(prefix):] for rel in tracked],
                                    setup.member_fields(top), setup.read_fields(getattr(a, 'field', None)), head_files)
    except setup.Refused as e:
        raise huberrors.ServeError(str(e))
    files = []
    for rel, text in sorted(out.items()):
        path = os.path.join(scratch, *rel.split('/'))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w', encoding='utf-8', newline='\n') as f:
            f.write(text)
        files.append((rel, path))
    return files


def approvals(a, out, stop=None):
    """The requests from GET /snapshot (the api has no route that lists approvals), each with
    its status read now: approvals.status_at applies the expiry, `malformed` for a bad document.
    add posts one request (kitlib.ownerfiles.request): it never decides or consumes one. apply is
    the owner's (approvals.apply_approved)."""
    if a.sub == 'apply':
        got = ownerapprovals.apply_approved(common.hub(a), a.id, a.if_version)
        if got.get('applied') is not True:
            raise huberrors.ServeError('UNAPPLIED %s: %s' % (a.id, got.get('why')))
        return common.wrote(a, out, got, 'APPLIED %s %s' % (a.id, got.get('commit')))
    if a.sub == 'withdraw':
        got = common.hub(a).post(common.one('approvals', a) + '/delete', client.AGENT,
                                 common.edits(a, {}))
        return common.wrote(a, out, got, 'WITHDRAWN %s' % got.get('id'))
    if a.sub == 'supersede':
        got = common.hub(a).post(common.one('approvals', a) + '/supersede', client.AGENT,
                                 common.edits(a, {'by': a.by}))
        return common.wrote(a, out, got, 'SUPERSEDED %s by %s' % (got.get('id'), a.by))
    if a.sub == 'add':
        from kitlib.ownerfiles import request as ownerrequest  # here: 150 ms the other verbs do not pay
        if getattr(a, 'field', None) and not getattr(a, 'from_template', None):
            raise huberrors.ServeError('--field needs --from-template')
        scratch = tempfile.mkdtemp(prefix='approvals-template-') if getattr(a, 'from_template', None) \
            else None
        try:
            files = _template_files(a, scratch) if scratch else [tuple(f) for f in a.files]
            body = ownerrequest.build(a.checkout, a.title, files,
                                    repo=getattr(a, 'repo', None), head=a.head, reason=a.reason,
                                    record=a.record, onboard=getattr(a, 'onboard', None))
        except ownerrequest.RequestError as e:
            raise huberrors.ServeError(e.message)
        finally:
            if scratch:
                shutil.rmtree(scratch, ignore_errors=True)
        hub = common.hub(a)
        attached = common.attach(hub, a.attach, client.AGENT)
        if attached:
            body['attachments'] = attached
        got = ownerrequest.request(hub, body)
        return common.wrote(a, out, got, 'REQUESTED %s' % got.get('id'))
    docs = (common.hub(a).get('/snapshot', client.ANY, {'collections': 'approvals'})
            .get('collections') or {}).get('approvals') or {}
    now = datetime.datetime.now(datetime.timezone.utc)
    items = [dict(docs[k], id=k, status=ownerapprovals.status_at(docs[k], now) or 'malformed')
             if isinstance(docs[k], dict) else {'id': k, 'status': 'malformed'}
             for k in sorted(docs, key=hubvalidate.natural)]
    if a.sub == 'show':
        d = next((d for d in items if d['id'] == a.id), None)
        if d is None:
            raise huberrors.ServeError('no approval %s' % a.id)
        onboard = d.get('onboard') if isinstance(d.get('onboard'), dict) else None
        widens = d.get('widens') if isinstance(d.get('widens'), list) else []
        lines = [common.item(d), 'head %s' % d.get('head')] + (
            ['branch %s' % d['branch']] if d.get('branch') else []) + (
            ['reason %s' % d['reason']] if d.get('reason') else []) + (
            ['onboard launcher.repos %s = %s' % (onboard.get('name'), onboard.get('path'))]
            if onboard else []) + [
            'widens %s' % line for line in widens if isinstance(line, str)]
        note = d.get('superseded')
        if isinstance(note, dict):
            lines.append('superseded by %s from %s at %s'
                         % (note.get('by'), note.get('from'), note.get('at')))
        lines += ['%s %s -> %s' % (f.get('path'), f.get('base_blob') or 'new',
                                   f.get('blob') or 'deleted')
                  for f in d.get('files') or [] if isinstance(f, dict)]
        return common.show(a, out, d, lines)
    status, repo = getattr(a, 'status', 'all'), getattr(a, 'repo', '').strip().lower()
    items = [d for d in items if status in ('all', d['status'])
             and (not repo or str(d.get('repo') or '').strip().lower() == repo)]
    return common.show(a, out, {'items': items}, [common.item(d) for d in items])
