"""The machine config's session-start lines, for the session starts (kitlib.coordinatorstart.render,
kitlib.hoststart.shared_checks, the claude host's start text).

  lines(loc, run, rules)   no line when all is well; otherwise what is wrong with the machine config
                           (kitlib.config.user.locate): no pointer, a pointer or file that cannot be
                           read, a copy left in the home folder, an auto-tasks state folder git
                           does not ignore, the auto-tasks state left in the home folder, or a
                           policy file that is not committed by the owner (or by the hub's
                           apply of an owner approval, as the hub answers) and unchanged (the
                           integrity line)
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

PREFIX = 'machine config: '
LEFTOVER = PREFIX + ("a copy is still in the home folder (%s); the kit reads only %s and stops "
                     "until it is removed: remove it (Remove-Item -LiteralPath '%s')")
UNREADABLE = PREFIX + 'cannot be read: %s'
NO_POINTER = PREFIX + ('no data repo pointer: set it (tools/machine_setup.py --pm-repo, %s)'
                       % kuser.POINTER_DOC)
DIRTY = PREFIX + '%s has uncommitted changes: check them (git -C %s diff -- %s)'
NOT_OWNER = PREFIX + ('%s was last committed by someone other than the owner: check it '
                      '(git -C %s log -1 -- %s)')
NEVER = PREFIX + "%s was never committed: commit it from the owner's terminal"
NO_OWNER = PREFIX + "cannot check %s's author: %s"
NOT_APPLIED = '; the hub does not take it as its apply of hub:%s: %s'
TRAILERS = '%(trailers:key=Owner-Approval,valueonly,separator=%x01)'


def _git(run, args, cwd):
    """`git <args>`'s output text; RuntimeError naming the command when it fails."""
    r = run(args, cwd)
    if r.rc != 0:
        raise RuntimeError('git %s: %s' % (' '.join(args[:2]), (r.err or 'exit %s' % r.rc)[:200]))
    return r.out.decode('utf-8', 'replace').strip()


def _rules(pm):
    from kitlib import config as kconfig
    return kconfig.load(pm).owner_rules()


def _unignored(pm):
    """The auto-tasks state folder's ignore problem in the PM repository `pm`, or None
    (kitlib.autotasks.tick unignored: the tick refuses on it and its own lines reach no one)."""
    from kitlib.autotasks import tick
    return tick.unignored(pm)


def _hub_line(run, pm, rel, shown, client):
    """None when the hub answers that the policy file's last commit C (not the owner's) is its
    apply of an owner approval; else NOT_OWNER, with the hub's why when it answered, or NO_OWNER
    when it cannot be asked. Only a C with exactly one Owner-Approval value `hub:<id>` is asked
    about; the id's form is the hub's to judge."""
    sha, _, values = _git(run, ['log', '-1', '--format=%H%x00' + TRAILERS, '--', rel],
                          pm).partition('\0')
    values = [v.strip() for v in values.split('\x01') if v.strip()]
    not_owner = NOT_OWNER % (shown, pm, rel)
    if len(values) != 1 or not values[0].startswith('hub:') or not values[0][4:]:
        return not_owner
    doc_id = values[0][4:]
    try:
        from kitlib.hubclient import client as hubclient
        if client is None:
            from kitlib.hubclient import settings
            from .parts import PART_TIMEOUT
            client = hubclient.Client(settings.load().port, timeout=PART_TIMEOUT)
        got = client.get('/approvals/%s/applied' % hubclient.part(doc_id), hubclient.AGENT,
                         {'commit': sha.strip()})
    except Exception as e:      # noqa: BLE001 - no answer is no pass: said, never guessed
        return NO_OWNER % (shown, 'the hub cannot say whether hub:%s applied it: %s: %s'
                           % (doc_id, type(e).__name__, e))
    if got.get('valid') is True:
        return None
    return not_owner + NOT_APPLIED % (doc_id, got.get('why') or 'no reason given')


def integrity(loc, run=None, rules=None, client=None):
    """The integrity line for an OK or LEFTOVER Location `loc`, or None when its policy file is
    committed by the owner and unchanged, or by the hub's apply of an owner approval as the hub
    answers (_hub_line), or is not there and never was tracked (an empty config). `run(args,
    cwd)` gives a kitlib.git.cmd Result (default kitlib.git.cmd.call); `rules` the owner rules
    (default the PM repository's kitlib.config.load owner_rules); `client` the hub client
    (default this machine's, kitlib.hubclient). Raises when git cannot answer."""
    if run is None:
        from kitlib.git import cmd
        run = cmd.call
    shown, pm = loc.display(), loc.pm
    rel = os.path.relpath(loc.path, pm).replace('\\', '/')
    if not _git(run, ['ls-files', '--', rel], pm):         # untracked: never committed
        # no file at all is an empty config: nothing to commit (a tracked one deleted is a change)
        return NEVER % shown if os.path.lexists(loc.path) else None
    if _git(run, ['status', '--porcelain', '--', rel], pm):
        return DIRTY % (shown, pm, rel)
    author = _git(run, ['log', '-1', '--format=%ae', '--', rel], pm)
    if not author:
        return NEVER % shown
    rules = rules if rules is not None else _rules(pm)
    problem = rules.identity_problem()
    if problem:
        return NO_OWNER % (shown, problem)
    if not rules.is_owner(author):
        return _hub_line(run, pm, rel, shown, client)
    return None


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
        line = 'could not check machine_config: %s: %s' % (type(e).__name__, e)
    return out + ([line] if line else [])
