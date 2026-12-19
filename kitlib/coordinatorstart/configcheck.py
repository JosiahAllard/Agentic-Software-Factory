"""The machine config's session-start lines, for the session starts (kitlib.coordinatorstart.render,
kitlib.hoststart.shared_checks, the claude host's start text).

  lines(loc, run, rules)   no line when all is well; otherwise what is wrong with the machine config
                           (kitlib.config.user.locate): no pointer, a pointer or file that cannot be
                           read, a copy left in the home folder, an auto-tasks state folder git
                           does not ignore, the auto-tasks state left in the home folder, or a
                           policy file that is not committed by the owner (or by the hub's
                           apply of an owner approval, as the hub answers) and unchanged (the
                           integrity line), and the same line for each group rules file the PM
                           repository tracks (groups: advisory, the header has served it already)
  appended(text, check)    `text` and those lines, each as "\\n- <line>"; never raises

The leftover is the home folder's machine config FILE that locate() still finds beside the PM
repo's (kitlib.config.user LEFTOVER): the machine config moved, so the kit stops reading it until
the copy is gone, and the line names its remove command. The auto-tasks state still in the home
folder (kitlib.autotasks.tick home_problem) stops the auto tasks the same way, and its line names
the move; so does a PM repository whose git does not ignore that state folder (tick unignored), and
its line names the ignore line to add. The tick's own refusal reaches no one (it runs windowless),
so these lines are where the owner sees it. No line names an email address: the owner check compares the last author with the owner
rules and says only whether they match.

A last commit not the owner's passes when it carries exactly one Owner-Approval trailer, a
`hub:<id>` value, and this machine's hub answers GET /approvals/<id>/applied valid for it: the
hub judges it (kitlib.ownerfiles.approvals applied_error), never this module
(docs/hub-approvals.md "Changing a repo group").

Nothing here stops a session itself. A git call that fails is a "could not check machine_config"
line after the leftover lines.
"""
import os

from kitlib.config import user as kuser
from kitlib.ownerfiles import committed

PREFIX = 'machine config: '
LEFTOVER = PREFIX + ("a copy is still in the home folder (%s); the kit reads only %s and stops "
                     "until it is removed: remove it (Remove-Item -LiteralPath '%s')")
UNREADABLE = PREFIX + 'cannot be read: %s'
NO_POINTER = PREFIX + ('no data repo pointer: set it (tools/machine_setup.py --pm-repo, %s)'
                       % kuser.POINTER_DOC)
DIRTY = PREFIX + committed.DIRTY
NOT_OWNER = PREFIX + committed.NOT_OWNER
NEVER = PREFIX + committed.NEVER
NO_OWNER = PREFIX + committed.NO_OWNER
NOT_APPLIED = committed.NOT_APPLIED
GROUP_PREFIX = 'group rules: '
TRAILERS = committed.TRAILERS


def _unignored(pm):
    """The auto-tasks state folder's ignore problem in the PM repository `pm`, or None
    (kitlib.autotasks.tick unignored: the tick refuses on it and its own lines reach no one)."""
    from kitlib.autotasks import tick
    return tick.unignored(pm)


def _confirm(client, doc_id, sha):
    """The hub's GET /approvals/<doc_id>/applied answer for the commit `sha` (the `confirm` of
    kitlib.ownerfiles.committed): `client`, or this machine's hub client with the start parts'
    timeout. Raises when the hub cannot be asked."""
    from kitlib.hubclient import client as hubclient
    if client is None:
        from kitlib.hubclient import settings
        from .parts import PART_TIMEOUT
        client = hubclient.Client(settings.load().port, timeout=PART_TIMEOUT)
    return client.get('/approvals/%s/applied' % hubclient.part(doc_id), hubclient.AGENT,
                      {'commit': sha})


def integrity(loc, run=None, rules=None, client=None):
    """The integrity line for an OK or LEFTOVER Location `loc`, or None when its policy file is
    committed by the owner and unchanged, or by the hub's apply of an owner approval as the hub
    answers, or is not there and never was tracked (an empty config): kitlib.ownerfiles.committed
    problem, with this module's PREFIX. `run(args, cwd)` gives a kitlib.git.cmd Result (default
    kitlib.git.cmd.call); `rules` the owner rules (default the PM repository's kitlib.config.load
    owner_rules); `client` the hub client (default this machine's, kitlib.hubclient). Raises when
    git cannot answer."""
    shown, pm = loc.display(), loc.pm
    rel = os.path.relpath(loc.path, pm).replace('\\', '/')
    line = committed.problem(pm, rel, shown, run, rules,
                             confirm=lambda doc_id, sha: _confirm(client, doc_id, sha))
    return PREFIX + line if line else None


def groups(loc, run=None, rules=None, client=None):
    """The integrity line, with GROUP_PREFIX, of each group rules file
    (GROUPS_DIR<group>/RULES_NAME) the PM repository of the OK or LEFTOVER Location `loc` tracks,
    with the hub asked as integrity asks it: the hub's check of a file kitlib.hookrun.header
    served on git alone, so it is advice and stops nothing (docs/hub-approvals.md "Group rules").
    One git ls-files, then each file's check, one after another. Raises when git cannot answer."""
    if run is None:
        from kitlib.git import cmd
        run = cmd.call
    pm, out = loc.pm, []
    for rel in committed.git(run, ['ls-files', '--', kuser.GROUPS_DIR], pm).splitlines():
        if rel.count('/') == 3 and rel.endswith('/' + kuser.RULES_NAME):
            line = committed.problem(pm, rel, loc.display(os.path.join(pm, *rel.split('/'))), run, rules,
                                     confirm=lambda doc_id, sha: _confirm(client, doc_id, sha))
            out.extend([GROUP_PREFIX + line] if line else [])
    return out


def appended(text, check=None):
    """`text` and then each line of the machine config check (`check`, default lines) as a
    "\\n- <line>": for a start text with no checks to run it in (a coordinator start with no
    coordinator_start config). A check that raises is one "could not check machine_config" line;
    this never raises."""
    try:
        extra = (check or lines)()
    except Exception as e:
        extra = ['could not check machine_config: %s: %s' % (type(e).__name__, e)]
    return text + ''.join('\n- ' + l for l in extra)


def lines(loc=None, run=None, rules=None, client=None):
    """The machine config's session-start lines for the Location `loc` (default
    kitlib.config.user.locate()): [] when all is well; `run`, `rules` and `client` as
    integrity."""
    loc = loc if loc is not None else kuser.locate()
    if loc.state == kuser.NONE:
        return [NO_POINTER]
    if loc.state not in (kuser.OK, kuser.LEFTOVER):
        return [UNREADABLE % loc.error]
    out = []
    if loc.leftover:
        # PowerShell's single-quoted string: a ' in the path is written ''
        out.append(LEFTOVER % (loc.leftover, loc.display(), loc.leftover.replace("'", "''")))
    from kitlib.autotasks import tick
    for state in (_unignored(loc.pm), tick.home_problem(os.path.join(loc.folder, tick.DIR_NAME), loc.home)):
        if state:
            out.append(PREFIX + state)
    try:
        line = integrity(loc, run, rules, client)
    except Exception as e:                      # the leftover line still shows
        return out + ['could not check machine_config: %s: %s' % (type(e).__name__, e)]
    out.extend([line] if line else [])
    try:                                        # the same git: one that failed above is said once
        out.extend(groups(loc, run, rules, client))
    except Exception as e:
        out.append('could not check the group rules: %s: %s' % (type(e).__name__, e))
    return out
