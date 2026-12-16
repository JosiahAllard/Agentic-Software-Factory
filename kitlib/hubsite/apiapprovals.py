"""kitlib.hubsite.apiapprovals: the api's approval routes: add, decide, apply, consume, withdraw,
supersede, verify and applied (kitlib.ownerfiles.approvals holds the rules). kitlib.hubsite.api
re-exports every name here.

Approvals (kitlib.ownerfiles.approvals holds the rules; these routes only carry them). POST approvals
(AGENT) adds a pending request: the base of each file is read with git from this machine's
checkout of the request's repo (Api's checkout; no checkout is `invalid`, field repo, and a base
that is not the file at head is `invalid`, field files), and the unified diff lines the page
shows are stored in the document as `diff`, and for the PM repository's policy file
(onboard.POLICY_PATH) the lines of what it widens as `widens` (onboard.widens); a file request
may name the `branch` the change is applied on, which the decision's signature covers, and an
`onboard` {name, path}, the launcher.repos entry its approval adds (signed too): a repository the hub has no checkout of is
then read at that folder, once kitlib.hubsite.onboard passes it, and one the hub has at another
folder, or a name the hub already uses for another repository or folder, is `invalid`, field
onboard (_onboard_root, _onboard_problem). POST approvals/{id}/decide (APPROVER) writes
the owner's decision, signed with Api's approval_key; an approve of a file request then applies
it (_applied, kitlib.ownerfiles.apply, docs/hub-approvals.md "Applying"; an onboarding
request's entry is added first, once its stored signature and _onboard_problem pass again, and
one refused leaves it approved with the reason; one that holds the policy file must be this
machine's and load, _policy_loads, and one that holds it or a group rules file must be at its
base at HEAD, _at_base): the change is
committed on the request's branch in its one linked worktree of the checkout, and the approval
consumed by that commit with `applied` {by, branch, worktree}; one that cannot be applied stays
approved with `apply` {at, error}, and the answer says `applied` false and why. POST
approvals/{id}/apply (OWNER, `if_version` optional) applies an approved file request again, the
same way. A file request is consumed by that apply only: no route takes a commit from an agent,
so none can spend an approval the hub has not applied. POST approvals/{id}/consume (AGENT) marks
an op approval used (below). Decide and consume take the `if_version` the caller read and are
pinned to it, and an ApprovalError is answered as a HubError of its code and field. POST
approvals/{id}/delete (AGENT) withdraws a request still undecided (pending, or
expired undecided: a decided one is `conflict`, field status): the body gives `from` (a
coordinator session of the approval's repo, Api.coordinator_keys: its name or an agent entry
with no `by`, never an extra session; a claim, as approvals store no requester) and `if_version`; an approval whose repo has no configured coordinator is
`forbidden`, field from. A file request may give `record` {repo, id} (checked as a question's, _bound): the record
waits on the owner until the approval is decided (park_item, `until: owner approval:A-n
decided`), and the withdrawal drops that line (unpark_item); an op request takes none. POST
approvals/{id}/supersede (AGENT) marks a decided approval nobody consumed superseded
(approvals.supersede_fields): the body gives `from` (a coordinator session of the approval's
repo, Api.coordinator_keys, never an extra session: a claim, as for a withdrawal), `by` (the approval that replaces it,
which must exist, or a commit this machine's checkout of the repo has on main as last fetched,
approvals.on_main) and `if_version`; it leaves pending and is never consumed. GET approvals/{id}/verify
(AGENT, query repo, head, files as JSON {path: blob} and an optional commit) answers
{ok, valid, why} and never the key or the sig; an unknown id is valid false, approvals.WHY_UNKNOWN.
GET approvals/{id}/applied (AGENT, query commit) answers {ok, valid, why}: whether the commit,
in this machine's checkout of the approval's repo, is the hub's application of it
(approvals.applied_error: the signed fields, the key and git, never the stored status or commit,
and no clock), what a coordinator start asks of a policy-file commit not the owner's
(kitlib.coordinatorstart.configcheck).
An approval of kind `op` (one run of a delegated operation, docs/delegations.md "Hub approvals")
is added with kind, op, repo, line, title and optional reason and what, and no checkout is read;
any other kind is `invalid`, field kind. It is consumed with args_sha256 (a `commit` is
`invalid`, field commit: a change is consumed by the hub's apply), and verified with the query
kind=op, op, repo and args (the line's sha256), which answers its version too, the pin of the
consume that follows.
GET snapshot carries `strong`: true only on the strong owner's call (Request.strong), so the page
shows Approve and Deny as usable; the decide route checks the role itself all the same.
"""
import functools
import json

