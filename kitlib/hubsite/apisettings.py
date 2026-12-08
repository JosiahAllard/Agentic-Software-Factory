"""kitlib.hubsite.apisettings: the api's settings routes ("Settings" below): the owner's crossover
mode and coordinator switches, read by the hub's jobs on their next run. kitlib.hubsite.api
re-exports every name here.

Settings. POST settings (OWNER) sets one: {setting, value, key?, if_version?}. setting is
`usage_crossover` or `coordinator` (kitlib.hubclient.ownersettings). For usage_crossover, value is
one of kitlib.launcher.settings.CROSSOVER_MODES and a key is refused. For coordinator, key is the
key of a repo's coordinator: a sessions.json agent entry (Api's coordinator_entries, default
api.launcher_agents; one that cannot be read is `invalid`, field key) that kitlib.launcher.state
repo_coordinators names, so an extra (an entry with `by`) is `invalid`; value is `on` or `off`. The document is
`settings/<ownersettings.doc_id>` with set_at and via; writing over one takes its `if_version`
(else `conflict`, its id in the refusal's `id`, as for a schedule).
GET settings (ANY): `usage_crossover` {value, source, set_at, via, version}, the mode the jobs act
on (crossover_mode: the hub's when valid, else local.json's launcher.usage_crossover; an
unreadable local.json gives a null value and `error` when the hub has none); `coordinators`, one
row {repo, key, state, source, set_at, via, version, extras, problem} per repo (state.repo_coordinators):
state `on` or `off` from the hub's switch on its coordinator's key (source `hub`), else `off` when
sessions.json autostart is false and `default` (the wake rule) when it is absent or true (source
`sessions.json`); `extras` the keys its coordinator starts itself; a repo whose coordinator cannot be
told has key, state and source null and `problem` saying why. When the entries cannot be read,
`coordinators_error` and rows from the hub's switches alone (repo null); and `toggles`, {key:
'on'|'off'} of the hub's switches only (what kitlib.hubclient.ownersettings.read takes, unchanged).
"""
from kitlib.hubclient import ownersettings as OS
from kitlib.launcher import settings as lsettings
from kitlib.launcher import state as lstate

from . import schema
from .apibase import _fields, _invalid, _one_of, _pin, _put_pinned, _text, _via
from .store import HubError

SETTINGS = (OS.CROSSOVER, OS.COORDINATOR)
HUB, LOCAL, SESSIONS = 'hub', 'local.json', 'sessions.json'
DEFAULT = 'default'             # no switch, autostart absent or true: today's wake rule


def crossover_mode(docs, fallback):
    """(mode, source) the jobs act on: the hub's stored mode when it is one of
    CROSSOVER_MODES, source 'hub'; else (fallback, 'local.json'). The one validator of a mode."""
    d = (docs or {}).get(OS.doc_id(OS.CROSSOVER))
    value = d.get('value') if isinstance(d, dict) else None
    if isinstance(value, str) and value in lsettings.CROSSOVER_MODES:
        return value, HUB
    return fallback, LOCAL


def _stamp(d):
    d = d if isinstance(d, dict) else {}
    return {'set_at': d.get('set_at'), 'via': d.get('via'), 'version': d.get('version')}


def settings_list(api, req):
    docs = api.store.docs('settings')
    try:
        local, error = lsettings.load().usage_crossover, None
    except Exception as e:      # noqa: BLE001 - shown, never a failed read of the page
        local, error = None, 'local.json cannot be read (%s)' % type(e).__name__
    value, source = crossover_mode(docs, local)
    mode = dict(_stamp(docs.get(OS.doc_id(OS.CROSSOVER))), value=value, source=source)
    if error is not None and source != HUB:
        mode['error'] = error
    toggles = OS.toggles_from_docs(docs)
    out = {'usage_crossover': mode, 'toggles': {k: OS.ON if v else OS.OFF for k, v in toggles.items()}}
    try:
        repos = lstate.repo_coordinators(list(api.coordinator_entries()))
    except Exception as e:      # noqa: BLE001 - the rows come from the hub's switches alone
        repos = [(None, k, {}, [], None) for k in sorted(toggles)]
        out['coordinators_error'] = "sessions.json's agent entries cannot be read (%s)" % (
            type(e).__name__)
    rows = []
    for repo, key, e, extras, problem in repos:
        if key is None:
            rows.append(dict(_stamp(None), key=None, repo=repo, state=None, source=None,
                             extras=extras, problem=problem))
            continue
        doc = docs.get(OS.doc_id(OS.COORDINATOR, key))
        if key in toggles:
            state, src = (OS.ON if toggles[key] else OS.OFF), HUB
        else:
            state, src = (OS.OFF if e.get('autostart') is False else DEFAULT), SESSIONS
        rows.append(dict(_stamp(doc), key=key, repo=repo, state=state, source=src, extras=extras,
                         problem=None))
    out['coordinators'] = rows
    return out


def _coordinator_key(api, key):
    try:
        repos = lstate.repo_coordinators(list(api.coordinator_entries()))
    except Exception as e:      # noqa: BLE001 - an unreadable sessions.json refuses the write
        raise _invalid("sessions.json's agent entries cannot be read (%s)" % type(e).__name__, 'key')
    if key not in {k for _, k, _, _, _ in repos if k is not None}:
        raise _invalid("key %r is not a repo's coordinator in sessions.json (GET settings lists "
                       "them; an entry with \"by\" is its coordinator's to start)" % key, 'key')
    return key


def settings_set(api, req):
    b = _fields(req, ('setting', 'value', 'key', 'if_version'), required=('setting', 'value'))
    setting = _one_of(b, 'setting', SETTINGS)
    if setting == OS.CROSSOVER:
        value = _text(b, 'value')
        if crossover_mode({OS.doc_id(OS.CROSSOVER): {'value': value}}, None)[1] != HUB:
            raise _invalid('value is one of %s, not %r'
                           % (', '.join(lsettings.CROSSOVER_MODES), value), 'value')
        if b.get('key') is not None:
            raise _invalid('the crossover mode takes no key', 'key')
        fields, doc_id = {'setting': setting, 'value': value}, OS.doc_id(OS.CROSSOVER)
    else:
        value = _one_of(b, 'value', (OS.ON, OS.OFF))
        key = _coordinator_key(api, _text(b, 'key'))
        fields, doc_id = {'setting': setting, 'value': value, 'key': key}, OS.doc_id(setting, key)
    why = schema.check_id(doc_id)
    if why:
        raise _invalid(why, 'key')
    pin = _pin(b)
    fields.update(set_at=api.clock(), via=_via(req))
    try:
        return _put_pinned(api, 'settings', doc_id, fields, pin)
    except HubError as e:
        if e.code == 'conflict':
            e.extra = {'id': doc_id}    # the setting there, so the page can read it again
        raise
