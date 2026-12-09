"""The one hook runner (ARCHITECTURE.md "Hosts"), behind the one hook entry of every host,
boot/hook.py. What every host's hook needs besides its own parse and render
lives here once:

  dispatch(adapter, event_name, kit, text, stdout, entry, args, part, environ, started)
        boot/hook.py's work once the kit has booted and the adapter is imported. A start event
        (adapter.CONTEXT_EVENTS): the context text, adapter.start_text(event_name, kit, payload,
        environ, part) when the adapter has one, else the kit header (kitlib.hookrun.header; no part
        then), written through adapter.context; exit 0. The header part (no part) also records
        which kit folder the header named (kitlib.hookrun.headerfollow.note); at a SubagentStart, and
        at a SessionStart whose payload source is in FOLLOW_SOURCES (a compact, clear or in-session
        resume keeps the plugin root the session began on; startup keeps its own folder), that folder, and the one the context text names, is the
        current export (kitlib.hookrun.headerfollow.start_kit), not the one the session began on. Any other event: run()
        over the payload `text`, the adapter's DEADLINE (None when it has none) for the whole call
        from `started`, with `kit`. `entry` and `args` are the hook's own command line, for the
        reproduce line of a deny.
  run(adapter, event_name, stdin, stdout, environ, entry, deadline, started, args, kit)
        the hook: stdin's JSON -> adapter.parse -> kitlib.guard.decide -> degrade -> adapter.render
        -> stdout; returns the exit code render gives. Fails closed: any exception on the way (a
        kitlib.guard that will not import, a payload parse refuses, a rule that raises) is a deny,
        rule guard-error, naming the error and the command that reproduces it, rendered by the
        adapter like any other. An error writing the answer is raised to the entry, which exits
        with the host's blocking code (2 on Claude Code), since there is nothing left to say it with.
        `deadline` (seconds; None: none) bounds decide, every Action of the call together: a guard
        still deciding then is a deny, rule guard-timeout, so a host that gives up on a slow hook
        never reads silence as an allow. `started` (a time.monotonic() reading; None: now) is when
        that budget began, for an entry whose own work before run (a boot) counts against it; the
        timeout reason names the whole budget. On a host whose hooks carry no subagent identity, a call
        in a marked session is judged as an agent of its mark's role (unidentified()). `args`: the
        entry's arguments, named in the reproduce line after `entry`. With `kit` (the kit the hook
        booted), the header-update line of a session whose header named an older plugin export
        (kitlib.hookrun.headerfollow.line: at once when the folder the header named is gone, else at
        most once an hour) goes with the verdict whatever it is, through
        the adapter's optional tool_context(event_name, text, rendered) (none: no line), so a
        reason keeps its format; the record is rewritten only after the answer is written. A deny,
        whatever made it, is then logged before run returns: one line in
        <pm_data>/audit/refusals.jsonl (kitlib.guard.refusal_log; docs/guard-core.md "Refusal log"),
        with the role of the Action the guard judged and, for a guard-error, error_kind's token.
        The line never changes the answer or the exit code; the host reads the answer when the
        hook exits, so the log adds its time (no process, at most refusal_log.BOUND seconds of
        lock wait plus file reads) to the hook's.
  failure(e, role, entry, args)       that guard-error Decision
  error_kind(e, stage)                its refusal-log token: the adapter site's, else <stage>-<type>
  ready(guard)
        raises PlatformUnsupported when the running platform is not one kitlib.guard declares
        ready (READY_PLATFORMS): run() checks it once the guard imports, before any Action is
        judged, so every guarded call on such a platform is the guard-error deny.
  command_line(script, executable)
        {"command", "args"} that starts `script` with no console window: the one place a hook
        command line is rendered. Today: pythonw.exe beside `executable`
        (default this interpreter) when there is one, else `executable` itself.
  manifest_command(script, platform, *args, blocking=False)
        {"command", "args"} for a hook manifest another machine runs (a plugin's hooks.json, one
        per platform): the interpreter by name for `platform` (INTERPRETERS), found on that
        machine's PATH, then `script` and `args` as given. The same on every machine that renders
        it, so a committed manifest has no drift. Windows: pythonw in exec form. Linux: /bin/sh -c
        runs python3 with the script and args as its own arguments, so a missing or failing
        python3 still answers as boot/hook.py does: a tool event (`blocking`) exits 2, the
        guard-error deny; a start event prints "PM kit: the kit did not load: ..." and exits 0.
        A platform with no interpreter raises ValueError.
  mcp_interpreter(platform)
        the interpreter, by name, that a plugin manifest's MCP servers run on `platform`
        (MCP_INTERPRETERS): python on Windows, python3 on Linux. ValueError for any other.
  settings_entry(event_name, matcher, script, executable, timeout, args, platform)
        {event_name: [{"matcher", "hooks": [{"type": "command", "command", "args"[, "timeout"]
        [, "onFailure"]}]}]}: a settings.json hooks entry in exec form (no shell), `script` then
        `args`; "onFailure" per `platform` (default the running one, ON_FAILURE). boot/hook.py
        <host> --settings-entry prints the adapter's, and kitlib.machinesetup installs what that
        prints.

The adapter is kitlib.host.HostAdapter. Its parse may return one Action or a tuple of them, for a
host whose one tool call acts on several targets (one patch that adds, deletes and renames files),
or whose one shell call may run in several shells (a payload that does not name its shell: one
Action per reading, each naming its shell in Action.reading, the host's default first):
each is judged, and the first deny decides, else the first ask, else allow (carrying every
warning a warn-mode rule gave, kitlib.guard.modes, for the adapter to render). A reading after the
first gives no result for the rules that only say its dialect's parser could not read or place
the text, or that a program it cannot name may run (NOISE: their warning, or their deny when the
owner sets them to deny; a warning's untagged note, last in it, is kept); its other
results say `Read as <reading>`. An empty tuple is refused (fail closed). The refusal log records
the Action whose deny decided. run() also reads five optional attributes:
`reading_hint(action)` (the host's Instead hint for a reading's deny, '' for none: the deny says
`Read as <reading>` with it, the first reading's only when it has one),
`tool_context(event_name, text, rendered)` (the stdout text that is `rendered`, the adapter's own
answer to the verdict, with `text` added to the agent's context, for the header-update line of any
verdict; no tool_context: that host gets no line),
`capabilities` (HostCapabilities: a verdict the host cannot show is lowered by kitlib.host.degrade),
`agent(payload)` (the subagent a payload names, read even when parse refuses it, so a guard-error
deny still carries the right role tag) and `screen(action, environ)` (the host's own policy, a
Decision or None, judged before kitlib.guard.decide for each Action; a deny or an ask from it
stands without the guard). Only the standard library and kitlib.host are imported at the top: the
guard is imported inside run(), so its failure to import is a deny too.
"""
import dataclasses
import io
import json
import os
import re
import sys
import threading
import time