from . import attachments, schema
from .apibase import _fields, _invalid, _pin, _q, _text, _version, _via, _when
from .apipark import _park_now, _unpark_now
from .apirecord import _bound, _no_record, _withdrawn
from .store import HubError


# approvals: imported in each route, not at the top (no cycle needs it now; kept)
def _approval(make, *args):
    from kitlib.ownerfiles import approvals as ap
    try:
        return make(*args)
    except ap.ApprovalError as e:
        raise HubError(e.code, e.message, e.field)


def _coordinator_claim(api, b, doc_id, d, what):
    """The `from` b gives, checked against the coordinator sessions of d's repository
    (Api.coordinator_keys: its name or an agent entry with no `by`): refused `forbidden`, field
    from, when it is none of them (an extra session is none), or when the repository has none. A claim, as _creator's: all agents share one token."""
    claimed = b['from'].strip()
    allowed = api.coordinator_keys(d.get('repo'))
    if claimed not in allowed:
        held = ' or '.join(allowed) if allowed else 'no one: its repository has no coordinator'
        raise HubError('forbidden', '%s is for %s: only they can %s it (%s was given)'
                       % (doc_id, held, what, ascii(claimed)), 'from')
    return claimed


def approvals_add(api, req):
    """A new pending request. A file request must name the `branch` it is applied on (new_doc
    checks a given one, this a missing one); it may give `record` {repo, id} (_bound, checked
    last): the record waits on the owner until the approval is decided (park_item); an op
    request takes none. A file request's `attachments` are bound as it is written, and a local
    file its title or reason names unattached is a warning (attachments.add); an op request
    takes none."""
    from kitlib.ownerfiles import approvals as ap
    kind = req.body.get('kind') if isinstance(req.body, dict) else None
    if kind is not None:
        if kind != ap.KIND_OP:
            raise _invalid('kind is %r or absent, not %r' % (ap.KIND_OP, kind), 'kind')
        _no_record(req, 'an op approval takes no record: only a file approval parks one')
        b = _fields(req, ('kind', 'op', 'repo', 'line', 'title', 'reason', 'what'))
        doc = _approval(ap.new_op_doc, b.get('op'), b.get('repo'), b.get('line'), b.get('title'),
                        _when(api.clock(), ''), b.get('reason'), b.get('what'))
        return api.add(ap.COLLECTION, doc, req)
    b = _fields(req, ('repo', 'title', 'head', 'files', 'reason', 'record', 'branch',
                      'attachments', 'onboard'))
    doc = _approval(ap.new_doc, b.get('repo'), b.get('title'), b.get('head'), b.get('files'),
                    _when(api.clock(), ''), b.get('reason'), b.get('branch'), b.get('onboard'))
    if 'branch' not in doc:
        raise _invalid('a file request names the branch the hub applies it on (as kit/<slug>)',
                       'branch')
    root = _onboard_root(api, doc) if 'onboard' in doc else api.checkout(doc['repo'])
    if not root:
        raise _invalid('this machine has no checkout of %s' % doc['repo'], 'repo')
    from . import onboard
    lines = []
    for f in doc['files']:
        base, why = ap.read_base(root, doc['head'], f['path'], f['base_blob'])
        if why:
            raise _invalid('%s: %s' % (f['path'], why), 'files')
        lines.extend(ap.diff(f['path'], base, f['content']))
        if f['path'] == onboard.POLICY_PATH:
            doc['widens'] = onboard.widens(base, f['content'])
    doc['diff'] = lines
    if 'record' in b:               # checked last: the one part that reads a backlog
        doc['record'] = _bound(api, b['record'], 'approval')
    if 'attachments' in b:
        doc['attachments'] = b['attachments']
    out = attachments.add(api, ap.COLLECTION, doc, req, [('title', doc.get('title')),
                                                         ('reason', doc.get('reason'))])
    if 'record' in doc:
        return _park_now(api, out['id'], out, _via(req))
    return out


