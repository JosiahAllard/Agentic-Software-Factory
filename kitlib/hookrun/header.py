"""The kit header: what every session and subagent is told at its start (docs/content.md "Kit
header"). Names no host; each host's adapter renders it into its own hook output (on Claude Code,
SessionStart and SubagentStart additionalContext).

  text(kit, user, cwd)
              the header for the kit folder `kit` (absolute; the root kitboot bound), then the
              kit's rules for every agent (RULES), with the Dev Drive warning (NO_DEV_DRIVE) when
              the machine config sets no dev_drive, then the group rules for `cwd` (group_text)
  group_text(kit, cwd, user, run, ctx, loc)
              the shared rules of each guard_repo_groups group that lists `cwd`'s main checkout,
              from the PM repository's .pm-kit/groups/<group>/rules.md, each served only while it
              is committed by the owner (or by the hub's apply of an owner approval) and
              unchanged, else one "not served" line; the whole block at most GROUP_RULES_MAX
              characters; never raises (docs/hub-approvals.md "Group rules")

Skills and role files name the kit's folder `<kit>` (docs/content.md "Skills"), and a role or skill
body is not substituted on every host, so the header says once, at the start, what `<kit>` is. A
repository holds no copies of the kit's tools (docs/install.md "Ported repo tools"):
every call is `python <kit>/tools/<x>.py -C <checkout>`.
"""
import os
import re

# Said at every start while the guard's outer bound on agent writes (docs/guard-jail-roles.md "Write jail",
# "Outer bound") is off for want of a usable dev_drive: unset, relative, not an existing folder, or
# a machine config that does not read.
NO_DEV_DRIVE = ('Warning: the machine config sets no usable dev_drive (the Dev Drive\'s root folder: unset, '
                'relative, not an existing folder, or the config cannot be read), so the guard does not hold '
                'agent writes to the Dev Drive. The owner sets dev_drive (docs/kit-json.md "Machine config keys").')

# The kit's rules for every session and agent, on every host: their one home (docs/content.md "Kit
# header"). Role files and skills cite them, never restate them.
RULES = (
    'Kit rules for every session and agent:',
    '- Never send the owner\'s personal details (email address, name, account names) off this machine; '
    'web fetches use a neutral User-Agent.',
    '- Search inside a repository, worktree or known folder, with a timeout; never from a drive root. '
    'Docs: `python <kit>/tools/doc_index.py -C <worktree> --find <topic>`, then the one section it names '
    '(`--section "<heading>"`), never docs/INDEX.md whole; code: `python <kit>/tools/codemap.py`. Use your '
    'search and read tools, not shell grep, cat or sed. Scripts and scratch files go in your scratch '
    'folder, never a repository.',
    '- One write per shell call: never chain a commit, merge, reset, backlog write or landing command with '
    'other commands; a kit tool call is bare (no `cd` prefix, pipe or wrapper).',
    '- End only a process you started, by its pid while its start time matches; never by name or command '
    'line. The one exception is plain `machine_lock.py stop` of a scheduled run held '
    'past twice its guide, which the lock allows (<kit>/docs/lock-api.md "Who may").',
    '- A classifier refusal, a permission denial or a tool\'s `REFUSED:` on substance is final: send your '
    'caller the exact command, folder and message and go on with other work; never retry, reword or route '
    'it round. A kit-guard refusal: fix the form its `Instead:` line gives, then retry (skill backlog-ops, '
    '"Refusals").',
    '- A subagent reports in its reply text, about 40 lines, never a report file.',
)

_READ = object()

# The whole group block's bound (every "Group rules (G):" line, file text and "not served" line
# together), so the header has a fixed bound under the hosts' caps (docs/content.md "Kit header").
GROUP_RULES_MAX = 3000
GROUP_NAME = re.compile(r'[A-Za-z0-9_-]+')
SERVED = 'Group rules (%s):\n%s'
NOT_SERVED = 'Group rules (%s) not served: %s; tell the owner'


def dev_drive_note(user=_READ, kit=None):
    """NO_DEV_DRIVE when the guard's outer bound has no Dev Drive to hold writes to, else None. It
    asks what the guard asks (kitlib.guard.jail.dev_root: the guard's tolerant read of the machine
    config, Ctx.user; an absolute dev_drive that is an existing folder), so the warning and the
    bound always agree. `user` is a machine config as Ctx.user returns it (default: this
    machine's, read here). A process under the kit's home fence (kitlib.config.user.fenced: the
    kit's tests and their children) reads no machine config here and says nothing."""
    from kitlib.config import user as kuser
    from kitlib.guard import jail
    if user is not _READ:
        return None if jail.dev_root_of(user) else NO_DEV_DRIVE
    if kuser.fenced():
        return None
    try:
        from kitlib.guard import context
        dev = jail.dev_root(context.Ctx(kit=kit))
    except Exception:  # noqa: BLE001 - a config that does not read leaves the bound off: say so
        dev = None
    return None if dev else NO_DEV_DRIVE