from kitlib.host import Decision, degrade, payload_error

ERROR = 'guard-error'
TIMEOUT = 'guard-timeout'
TAG = '[kit guard: rule=%s role=%s]'
ERROR_CAP = 64                                  # the longest error token the refusal log keeps
ERROR_TOKEN = re.compile(r'[A-Za-z0-9-]+\Z')


def error_kind(e, stage):
    """The refusal log's `error` token for a guard that failed with `e` at `stage` (payload, parse,
    guard or decide): the refusing site's own token (kitlib.host.payload_error), else
    `<stage>-<exception type>`; None (logged as absent) for a token that is not 1 to ERROR_CAP
    letters, digits and '-', so no text the payload chose reaches the log."""
    token = getattr(e, 'error', None)
    if token is None:
        token = '%s-%s' % (stage, type(e).__name__)
    ok = isinstance(token, str) and len(token) <= ERROR_CAP and ERROR_TOKEN.match(token)
    return token if ok else None


def reproduce(entry, args=()):
    """The command that runs the hook `entry` with `args` on a saved event."""
    return 'python "%s"%s < event.json' % (entry, ''.join(' ' + a for a in args))


def failure(e, role, entry, args=()):
    """The deny for a guard that failed with `e`, in a session of `role` ('main' or 'subagent');
    `entry` is the hook script whose run with `args` reproduces it."""
    instead = reproduce(entry, args)
    return Decision('deny', ERROR, 'The kit guard failed (%s: %s), so it cannot clear this call. Reproduce it '
                    'with the event JSON this call sent and report the error to your caller; do not reword the call. '
                    'Instead: %s %s' % (type(e).__name__, e, instead, TAG % (ERROR, role)), instead)