def _onboard_root(api, doc):
    """The checkout an onboarding request `doc` is read in: its onboard folder, when
    _onboard_problem passes it. `invalid`, field onboard, otherwise."""
    entry = doc['onboard']
    why = _onboard_problem(api, doc['repo'], entry.get('name'), entry.get('path'))
    if why:
        raise _invalid(why, 'onboard')
    return entry['path']


def _hub_aliases(api):
    """{other name, lowercased: repository} of every name the hub knows a repository by besides
    its own: each sessions.json session key (the store's known_repos.session_keys) and each hub
    repos/ document's alias."""
    out = {}
    keys = getattr(api.store.known_repos, 'session_keys', None)     # {repo: [hub keys]}
    for repo, ks in (keys() if keys else {}).items():
        for k in ks:
            if isinstance(k, str) and k.strip() and isinstance(repo, str):
                out.setdefault(k.strip().lower(), repo)
    for doc_id, d in sorted(api.store.docs('repos').items()):
        own = d.get('name') if isinstance(d.get('name'), str) and d['name'].strip() else doc_id
        for a in d.get('aliases') if isinstance(d.get('aliases'), list) else ():
            if isinstance(a, str) and a.strip():
                out.setdefault(a.strip().lower(), own.strip())
    return out


def _onboard_problem(api, repo_id, name, path):
    """Why {name: path} cannot be the launcher.repos entry of repo_id on this hub, or None,
    checked at add, decide and apply alike: onboard.problem (the folder, launcher.repos), the
    hub's checkout of repo_id at another folder (Api.checkout), and onboard.hub_clash against
    every name the hub has (_hub_aliases, Api.repo_roots). The hub's names that cannot be read
    refuse: the check is not skipped."""
    from kitlib.git import repo as gitrepo
    from . import onboard
    why = onboard.problem(name, path, repo_id)
    if why:
        return why
    root = api.checkout(repo_id)
    if root and gitrepo.real(root) != gitrepo.real(path):
        return 'this machine has %s at %s, not %s' % (repo_id, root, path)
    try:
        aliases, roots = _hub_aliases(api), list(api.repo_roots())
    except Exception as e:          # noqa: BLE001 - a list that cannot be read refuses
        return "the hub's repositories cannot be listed to check the name: %s" % e
    return onboard.hub_clash(name, path, aliases, roots)


def approvals_decide(api, req):
    from kitlib.ownerfiles import approvals as ap
    b = _fields(req, ('decision', 'if_version'))
    _pin(b, required=True)
    doc_id = req.params['id']
    d = api.doc(ap.COLLECTION, doc_id, b)
    changes = _approval(ap.decide_fields, api.approval_key(), doc_id, d, b.get('decision'),
                        _when(api.clock(), ''))
    if changes['status'] != ap.APPROVED or d.get('kind') is not None:
        return api.change(ap.COLLECTION, doc_id, d, changes, req, {'status': changes['status']})
    return _applied(api, req, doc_id, d, changes)


