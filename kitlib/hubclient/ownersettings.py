"""kitlib.hubclient.ownersettings: the owner's coordinator switches as the hub stores them
(docs/hub-records.md "settings/<setting>"), for every reader of sessions.json `autostart`.

  COORDINATOR, CROSSOVER     the two settings a `settings/` document names
  ON, OFF                    a coordinator switch's two stored values
  doc_id(setting, key=None)  the document id of a setting (a coordinator's names its key)
  toggles_from_docs(docs)    {session key: True|False} from the store's `settings` documents: the
                             one parser of a stored coordinator switch; a value neither ON nor
                             OFF is left out, so that key falls back to sessions.json
  apply(sessions, toggles)   a copy of sessions.json's dict with each agent entry in toggles
                             given that `autostart`; plain entries, `_` keys and extras (an
                             entry with `by`, which its coordinator starts) untouched
  read(client, timeout)      (toggles, why) from GET /settings through a hubclient Client; any
                             error gives ({}, its class name)

With no switch stored every reader acts on sessions.json as it is. Nothing here writes; the hub
server is the one writer (POST /settings, the owner's). The crossover mode's validator lives in
the server (kitlib.hubsite.apisettings.crossover_mode), so no mode list is kept here.
"""

COORDINATOR = 'coordinator'
CROSSOVER = 'usage_crossover'
ON, OFF = 'on', 'off'


def doc_id(setting, key=None):
    """The `settings/` document id: the setting's name, `coordinator-<key>` for a switch."""
    return setting if key is None else '%s-%s' % (setting, key)


def toggles_from_docs(docs):
    """{session key: True for on, False for off} of the coordinator documents in `docs` ({id:
    document}); a document whose value is neither is left out."""
    out = {}
    for d in (docs or {}).values():
        if not isinstance(d, dict) or d.get('setting') != COORDINATOR:
            continue
        key, value = d.get('key'), d.get('value')
        if isinstance(key, str) and key and value in (ON, OFF):
            out[key] = value == ON
    return out


def apply(sessions, toggles):
    """A copy of `sessions` (sessions.json's dict) where each agent entry (`agent` set, key not
    `_`-prefixed, no `by`: kitlib.launcher.state.extra_of) whose key is in `toggles` has
    `autostart` set to that bool. A switch stored on an extra is ignored: the hub never starts one."""
    out = dict(sessions)
    for key, on in (toggles or {}).items():
        e = out.get(key)
        if (key.startswith('_') or not isinstance(e, dict) or not e.get('agent')
                or (isinstance(e.get('by'), str) and e['by'])):
            continue
        out[key] = dict(e, autostart=bool(on))
    return out


def read(client, timeout):
    """(toggles, why): the hub's switches from GET /settings `toggles` ({key: 'on'|'off'}) as
    bools, why None; on any error ({}, the error's class name)."""
    try:
        got = client.get('/settings', timeout=timeout).get('toggles')
    except Exception as e:      # noqa: BLE001 - NotRunning, Refused, no token: fall back, say why
        return {}, type(e).__name__
    if not isinstance(got, dict):
        return {}, 'BadAnswer'
    return {k: v == ON for k, v in got.items() if isinstance(k, str) and v in (ON, OFF)}, None