def ready(guard):
    """Raise PlatformUnsupported unless the running platform (kitlib.platform.NAME, read now) is
    one `guard` declares ready (kitlib.guard.READY_PLATFORMS): run() turns it into the guard-error
    deny, so no guarded call goes ahead on a platform whose path semantics the guard has not been
    proven on."""
    from kitlib import platform
    if platform.NAME not in guard.READY_PLATFORMS:
        raise platform.PlatformUnsupported(
            'the kit guard is not declared ready on this platform (%s; ready: %s)'
            % (platform.NAME, ', '.join(guard.READY_PLATFORMS)))


def _role(adapter, payload, action):
    if isinstance(action, tuple):
        action = action[0] if action else None
    agent = action.agent if action is not None else None
    if action is None and hasattr(adapter, 'agent'):
        try:
            agent = adapter.agent(payload)
        except Exception:                       # the payload is what failed: tag it as main
            agent = None
    return 'subagent' if agent else 'main'


def _decide(guard, action, environ, profile, deadline, review=None):
    if deadline is None:
        return guard.decide(action, environ=environ, profile=profile, review=review)
    box = {}

    def work():
        try:
            box['d'] = guard.decide(action, environ=environ, profile=profile, review=review)
        except BaseException as e:              # handed to the caller's fail-closed path
            box['e'] = e
    t = threading.Thread(target=work, name='kit-guard', daemon=True)
    t.start()
    t.join(deadline)
    if 'e' in box:
        raise box['e']
    if 'd' not in box:
        return None
    return box['d']


# The identity a host without subagent identity in its hooks gives a marked session's call
# (unidentified): the guard then holds it as an agent of its mark's role, never as the owner's or
# a lead's own main session, since a child there runs under its parent's mark.
UNIDENTIFIED = 'unidentified'
JUDGED_AS_AGENT = ('edit', 'shell', 'mcp')


def unidentified(adapter, action, environ):
    """`action` as the guard must judge it on `adapter`'s host. A host whose hooks carry no
    subagent identity (HostCapabilities.subagent_identity_in_hooks false) cannot tell a marked
    session from a child running under its mark, so an edit, shell or MCP call in a session the
    launcher marked (kitlib.host.sessionmark) is judged as an agent of the mark's role: agent
    UNIDENTIFIED, agent_role the mark. The owner's unmarked session, a host with identity, and an
    Action that already names its agent are unchanged."""
    caps = getattr(adapter, 'capabilities', None)
    if caps is None or caps.subagent_identity_in_hooks or action.agent or action.kind not in JUDGED_AS_AGENT:
        return action
    from kitlib.host import sessionmark
    mark = sessionmark.mark(environ)
    if mark is None:
        return action
    return dataclasses.replace(action, agent=UNIDENTIFIED, agent_role=mark)


# The rules that say only that one dialect's parser could not read or place a command: from a
# reading after the first (Action.reading) they are noise about a shell the call most likely does
# not run in, so they give no result there, whatever mode the owner sets them to. unreadable-run
# (kitlib.guard.fallback HIDDEN_RUN) is among them: bash reads every PowerShell `$x = ...` as a
# program the text does not name, and cmd.exe every line it cannot read as running text, so a
# later reading would flag each ordinary call on a main checkout. unreadable-match (the text
# matches a rule's pattern) is not: it says what the line may do in that shell.
NOISE = ('unreadable', 'unplaced', 'unreadable-run')