def approvals_apply(api, req):
    """The owner applies an approved file request again (one that could not be applied when it
    was approved): _applied."""
    from kitlib.ownerfiles import approvals as ap
    b = _fields(req, ('if_version',))
    _pin(b)
    doc_id = req.params['id']
    d = api.doc(ap.COLLECTION, doc_id, b)
    if d.get('kind') is not None:
        raise HubError('conflict', '%s is an op approval: only a change is applied' % doc_id,
                       'kind')
    status = ap.status_at(d, _when(api.clock(), ''))
    if status != ap.APPROVED:
        raise HubError('conflict', 'only an approved change is applied; %s is %s'
                       % (doc_id, status or 'malformed'), 'status')
    return _applied(api, req, doc_id, d, {})


def _narrowed(root, paths):
    """The backlog's narrowed-scope check of a commit of `paths` in `root`, as a probe of
    kitlib.ownerfiles.apply: why it refuses, or None."""
    from kitlib.backlog import narrowed
    refusal, _warnings = narrowed.check(root, sorted(paths))
    return '; '.join(refusal) if refusal else None


def _at_base(d, root, paths):
    """The probe of kitlib.ownerfiles.apply for a request `d` that holds a path the hub applies
    only at its signed base (kitlib.config.user EXACT_APPLY: the machine config, the group rules)
    among `paths`: every approved path must be its signed base_blob at HEAD in `root`, so the hub
    never merges such a file and commits the approved bytes, which GET applied then reads as the
    exact signed change. Why it refuses, or None (and None for any other paths)."""
    from kitlib.config import user as kuser
    from kitlib.git import cmd
    if not any(p == e or (e.endswith('/') and p.startswith(e)) for p in paths for e in kuser.EXACT_APPLY):
        return None
    for f in d.get('files') or []:
        r = cmd.call(['rev-parse', '--verify', '-q', 'HEAD:' + f['path']], root)
        at_head = cmd.text(r.out).strip() if r.rc == 0 else None
        if at_head != f.get('base_blob'):
            return 'HEAD changed %s since the request: ask again' % f['path']
    return None


def _policy_loads(d, root, paths):
    """The probe of kitlib.ownerfiles.apply for a request `d` that holds the PM repository's
    policy file (onboard.POLICY_PATH) among `paths`: why it refuses, or None (and None for any
    other paths, a group rules file among them). The file in `root` must be this machine's machine
    config (locate()), and the machine config must load with the approved content
    (user.policy_problem, beside locate()'s local.json). Run before the commit point, so a file
    that does not load is never committed; _at_base has already held every path at its base."""
    import os
    from kitlib.config import user as kuser
    from . import onboard
    if onboard.POLICY_PATH not in paths:
        return None
    loc = kuser.locate()
    full = os.path.join(root, *onboard.POLICY_PATH.split('/'))
    if os.path.normcase(os.path.abspath(full)) != os.path.normcase(os.path.abspath(loc.path)):
        return 'not this machine\'s machine config (%s)' % loc.path
    content = None
    for f in d.get('files') or []:
        if f['path'] == onboard.POLICY_PATH:
            content = f.get('content')
    if content is None:
        return 'the approval deletes the machine config: it is changed, never removed'
    why = kuser.policy_problem(content, loc)
    return 'the machine config does not load with it: %s' % why if why else None


def _onboarded(api, doc_id, d, key, now):
    """For an onboarding request `d` (the decision merged in), its launcher.repos entry added
    (kitlib.hubsite.onboard): None, or why not. None for any other request. Nothing is written
    before the stored signature passes (approvals.check, with key and now: the onboard entry is
    signed, so one changed in the store file after the decision is refused here, not only later
    by the apply), nor before _onboard_problem passes it again (the folder and the hub's names
    may have changed since the request)."""
    entry = d.get('onboard')
    if not isinstance(entry, dict):
        return None
    from kitlib.ownerfiles import approvals as ap
    from . import onboard
    name, path = entry.get('name'), entry.get('path')
    if ap.approved_files(d) is None:
        return 'onboarding %s: hub:%s is not a well-formed file approval' % (name, doc_id)
    ok, why = ap.check(key, doc_id, d, d.get('repo'), d.get('head'),
                       {f['path']: f.get('blob') for f in d['files']}, now)
    if not ok:
        return 'onboarding %s: hub:%s cannot be applied: %s' % (name, doc_id, why)
    why = _onboard_problem(api, d.get('repo'), name, path) or onboard.add(name, path)
    return 'onboarding %s: %s' % (name, why) if why else None