def group_text(kit, cwd, user=_READ, run=None, ctx=None, loc=None):
    """The group rules block for a session in `cwd`, or '' (docs/hub-approvals.md "Group rules").
    The groups are those of the machine config's guard_repo_groups (`user`, as dev_drive_note:
    default this machine's, and nothing under the kit's home fence) that list cwd's main checkout
    (`ctx`, a kitlib.guard.context.Ctx, default Ctx(kit=kit): main_top, compared with the guard's
    strict real as kitlib.guard.jail.group_tops), in name order. Each group G's rules are the PM
    repository's (`loc`, a kitlib.config.user Location, default ctx's) GROUPS_DIR/G/RULES_NAME,
    served as SERVED when kitlib.ownerfiles.committed passes it with no hub call (`run` its git),
    else one NOT_SERVED line. No cwd, no main checkout, no group or a config that does not read
    gives ''; an exception in one group's check is that group's NOT_SERVED line. The block is at
    most GROUP_RULES_MAX characters. Never raises."""
    if not cwd:
        return ''
    from kitlib.config import user as kuser
    if user is _READ and kuser.fenced():
        return ''
    try:
        from kitlib.config import pm as kpm
        from kitlib.guard import context, jail, paths
        ctx = ctx if ctx is not None else context.Ctx(kit=kit)
        user = ctx.user() if user is _READ else user
        table = (user or {}).get('guard_repo_groups')
        if not isinstance(table, dict) or ctx.pm_data_error():
            return ''
        strict, own = paths.posix(), ctx.main_top(cwd)
        if not own:
            return ''
        names = kpm.group_names(table, jail.real(own, strict), real=lambda p: jail.real(p, strict))
        if not names:
            return ''
        loc = loc if loc is not None else ctx.config_location()
        pm = loc.pm if loc.state in (kuser.OK, kuser.LEFTOVER) else None
    except Exception:  # noqa: BLE001 - no group known: the header stands without a block
        return ''
    out, used = [], 0
    for name in names:
        try:
            body, why = _group_rules(name, pm, run)
        except Exception as e:  # noqa: BLE001 - one group's failure is its own line
            body, why = None, 'could not check: %s' % type(e).__name__
        shown = name if GROUP_NAME.fullmatch(name) else repr(name)[:40]
        room = GROUP_RULES_MAX - used - (1 if out else 0)
        piece = SERVED % (shown, body) if body is not None else None
        if piece is None or len(piece) > room:
            why = why or 'over the cap of %d characters for all group rules' % GROUP_RULES_MAX
            bare = len(NOT_SERVED % (shown, ''))
            if bare > room:
                break
            piece = NOT_SERVED % (shown, why[:room - bare])
        out.append(piece)
        used += len(piece) + (1 if len(out) > 1 else 0)
    return '\n'.join(out)


def _group_rules(name, pm, run):
    """(the rules text, None) for the group `name` of the PM repository `pm`, or (None, why it is
    not served). Raises when git cannot answer."""
    from kitlib.config import user as kuser
    from kitlib.ownerfiles import committed
    if not GROUP_NAME.fullmatch(name):
        return None, 'not a usable group name (letters, digits, _ and - only)'
    if not pm:
        return None, 'the machine config names no PM repository'
    rel = kuser.GROUPS_DIR + name + '/' + kuser.RULES_NAME
    full = os.path.join(pm, *rel.split('/'))
    if not os.path.isfile(full):
        return None, '%s is not in %s' % (rel, pm)
    try:
        with open(full, encoding='utf-8') as f:
            body = f.read().strip()
    except (OSError, UnicodeError) as e:
        return None, '%s cannot be read: %s' % (rel, type(e).__name__)
    why = committed.problem(pm, rel, rel, run, confirm=None)     # no hub on a start path
    return (None, why) if why else (body, None)


def text(kit, user=_READ, cwd=None):
    from kitlib.hookrun import main
    k = kit.replace('\\', '/').rstrip('/')
    head = ('PM kit header. The kit folder is %s. In the kit\'s skills and role files, `<kit>` means '
            'that folder: `python <kit>/tools/machine_lock.py status` is '
            '`%s "%s/tools/machine_lock.py" status`. The kit\'s tools run from that folder, never '
            'from a copy in the repository: a tool that acts on a checkout is named with -C, as in '
            '`python <kit>/tools/preflight.py -C <worktree>`, and runs the same from any directory. '
            'Every other name in angle brackets (`<worktree>`, `<repo>`, `<slug>`, `<branch>` and the '
            'like) is a placeholder you fill in from your brief, never a folder to look for.'
            % (k, main.mcp_interpreter(), k))
    note = dev_drive_note(user, kit)
    groups = group_text(kit, cwd, user)
    return head + '\n' + '\n'.join(RULES) + ('\n' + note if note else '') + ('\n' + groups if groups else '')