def _unnoised(d):
    """`d` from a reading after the first without its NOISE results: None for a NOISE rule's deny or
    ask; an allow keeps only its other warnings (each ends in its rule's tag, kitlib.guard.rules
    WARNING and rules_base.TAG), and with none left is a plain allow."""
    if d.rule in NOISE:
        return None
    if d.verdict != 'allow' or not d.reason:
        return d
    from kitlib.guard.rules import WARNING
    from kitlib.guard.rules_base import TAG_RE
    text = d.reason[len(WARNING):] if d.reason.startswith(WARNING) else d.reason
    kept, start = [], 0
    for m in TAG_RE.finditer(text):
        if m.group(1) not in NOISE:
            kept.append(text[start:m.end()].strip())
        start = m.end()
    if text[start:].strip():
        kept.append(text[start:].strip())       # a note with no tag (modes.note) is kept
    if not kept:
        return dataclasses.replace(d, rule='', reason='', instead='')
    return dataclasses.replace(d, reason=WARNING + ' '.join(kept))


def _read_as(adapter, action, d, later):
    """`d` from a reading (Action.reading) said as one: `Read as <reading>` and the adapter's
    reading_hint before its reason, for a deny or an ask from any reading and a warning from a
    later one; the first reading's only when it has a hint. Else `d` unchanged."""
    if not getattr(action, 'reading', '') or (d.verdict == 'allow' and not d.reason):
        return d
    tell = getattr(adapter, 'reading_hint', None)
    hint = tell(action) if tell is not None and d.verdict != 'allow' else ''
    if not later and not hint:
        return d
    said = 'Read as %s, one shell this call may run in (its payload does not name the shell)' % action.reading
    return dataclasses.replace(d, reason='%s%s: %s' % (said, '; %s' % hint if hint else '', d.reason))


def _judge(adapter, guard, actions, environ, deadline, started=None, decided=None):
    """The Decision on every Action of one call: the host's screen, then the guard, for each; the
    first deny decides, else the first ask, else allow. A reading after the first gives no NOISE
    result, and every reading's result says which it is (_read_as). `deadline` (seconds; None:
    none) is the budget for the whole call, every Action's guard together. None when the guard was
    still deciding when it ran out. `started`: run's. `decided`, a list, gets the Action whose
    deny decided."""
    screen = getattr(adapter, 'screen', None)
    review = getattr(adapter, 'agent_review', None)     # the design review reader's maker (Ctx.agent_review)
    end = None if deadline is None else (time.monotonic() if started is None else started) + deadline
    found = []
    for i, action in enumerate(actions):
        action = unidentified(adapter, action, environ)
        d = screen(action, environ) if screen is not None else None
        if d is None or d.verdict == 'allow':
            left = None if end is None else max(0.0, end - time.monotonic())
            d = _decide(guard, action, environ, lambda: adapter.profile, left, review=review)
            if d is None:
                return None
        if i and getattr(action, 'reading', ''):
            d = _unnoised(d)                    # another dialect's parser noise: no result
            if d is None:
                continue
        d = _read_as(adapter, action, d, bool(i))
        if d.verdict == 'deny':
            if decided is not None:
                decided.append(action)
            return d
        found.append(d)
    ask = next((d for d in found if d.verdict == 'ask'), None)
    if ask is not None:
        return ask
    warned = [d for d in found if d.reason]     # an allow with a reason: a warning (kitlib.guard.modes)
    if not warned:
        return found[0]
    reasons = []
    for d in warned:
        if d.reason not in reasons:
            reasons.append(d.reason)
    return Decision('allow', warned[0].rule, ' '.join(reasons))


def _agent(adapter, payload):
    """The agent the adapter reads in `payload`, else None (no agent(), or it raised)."""
    try:
        return adapter.agent(payload) if hasattr(adapter, 'agent') else None
    except Exception:
        return None


