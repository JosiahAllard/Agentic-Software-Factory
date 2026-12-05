"""kitlib.hubsite.apicoords: the api's coordinator routes ("Coordinators" below): which repo
coordinators run, and the owner's start of one on an account. kitlib.hubsite.api re-exports every
name here.

Coordinators. GET coordinators (ANY) answers {repos, accounts, running, queued, last_start}:
`repos` one {repo, key, problem} per repo with an agent entry (kitlib.launcher.state
repo_coordinators: key null and `problem` set when its coordinator cannot be told); `accounts`
[{n, signed_in}] of launcher.accounts (Api's launcher_accounts, default machine_accounts; null and
`accounts_error` when they cannot be read); `running` [{repo, key, session, account, since, by}]
from the process list joined with sessions.json (kitlib.launcher.lookup running_coordinators:
since is the earliest creation time of the stem's live processes, epoch seconds), `running_error`
when the listing fails or times out; `queued` the repos whose start is waiting for the hub's
restart job, and `last_start` {repo: {account, at, code, lines}} of each repo's last owner start
(Api.coord_starts, set by serve.build from the job; none without it). `lines` are launch.py's
own output, which can name a path on this machine: only the local owner (Request.full) sees them
whole; any other caller's have each absolute path cut to `.../<its last part>`, as apifindings
cuts a finding's. When the agent entries cannot be read, `coordinators_error` and no rows.

POST coordinators/start (OWNER, and only the local owner: Request.full, never through the tunnel;
the hub's own page sends via `web` too, so via is never what decides) takes {repo, account}: repo a
repo GET coordinators lists with a key; account `auto` or one of launcher.accounts, compared as
text (Settings.account_numbers()). The key is the repo's coordinator's, never taken from the caller.
It queues `launch.py start --session KEY --account N` on the hub's restart job (Api.coord_start,
set by serve.build: kitlib.hubjobs.coord_restart "Owner starts"), which runs it at once, and answers
{queued: repo, key, account}. Refused: not the local owner `forbidden`; a repo not listed, or one with
a `problem`, `invalid` field repo; an account not listed `invalid` field account; no restart job on
this hub `unavailable`.
"""
import subprocess

from kitlib.launcher import accounts as A
from kitlib.launcher import lookup as llookup
from kitlib.launcher import settings as lsettings
from kitlib.launcher import state as lstate
from kitlib.proc import listing

from .apibase import _fields, _invalid
from .apifindings import _unpathed
from .store import HubError

PROC_TIMEOUT_S = 15             # the process listing, as the hub's restart job lists it
AUTO = 'auto'


def machine_processes():
    """The process rows of this machine (Api's default processes)."""
    return listing.list_processes(timeout=PROC_TIMEOUT_S)


def machine_accounts():
    """[{n, signed_in}] of launcher.accounts in number order (Api's default launcher_accounts)."""
    s = lsettings.load()
    return [{'n': str(n), 'signed_in': bool(A.account_signed_in(s, n))} for n in s.account_numbers()]


def _repos(api):
    """(repo_coordinators rows, agent entries, error text or None)."""
    try:
        entries = list(api.coordinator_entries())
    except Exception as e:      # noqa: BLE001 - shown, never a failed read of the page
        return [], [], "sessions.json's agent entries cannot be read (%s)" % type(e).__name__
    return lstate.repo_coordinators(entries), entries, None


def _starts(api):
    fn = api.coord_starts
    try:
        got = fn() if fn is not None else None
    except Exception:           # noqa: BLE001 - the page answers whatever the job does
        got = None
    return got if isinstance(got, dict) else {}


def coordinators_list(api, req):
    repos, entries, error = _repos(api)
    out = {'repos': [{'repo': r, 'key': k, 'problem': p} for r, k, _, _, p in repos]}
    if error:
        out['coordinators_error'] = error
    try:
        out['accounts'] = list(api.launcher_accounts())
    except Exception as e:      # noqa: BLE001 - shown, never a failed read of the page
        out['accounts'], out['accounts_error'] = None, 'launcher.accounts cannot be read (%s)' % type(e).__name__
    try:
        out['running'] = llookup.running_coordinators(entries, api.processes())
    except subprocess.TimeoutExpired:
        out['running'], out['running_error'] = [], 'the process listing timed out'
    except Exception as e:      # noqa: BLE001 - shown, never a failed read of the page
        out['running'], out['running_error'] = [], 'the processes cannot be listed (%s)' % type(e).__name__
    repo_of = {k: r for r, k, _, _, _ in repos if k is not None}
    got = _starts(api)
    out['queued'] = sorted(repo_of[k] for k in (got.get('queued') or ()) if k in repo_of)
    out['last_start'] = {repo_of[k]: _outcome(v, req) for k, v in (got.get('last') or {}).items()
                         if k in repo_of}
    return out


def _outcome(v, req):
    """An owner start's outcome as this caller sees it: whole for the local owner, else its
    lines with no absolute path (apifindings._unpathed)."""
    if req.full or not isinstance(v, dict) or not isinstance(v.get('lines'), list):
        return v
    return dict(v, lines=[_unpathed(x) if isinstance(x, str) else x for x in v['lines']])


def coordinators_start(api, req):
    if not req.full:
        raise HubError('forbidden', "starting a coordinator is the local owner's: open the hub on "
                       'this machine, not through the tunnel')
    b = _fields(req, ('repo', 'account'), required=('repo', 'account'))
    repo, account = b.get('repo'), b.get('account')
    if not isinstance(repo, str):
        raise _invalid('repo is a string', 'repo')
    if isinstance(account, bool) or not isinstance(account, (str, int)):
        raise _invalid('account is a number or "auto"', 'account')
    account = str(account)
    repos, _, error = _repos(api)
    if error:
        raise _invalid(error, 'repo')
    keys = {r: (k, p) for r, k, _, _, p in repos}
    if repo not in keys:
        raise _invalid('repo %r has no coordinator entry in sessions.json (GET coordinators lists them)'
                       % repo, 'repo')
    key, problem = keys[repo]
    if key is None:
        raise _invalid('repo %r: %s' % (repo, problem), 'repo')
    if account != AUTO:
        try:
            known = [str(a.get('n')) for a in api.launcher_accounts()]
        except Exception as e:  # noqa: BLE001 - nothing to check against: refused
            raise _invalid('launcher.accounts cannot be read (%s)' % type(e).__name__, 'account')
        if account not in known:
            raise _invalid('account is "auto" or one of %s, not %r' % (', '.join(known) or 'none', account),
                           'account')
    if api.coord_start is None:
        raise HubError('unavailable', "this hub has no coordinator restart job (no launcher state_dir), "
                       'so it starts no coordinator', 'repo')
    api.coord_start(key, account)
    return {'queued': repo, 'key': key, 'account': account}