def _applied(api, req, doc_id, d, decided):
    """Apply the file request `doc_id`, approved once `decided` (the decision's fields, {} for one
    already approved) is merged into its document `d` (kitlib.ownerfiles.apply), an onboarding
    request's launcher.repos entry added first (_onboarded), and write the
    decision and what came of it in one write pinned to `d`: consumed by the commit, with
    `applied`, or `apply` {at, error} with the approved status. The write's result, with
    `status`, `applied` (true or false) and `commit` or `why`. A write that fails after the
    commit puts the commit back (apply.undo) and raises, so nothing is written."""
    from kitlib.ownerfiles import apply as applier
    from kitlib.ownerfiles import approvals as ap
    pinned, d = d, dict(d, **decided)
    now, key, branch = _when(api.clock(), ''), api.approval_key(), d.get('branch')
    done, worktree, why = None, None, _onboarded(api, doc_id, d, key, now)
    if not why:     # an entry just added is a checkout at once (servesources reads it live)
        root = api.checkout(d.get('repo')) or (d.get('onboard') or {}).get('path')
        if not root:
            why = 'this machine has no checkout of %s' % d.get('repo')
        else:
            worktree, why = applier.worktree_for(root, branch)
    if worktree:
        done, why = applier.apply(worktree, branch, doc_id, d, key, now,
                                  checks=(_narrowed, functools.partial(_at_base, d),
                                          functools.partial(_policy_loads, d)))
    if done is None:
        out = api.change(ap.COLLECTION, doc_id, pinned,
                         dict(decided, apply={'at': api.clock(), 'error': why}), req)
        return dict(out, status=d.get('status'), applied=False, why=why)
    try:
        changes = dict(decided, applied={'by': 'hub', 'branch': branch, 'worktree': worktree},
                       **ap.consume_fields(key, doc_id, d, done.commit, now))
        out = api.change(ap.COLLECTION, doc_id, pinned, changes, req)
    except Exception as e:      # noqa: BLE001 - the commit is put back on any failure, then raised
        failed = applier.undo(done)
        if failed or not isinstance(e, HubError):
            raise HubError('conflict', '%s was committed as %s but could not be consumed (%s); %s'
                           % (doc_id, done.commit[:12], e, '; '.join(failed) if failed else
                              'the commit was put back'), 'id')
        raise
    return dict(out, status=ap.CONSUMED, applied=True, commit=done.commit)


def approvals_consume(api, req):
    """An op approval used once (approvals.consume_op_fields). A change approval is consumed
    only by the hub's own apply (_applied): a `commit` here is refused, so an agent cannot spend
    one the owner approved and the hub has not applied."""
    from kitlib.ownerfiles import approvals as ap
    b = _fields(req, ('args_sha256', 'if_version'), required=('args_sha256',))
    _pin(b, required=True)
    doc_id = req.params['id']
    d = api.doc(ap.COLLECTION, doc_id, b)
    changes = _approval(ap.consume_op_fields, api.approval_key(), doc_id, d,
                        b['args_sha256'], _when(api.clock(), ''))
    return api.change(ap.COLLECTION, doc_id, d, changes, req, {'status': changes['status']})


def approvals_delete(api, req):
    """A coordinator of the approval's repository takes back an undecided request, pending or
    expired undecided (approvals.withdraw_check): the `from` is a claim (_coordinator_claim), as
    an approval stores no requester. The line the request parked on its record is
    dropped (unpark_item); the record's other lines stay."""
    from kitlib.ownerfiles import approvals as ap
    b = _fields(req, ('from', 'if_version'), required=('from',))
    _pin(b, required=True)
    _text(b, 'from')
    doc_id = req.params['id']
    d = api.doc(ap.COLLECTION, doc_id, b)
    _coordinator_claim(api, b, doc_id, d, 'withdraw')
    _approval(ap.withdraw_check, d, _when(api.clock(), ''))
    out = _withdrawn(api, ap.COLLECTION, doc_id, d)
    return _unpark_now(api, doc_id, d.get('record'), out)