def _notice(adapter, event_name, kit, payload, environ, rendered):
    """(stdout text, settle): the header-update line (kitlib.hookrun.headerfollow.line) added to the
    rendered answer through the adapter's tool_context, for any verdict, so the deny and ask reasons
    keep their format. `settle()` rewrites the session's record: the caller runs it once the text is
    written, so a line that never reached the agent is offered again. An adapter without
    tool_context gets no line, and its record is not read: it cannot show one. Never raises and
    never changes the verdict: the line is advice, so any failure is no line."""
    try:
        tell = getattr(adapter, 'tool_context', None)
        if tell is None or not kit or not isinstance(payload, dict):
            return rendered, None
        from kitlib.hookrun import headerfollow
        agent = _agent(adapter, payload)
        line = headerfollow.line(kit, payload, agent, environ, write=False)
        if not line:
            return rendered, None
        out = tell(event_name, line, rendered)
        if not out:
            return rendered, None
        return out, lambda: headerfollow.line(kit, payload, agent, environ)
    except Exception:
        return rendered, None


def run(adapter, event_name, stdin, stdout, environ=None, entry=None, deadline=None, started=None, args=(),
        kit=None):
    environ = os.environ if environ is None else environ
    entry = (entry or sys.argv[0] or 'hook').replace(os.sep, '/')
    payload = action = error = None
    decided = []
    stage = 'payload'
    try:
        payload = json.loads(stdin.read() or '{}')
        stage = 'parse'
        action = adapter.parse(event_name, payload)
        actions = action if isinstance(action, tuple) else (action,)
        if not actions:
            raise payload_error('no-action', 'the payload parsed into no action')
        stage = 'guard'
        from kitlib import guard
        ready(guard)
        stage = 'decide'
        decision = _judge(adapter, guard, actions, environ, deadline, started, decided)
        if decision is None:                    # still deciding at the deadline
            role = _role(adapter, payload, action)
            decision = Decision('deny', TIMEOUT, 'The kit guard did not decide within %s s, so it cannot clear '
                                'this call. Report it to your caller with the event JSON this call sent. Instead: '
                                '%s %s' % (deadline, reproduce(entry, args), TAG % (TIMEOUT, role)),
                                reproduce(entry, args))
        if decision.verdict == 'ask':           # only an ask can need lowering: read the host's data then
            caps = getattr(adapter, 'capabilities', None)
            if caps is not None:
                decision = degrade(decision, caps)
    except Exception as e:                      # fail closed, every tool
        decision = failure(e, _role(adapter, payload, action), entry, args)
        error = error_kind(e, stage)
    text, code = adapter.render(event_name, decision)
    text, settle = _notice(adapter, event_name, kit, payload, environ, text)
    if text:
        stdout.write(text)
    if settle is not None:
        try:
            settle()
        except Exception:
            pass
    if decision.verdict == 'deny':
        _log(adapter, payload, decided[0] if decided else action, decision, environ, error)
    return code


def _log(adapter, payload, action, decision, environ, error=None):
    """The refusal log's line for the deny run() answered (kitlib.guard.refusal_log), once the
    answer is written: the Action whose deny decided (the refusing target or reading) as the guard
    judged it (unidentified()), and its role, or None and the payload's role when parse refused the
    payload; `error`, a guard-error's error_kind token. On the timeout and guard-error paths no
    Action decided: the line records the call's first Action (None when parse refused the payload).
    Never raises: the line is a record, not part of the answer."""
    try:
        from kitlib.guard import refusal_log
        first = action[0] if isinstance(action, tuple) and action else action
        if first is not None and not isinstance(first, tuple):
            first = unidentified(adapter, first, environ)
        else:
            first = None
        refusal_log.record(decision, first, getattr(adapter, 'name', None), _role(adapter, payload, first),
                           environ, error=error)
    except Exception:
        pass


FOLLOW_SOURCES = ('compact', 'clear', 'resume')        # a SessionStart that re-runs on the session's old plugin root


