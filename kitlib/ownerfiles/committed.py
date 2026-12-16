"""Whether an owner-only file in a repository is committed by the owner and unchanged: the one
owner-commit check of the machine config's integrity line (kitlib.coordinatorstart.configcheck)
and of the group rules the kit header serves (kitlib.hookrun.header).

  problem(pm, rel, shown, run, rules, confirm)
                  None when the file `rel` of the repository `pm` is committed and clean, and its
                  last commit is the owner's or one the hub's apply made (author and committer
                  the hub's, one hub:<id> trailer; `confirm` asks the hub, when given); else the
                  line that says why (NEVER, DIRTY, NOT_OWNER, NO_OWNER, each without a prefix:
                  the caller adds its own). No file and no history is no problem (an empty
                  config). Raises RuntimeError when git cannot answer.

No line names an email address: the owner check compares the last author with the owner rules and
says only whether they match. The hub's judgement (GET /approvals/<id>/applied,
kitlib.ownerfiles.approvals applied_error) is the caller's `confirm`, never made here, so a
caller on a session's start path asks no hub (docs/hub-approvals.md "Group rules").
"""
import os

DIRTY = '%s has uncommitted changes: check them (git -C %s diff -- %s)'
NOT_OWNER = ('%s was last committed by someone other than the owner: check it '
             '(git -C %s log -1 -- %s)')
NEVER = "%s was never committed: commit it from the owner's terminal"
NO_OWNER = "cannot check %s's author: %s"
NOT_APPLIED = '; the hub does not take it as its apply of hub:%s: %s'
TRAILERS = '%(trailers:key=Owner-Approval,valueonly,separator=%x01)'
MADE = '%H%x00%an%x00%ae%x00%cn%x00%ce%x00'    # the commit, its author and its committer


def git(run, args, cwd):
    """`git <args>`'s output text; RuntimeError naming the command when it fails."""
    r = run(args, cwd)
    if r.rc != 0:
        raise RuntimeError('git %s: %s' % (' '.join(args[:2]), (r.err or 'exit %s' % r.rc)[:200]))
    return r.out.decode('utf-8', 'replace').strip()


def _rules(pm):
    from kitlib import config as kconfig
    return kconfig.load(pm).owner_rules()


def _hub_line(run, pm, rel, shown, confirm):
    """None when the last commit C of `rel` (not the owner's) is the hub's: author and committer
    both the hub's apply.AUTHOR, and exactly one Owner-Approval value `hub:<id>`; and `confirm`
    (when given) takes C as the hub's apply of that approval. Else NOT_OWNER, with the hub's why
    when it answered, or NO_OWNER when it cannot be asked. Only such a C is asked about; the id's
    form is the hub's to judge. `confirm(doc_id, sha)` gives the hub's GET
    /approvals/<id>/applied answer (a dict) or raises. With no `confirm` the pass is local (git
    only): the author, committer and trailer are what C says, which only the guard's and
    commit.py's refusals of an owner path stand behind (docs/hub-approvals.md "Group rules")."""
    from .apply import AUTHOR
    sha, _, rest = git(run, ['log', '-1', '--format=' + MADE + TRAILERS, '--', rel],
                       pm).partition('\0')
    made = rest.split('\0', 4)
    values = made.pop() if len(made) == 5 else ''
    values = [v.strip() for v in values.split('\x01') if v.strip()]
    not_owner = NOT_OWNER % (shown, pm, rel)
    if made != list(AUTHOR) * 2:
        return not_owner
    if len(values) != 1 or not values[0].startswith('hub:') or not values[0][4:]:
        return not_owner
    if confirm is None:
        return None
    doc_id = values[0][4:]
    try:
        got = confirm(doc_id, sha.strip())
    except Exception as e:      # noqa: BLE001 - no answer is no pass: said, never guessed
        return NO_OWNER % (shown, 'the hub cannot say whether hub:%s applied it: %s: %s'
                           % (doc_id, type(e).__name__, e))
    if got.get('valid') is True:
        return None
    return not_owner + NOT_APPLIED % (doc_id, got.get('why') or 'no reason given')


def problem(pm, rel, shown, run=None, rules=None, confirm=None):
    """The line for the file `rel` (repo-relative, `/`) of the repository `pm`, shown as `shown`,
    or None when it is committed by the owner and unchanged, or by the hub's apply of an owner
    approval (_hub_line), or is not there and never was tracked. `run(args, cwd)` gives a
    kitlib.git.cmd Result (default kitlib.git.cmd.call); `rules` the owner rules (default the
    repository's kitlib.config.load owner_rules); `confirm` the hub's answer (_hub_line; None
    asks no hub). Raises when git cannot answer."""
    if run is None:
        from kitlib.git import cmd
        run = cmd.call
    if not git(run, ['ls-files', '--', rel], pm):          # untracked: never committed
        # no file at all is an empty config: nothing to commit (a tracked one deleted is a change)
        return NEVER % shown if os.path.lexists(os.path.join(pm, *rel.split('/'))) else None
    if git(run, ['status', '--porcelain', '--', rel], pm):
        return DIRTY % (shown, pm, rel)
    author = git(run, ['log', '-1', '--format=%ae', '--', rel], pm)
    if not author:
        return NEVER % shown
    rules = rules if rules is not None else _rules(pm)
    why = rules.identity_problem()
    if why:
        return NO_OWNER % (shown, why)
    if not rules.is_owner(author):
        return _hub_line(run, pm, rel, shown, confirm)
    return None