def approvals_supersede(api, req):
    """A coordinator session of the approval's repository (coordinator_keys: never an extra
    session) marks a decided
    approval nobody consumed superseded by another approval or a commit on main
    (approvals.supersede_fields, on_main). The `from` is a claim (_coordinator_claim), checked
    before anything else about the approval is said; the decision and the stored status
    stay."""
    from kitlib.ownerfiles import approvals as ap
    b = _fields(req, ('from', 'by', 'if_version'), required=('from', 'by'))
    _pin(b, required=True)
    _text(b, 'from')
    doc_id = req.params['id']
    d = api.doc(ap.COLLECTION, doc_id)
    claimed = _coordinator_claim(api, b, doc_id, d, 'mark superseded')
    d = api.doc(ap.COLLECTION, doc_id, b)
    by = b['by']
    changes = _approval(ap.supersede_fields, doc_id, d, by, claimed, _when(api.clock(), ''))
    if ap.APPROVAL_ID.match(by):
        if api.store.get(ap.COLLECTION, by) is None:
            raise _invalid('there is no approval %s' % by, 'by')
    else:
        root = api.checkout(d.get('repo'))
        if not root:
            raise _invalid('this machine has no checkout of %s to find %s in'
                           % (d.get('repo'), by), 'by')
        reached, why = ap.on_main(root, by)
        if not reached:
            raise _invalid('main as last fetched does not reach %s%s'
                           % (by, ': %s' % why if why else ''), 'by')
    return api.change(ap.COLLECTION, doc_id, d, changes, req, {'superseded': changes['superseded']})


def approvals_verify(api, req):
    from kitlib.ownerfiles import approvals as ap
    doc_id = req.params['id']
    d = api.store.get(ap.COLLECTION, doc_id) if schema.check_id(doc_id) is None else None
    if d is None:
        return {'ok': True, 'valid': False, 'why': ap.WHY_UNKNOWN}
    if _q(req, 'kind') == ap.KIND_OP:
        valid, why = ap.check_op(api.approval_key(), doc_id, d, _q(req, 'op'), _q(req, 'repo'),
                                 _q(req, 'args'), _when(api.clock(), ''))
        return {'ok': True, 'valid': valid, 'why': why, 'version': _version(d)}
    try:
        blobs = json.loads(_q(req, 'files'))
    except ValueError:
        blobs = None                # check() answers WHY_FILES
    # a commit given, even empty, is checked: only an absent one leaves it out
    commit = _q(req, 'commit') if 'commit' in (req.query or {}) else None
    valid, why = ap.check(api.approval_key(), doc_id, d, _q(req, 'repo'), _q(req, 'head'), blobs,
                          _when(api.clock(), ''), commit)
    return {'ok': True, 'valid': valid, 'why': why}


def approvals_applied(api, req):
    """Whether the commit `commit` is the hub's application of the file approval (module
    docstring): {ok, valid, why}, failing closed at each step. The commit is 40 lowercase hex
    before any git call (approvals.applied_error)."""
    from kitlib.ownerfiles import approvals as ap
    doc_id = req.params['id']
    d = api.store.get(ap.COLLECTION, doc_id) if schema.check_id(doc_id) is None else None
    if d is None:
        return {'ok': True, 'valid': False, 'why': ap.WHY_UNKNOWN}
    root = api.checkout(d.get('repo'))
    if not root:
        return {'ok': True, 'valid': False,
                'why': 'this machine has no checkout of %s' % d.get('repo')}
    why = ap.applied_error(api.approval_key(), doc_id, d, root, _q(req, 'commit'))
    return {'ok': True, 'valid': not why, 'why': why}