def dispatch(adapter, event_name, kit, text, stdout, entry=None, args=(), part=None, environ=None, started=None):
    if event_name in getattr(adapter, 'CONTEXT_EVENTS', ()):
        try:
            payload = json.loads(text or '{}')
        except ValueError:
            payload = {}
        payload = payload if isinstance(payload, dict) else {}
        if part is None and (event_name == 'SubagentStart' or
                             (event_name == 'SessionStart' and payload.get('source') in FOLLOW_SOURCES)):
            try:
                from kitlib.hookrun import headerfollow
                kit = headerfollow.start_kit(kit, environ)
            except Exception:                   # advice too: the session's own folder stands
                pass
        start = getattr(adapter, 'start_text', None)
        if start is not None:
            body = start(event_name, kit, payload, environ, part)
        elif part is None:
            from kitlib.hookrun import header
            body = header.text(kit)
        else:
            raise ValueError('%s has no start check %r' % (adapter.name, part))
        if part is None:                        # the header part: record the folder it names
            try:
                from kitlib.hookrun import headerfollow
                headerfollow.note(kit, payload, _agent(adapter, payload), event_name)
            except Exception:                   # the record is advice: never fail a start for it
                pass
        stdout.write(adapter.context(event_name, body)[0])
        return 0
    if part is not None:
        raise ValueError('%s takes no part (%r)' % (event_name, part))
    return run(adapter, event_name, io.StringIO(text), stdout, environ, entry, getattr(adapter, 'DEADLINE', None),
               started, args, kit)


def windowless(executable=None):
    """The pythonw.exe beside `executable` (default: this interpreter), else `executable` itself."""
    exe = executable or sys.executable
    from kitlib import platform
    w = os.path.join(os.path.dirname(exe), 'pythonw.exe')
    return w if platform.NAME == 'windows' and os.path.isfile(exe) and os.path.isfile(w) else exe


def command_line(script, executable=None):
    return {'command': windowless(executable).replace(os.sep, '/'), 'args': [script.replace(os.sep, '/')]}


# The hook's Python interpreter, by name, per hosts.json platform: windowless pythonw on Windows,
# python3 on Linux (run by SHELL, manifest_command).
INTERPRETERS = {'windows': 'pythonw', 'linux': 'python3'}
SHELL = '/bin/sh'
SHELL_NAME = 'kit-hook'
TOOL_BODY = '%s "$@" || exit 2'
START_BODY = '%s "$@" || echo "PM kit: the kit did not load: %s failed or is not on PATH (exit $?)"'


# The MCP servers' Python interpreter, by name, per hosts.json platform (mcp_interpreter): python
# on Windows, python3 on Linux, where stock Ubuntu has no `python`.
MCP_INTERPRETERS = {'windows': 'python', 'linux': 'python3'}


def mcp_interpreter(platform):
    name = MCP_INTERPRETERS.get(platform)
    if not name:
        raise ValueError('no MCP server interpreter for the platform %r' % (platform,))
    return name


def manifest_command(script, platform, *args, blocking=False):
    name = INTERPRETERS.get(platform)
    if not name:
        raise ValueError('no hook interpreter for the platform %r' % (platform,))
    argv = [script.replace(os.sep, '/')] + list(args)
    if platform == 'windows':
        return {'command': name, 'args': argv}
    body = TOOL_BODY % name if blocking else START_BODY % (name, name)
    return {'command': SHELL, 'args': ['-c', body, SHELL_NAME] + argv}


# What Claude Code does with a settings hook that fails (cannot start, times out, exits neither 0 nor
# 2), per running platform: on Linux it blocks the call (code.claude.com/docs/en/hooks, "Block the
# action when a hook fails"; Claude Code 2.1.295 or later), so a gone interpreter is no unguarded
# call. Windows: unset (the host's default, the call goes ahead), its entry unchanged.
ON_FAILURE = {'linux': 'block'}


def settings_entry(event_name, matcher, script, executable=None, timeout=None, args=(), platform=None):
    hook = {'type': 'command'}
    hook.update(command_line(script, executable))
    hook['args'] += list(args)
    if timeout is not None:
        hook['timeout'] = timeout
    if platform is None:
        from kitlib import platform as running
        platform = running.NAME
    if platform in ON_FAILURE:
        hook['onFailure'] = ON_FAILURE[platform]
    return {event_name: [{'matcher': matcher, 'hooks': [hook]}]}
