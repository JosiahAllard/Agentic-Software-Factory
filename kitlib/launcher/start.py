"""Starting a session in its own window (docs/launcher.md "Start").

  start       a coordinator (the default agent), any other agent, or a plain session (no agent)
  start_entry a sessions.json entry by key: its repo, agent, stem and brief
  deep        a deep-worker: its role's model (deep_model), effort xhigh, a brief, a requester to report to
  consultant  one long-lived consultant per repo that answers engineering questions
  topic       a plain session marked topic, in a linked worktree, building one batch of records
  homes       list a main checkout's home worktrees, or remove one

Every function returns the lines it says; a refusal is a LaunchError (nothing started, nothing
written). None of them stops a running session: a hand-off starts the successor; stop the old
one with stop.py once its successor has checked in.
"""
import json
import os
import re
import sys

from kitlib import kitroot
from kitlib.host import agentname
from kitlib import content as kcontent
from kitlib.config import user as kuser
from kitlib.fs import atomic
from kitlib.fs import replace as fsreplace
from kitlib.launcher import accounts as A
from kitlib.git import cmd
from kitlib.git import repo as gitrepo
from kitlib.host import registry
from kitlib.ledger import rulebook
from kitlib.launcher import home, lookup, pipes, sessionsettings, state, window
from kitlib.launcher.settings import LaunchError

DEFAULT_PROMPT = ('Start up now: run your start-up routine, read your state note (in the '
                  '<repo slug>-coordinator subfolder of the agent temp folder, AGENT_TEMP else TEMP, as '
                  'state-<your session name>.md), then continue the queue in the state note.')
HOME_NOTE = (' Your start folder %s is a home worktree of the main checkout %s, and a relative path resolves in '
             'it: do not write there; your branch work goes in your own worktree, and the main checkout, by '
             'absolute path, is read-only to you.')
# the roles --home-worktree may start in a home: a session in a linked worktree may write only that
# worktree and temp (docs/guard-jail-roles.md "Write jail"). A consultant's notes file is in agent temp
# (consultant_notes_path); a coordinator's state note is in agent temp too (COORDINATOR_FOLDER), so the
# note is not a reason to refuse one; only these two roles are given a home (docs/launcher.md "The home worktree")
HOME_ROLES = (window.DEEP_WORKER, window.CONSULTANT)
HOME_REFUSED = ('--home-worktree is for deep-worker and consultant sessions only: a %s session may not be given a '
                "home worktree; a coordinator's state note is in agent temp, not in the main checkout; nothing "
                'was started.')
AUTOCOMPACT = (100000, 1000000)  # the CLI's range for --autocompact
SLUG = re.compile(r'^[a-z0-9][a-z0-9-]{1,40}\Z')
DEFAULT_AUTOCOMPACT = 200000   # a coordinator, another agent or a plain session; deep and consultant set their own
DEEP_AUTOCOMPACT = 500000
CONSULTANT_AUTOCOMPACT = (100000, 500000)
CONSULTANT_DEFAULT_AUTOCOMPACT = 350000
# a sessions.json entry of that agent, bare or with the kit plugin's prefix (kitlib.host.agentname)
ROLE_AUTOCOMPACT = {'consultant': CONSULTANT_DEFAULT_AUTOCOMPACT, 'deep-worker': DEEP_AUTOCOMPACT}
KIT = kitroot.root()
# the kit plugin's agents, read from the role files (content/roles/*.md, kitlib.content.roster; rendered as
# hosts/claude/shell/agents/*.md): a bare one of these is started with the plugin's prefix, any other name as given
KIT_AGENTS = tuple(r.name for r in kcontent.roster(KIT))
# a kit agent's old name -> its name now: started as the new one, for one release (docs/ROSTER.md);
# the guard's role policy reads the same table (kitlib.content.ALIASES)
AGENT_ALIASES = kcontent.ALIASES
LONG_MODEL = 'opus[1m]'          # a consultant's; a deep-worker runs its role's own model (deep_model)
CLI_HOST = 'claude'              # the host whose CLI every launch starts (window.claude_command)
# a consultant's notes file: <agent temp>/<repo>-consultant/notes.md (consultant_notes_path), outside
# the repository, so the write jail leaves it open in a home worktree. The agent-temp sweep keeps any
# <name>-consultant and <name>-coordinator folder (optional/agenttemp/agent_temp_sweep.py BUILT_IN_KEEP);
# COORDINATOR_FOLDER is where a coordinator's state note goes (its role file names the path)
CONSULTANT_FOLDER = '%s-consultant'
COORDINATOR_FOLDER = '%s-coordinator'
CONSULTANT_NOTES = 'notes.md'
NOTES_DEFAULT = None             # --notes-path left out: consultant_notes_path
OLD_NOTES = os.path.join('docs', 'ops', 'consultant-notes.local.md')   # the default before; copied, never deleted
DIGEST = os.path.join('docs', 'conventions-digest.md')
# The first messages of a deep-worker and a consultant, filled by name. kitlib.launcher.unlisted reads a
# running session's launch back from them (the hub's usage crossover of a session with no sessions.json
# entry), so a change here is a change there.
DEEP_PROMPT = ("You are %(name)s, a deep-worker session started for the session named '%(requester)s'. Read your brief "
               "%(brief)s first and work only from it. Before changing anything, make your own git worktree and "
               "branch with the repo's worktree tool (EnterWorktree if it has none); never edit the main checkout, "
               "and never merge, land or push. When the work is done, or you are blocked on something only the "
               "requester can settle, SendMessage your report to '%(requester)s' (ListAgents finds it; if it is "
               "gone, send it to this repository's coordinator), then stay idle: the requester closes this window.")
# a deep-worker moved to another account (launch.py deep --predecessor): it carries on in its predecessor's worktree
DEEP_SUCCESSOR_PROMPT = (
    "You are %(name)s, a deep-worker session started for the session named '%(requester)s', succeeding "
    "%(predecessor)s, which reached its account's usage limit and does nothing more; never wait on it. Read its "
    "state note %(state)s first (if there is none, it stopped before writing one: find its worktree and branch "
    "with git worktree list and start from its last commit), then your brief %(brief)s, and work only from them. "
    "Carry on in its worktree and on its branch; make no new worktree, never edit the main checkout, and never "
    "merge, land or push. When the work is done, or you are blocked on something only the requester can settle, "
    "SendMessage your report to '%(requester)s' (ListAgents finds it; if it is gone, send it to this "
    "repository's coordinator), then stay idle: the requester closes this window.")
# the span of CONSULTANT_PROMPT every version shares (launcher.unlisted reads a consultant by it)
CONSULTANT_HEAD = (
    "You are %(name)s, a consultant session for the repository at %(repo_path)s. Read its conventions digest "
    "docs/conventions-digest.md, then your notes file %(notes)s (create it on your first call if it is missing)")
CONSULTANT_PROMPT = CONSULTANT_HEAD + (
    ", reply 'ready', and stay idle until asked: no crons, monitors, wake-ups or polling. Answer engineering "
    "questions by SendMessage to whoever asked, and an owner-policy question a standing rule covers from the "
    "repo's rulebook (ledger.py rules --repo), citing the rule's key; record every call and durable fact in your "
    "notes file, which alone keeps them. Never edit code, commit, land or dispatch builds. After a compaction, "
    "reread the digest and the notes file.")
# --checkin: the file a session moved by the hub writes once it has read its notes (docs/launcher.md "Usage crossover")
CHECKIN_NOTE = (" Once you have done that first reading, write any text to the file %s: the hub's usage crossover "
                "waits for that file before it closes the session you succeed.")


def agent_temp(host):
    """The agents' temp folder: AGENT_TEMP, else TEMP, else the home folder."""
    return kuser.agent_temp(host.env, host.home)


def consultant_notes_path(host, repo):
    """The default notes file of the consultant of `repo` (its slug)."""
    return os.path.join(agent_temp(host), CONSULTANT_FOLDER % repo, CONSULTANT_NOTES)


def consultant_repo(folder):
    """The --repo slug launch.py consultant gives a repo folder: the kit's folder-to-name rule
    (kitlib.ledger.rulebook.normal: lower-cased, '_' as '-'). The session is 'consultant-' + this."""
    return rulebook.normal(folder)


def cli(*args):
    """A launch.py command line for the owner or a coordinator to run."""
    kit = kitroot.root()
    return '%s "%s" %s' % (kitroot.python(), os.path.join(kit, 'tools', 'launch.py'), ' '.join(args))


def stop_cmd(name, successor=None, pid=None):
    parts = ['stop', '--name', window.q(name)]
    if successor:
        parts += ['--successor', window.q(successor)]
    if pid:
        parts += ['--pid', str(pid)]
    return cli(*parts)


def predecessor_text(old, coordinator=True):
    """The first-message opening for a successor. Only a coordinator's successor lands: the landing
    sentence is left out for any other role (a consultant, a deep-worker, a plain session)."""
    if not coordinator:
        return "You succeed %s, which has checkpointed and does nothing more; never wait on it. " % old
    return ("You succeed %s, which has checkpointed and lands nothing more. Queue every LAND verdict its state "
            "note lists that the owner (or a ledger ruling) has cleared for landing; hold the rest until the "
            "owner gives the go; never wait on the old session. " % old)


def _check_common(model, effort, autocompact, lo_hi=AUTOCOMPACT):
    if model and not window.MODEL.match(model):
        raise LaunchError("--model '%s' is not a model alias or name." % model)
    if effort and effort not in window.EFFORTS:
        raise LaunchError('--effort must be one of %s, not %r.' % (', '.join(window.EFFORTS), effort))
    if autocompact and not lo_hi[0] <= int(autocompact) <= lo_hi[1]:
        raise LaunchError('--autocompact must be %d..%d tokens, not %s.' % (lo_hi[0], lo_hi[1], autocompact))


def account_folder(settings, account=None, org=None):
    """(config folder for CLAUDE_CONFIG_DIR or None for the default folder, label 'account N'/'org N', tag)."""
    if bool(account) == bool(org):
        raise LaunchError('Give --account N or --org N, one of them.')
    if org:
        d = A.org_launch_dir(settings, org)
        return d, 'org %s' % org, 'o%s' % org
    d = A.launch_dir(settings, account)
    return (None if settings.is_default(d) else d), 'account %s' % account, 'a%s' % account


def run_as(agent):
    """The --agent value for `agent`: a bare kit agent qualified with the plugin's prefix
    (kitlib.host.agentname), an old name (AGENT_ALIASES) as its new one; a prefixed name, a repo's own
    agent or None unchanged."""
    agent = AGENT_ALIASES.get(agent, agent)
    return agentname.qualified(agent) if agent in KIT_AGENTS else agent


def window_text(settings, host, name, role, folder, command, config_dir):
    return window.script(name, role, folder, command, config_dir, host.env('AGENT_TEMP'))


def start(settings, host, repo=None, repo_path=None, account=None, org=None, prompt=None, brief=None,
          default_prompt=DEFAULT_PROMPT, name=None, predecessor=None, no_agent=False, agent=None,
          model=None, effort=None, autocompact=None, whatif=False, home_worktree=False,
          remote_control=True, mark=None, permission_mode=None, mcp=(), cli_host=None):
    """Open a session's window; the lines it says. The repo folder is --repo-path, or the
    launcher.repos entry for --repo. autocompact None is DEFAULT_AUTOCOMPACT; 0 passes no
    --autocompact (the CLI's own window). home_worktree: an agent session whose folder is a main
    checkout starts in its home worktree instead (home_folder). remote_control False: no
    --remote-control on the command line (window.claude_command; for measurement). mark: the
    PM_KIT_ROLE the window sets in place of the one its agent gives (window.role_for): a topic
    session is a plain session marked window.TOPIC (topic). permission_mode None: the window's own
    default (window.session_command); else one of window.PERMISSION_MODES. A host with a
    `session_spec` (sessionsettings.Spec; launch.py sets it) starts the session with --settings:
    the rendered file, or with `mcp` (MCP server names) or a pack the main checkout's .kit.json
    turns off (packs_off) a file of this session's own, written only when the window opens and
    removed when opening it fails. cli_host None or CLI_HOST: that path; another host's name: that
    host's coordinator root (_start_root), every Claude-only flag refused first (ROOT_REFUSED)."""
    if cli_host and cli_host != CLI_HOST:
        given = dict(account=account, org=org, mcp=mcp, autocompact=autocompact is not None,
                     remote_control=not remote_control, permission_mode=permission_mode is not None,
                     agent=agent is not None, no_agent=no_agent, home_worktree=home_worktree)
        for key, flag, why in ROOT_REFUSED:
            if given[key]:
                raise LaunchError('--host %s: drop %s: %s. Nothing was started.'
                                  % (cli_host, flag, why.format(h=cli_host)))
        return _start_root(settings, host, cli_host, repo, repo_path, prompt, brief, default_prompt, name,
                           predecessor, model, effort, whatif)
    if autocompact is None:
        autocompact = DEFAULT_AUTOCOMPACT
    _check_repo_args(repo, repo_path)
    agent = None if no_agent else (agent or settings.coordinator_agent)
    if agent and not window.AGENT.match(agent):
        raise LaunchError("--agent '%s' is not an agent name." % agent)
    _check_common(model, effort, autocompact)
    role = mark or window.role_for(agent, settings.coordinator_agent)
    if home_worktree:
        check_home_role(role)
    folder = _repo_folder(settings, repo, repo_path)
    config_dir, label, tag = account_folder(settings, account, org)
    prompt = first_prompt(prompt, brief, default_prompt, predecessor, role == window.COORDINATOR)
    repo_label = repo or os.path.basename(os.path.normpath(folder))
    derived = not name
    name = name or '%s-%s-%s' % (repo_label.lower(), agentname.bare(agent) or 'session', tag)
    window.check_name(name, derived)
    out, add_dir = [], None
    if home_worktree and role != window.PLAIN:
        start_in, add_dir, out = home_folder(host, folder, name, whatif)
        if add_dir:
            prompt += HOME_NOTE % (start_in, add_dir)
            folder = start_in
    settings_path, settings_data = _session_settings(host, mcp, name, out, role, folder)
    command = window.claude_command(name, prompt, run_as(agent), model, effort, autocompact, add_dir=add_dir,
                                   remote_control=remote_control, permission_mode=permission_mode,
                                   settings=settings_path)
    text = window_text(settings, host, name, role, folder, command, config_dir)
    if whatif:
        wrote = ['Would write the session settings to %s' % settings_path] if settings_data else []
        return out + wrote + ['Would open a new window running:', window.shown(text)]
    after_ms = pipes.launch_ms(host.now())      # the registry record the window makes starts after this
    kw = window.open_args(name, settings)
    if settings_data:
        atomic.write_text(settings_path, json.dumps(settings_data, indent=2) + '\n', makedirs=True)
    try:
        host.open_window(text, **kw)
    except BaseException:
        if settings_data:
            fsreplace.remove(settings_path)
        raise
    out = out + ['Started %s (%s) in %s. Remote Control name: %s'
                 % (name, label, window.opened_in(name, kw.get('terminal')), name)]
    try:            # the window is open: a fault here must not read as a failed launch
        said = host.record_pipe(settings, name, after_ms)
    except (OSError, ValueError, LaunchError) as e:
        said = 'pipe not recorded (%s): the hub resolves it at send time' % e
    return out + ([said] if said else [])


# the start flags another host's root refuses, checked on the values given (start): (start's argument,
# the launch.py flag, why, {h} the host); one message, '--host <h>: drop <flag>: <why>. Nothing was started.'
ROOT_REFUSED = (
    ('account', '--account', 'the launcher passes no account to a {h} root'),
    ('org', '--org', 'the launcher passes no account to a {h} root'),
    ('mcp', '--mcp', 'the launcher passes no session settings file to a {h} root'),
    ('autocompact', '--autocompact', 'the launcher passes no compact window to a {h} root'),
    ('remote_control', '--no-remote-control', 'the launcher passes no Remote Control flag to a {h} root'),
    ('permission_mode', '--permission-mode', 'the launcher passes no permission mode to a {h} root'),
    ('agent', '--agent', 'the launcher starts a {h} root as the coordinator only'),
    ('no_agent', '--no-agent', 'the launcher starts a {h} root as the coordinator only'),
    ('home_worktree', '--home-worktree', 'the launcher gives a coordinator no home worktree'))


def _start_root(settings, host, cli_host, repo, repo_path, prompt, brief, default_prompt, name, predecessor,
                model, effort, whatif):
    """start for another host's coordinator root: its window (window.script with cli_host: the
    PM_KIT_HOST line) runs the command host.root_cli(cli_host) builds (tools/launch.py sets it to the
    host adapter's root_command: kitlib imports no host). No account folder, home worktree,
    session settings or pipe record; the name defaults to <repo>-coordinator-<host>."""
    if host.root_cli is None:
        raise LaunchError('this launcher cannot start a %s session; run tools/launch.py.' % cli_host)
    _check_common(model, None, None)          # the effort names are the host's (its root_command checks them)
    role = window.COORDINATOR
    _check_repo_args(repo, repo_path)
    folder = _repo_folder(settings, repo, repo_path)
    prompt = first_prompt(prompt, brief, default_prompt, predecessor, True)
    derived = not name
    name = name or '%s-coordinator-%s' % ((repo or os.path.basename(os.path.normpath(folder))).lower(), cli_host)
    window.check_name(name, derived)
    try:
        command = host.root_cli(cli_host)(name, prompt, folder, model, effort)
    except ValueError as e:
        raise LaunchError('--host %s: %s. Nothing was started.' % (cli_host, e)) from None
    text = window.script(name, role, folder, command, None, host.env('AGENT_TEMP'), cli_host=cli_host)
    if whatif:
        return ['Would open a new window running:', window.shown(text)]
    kw = window.open_args(name, settings)
    host.open_window(text, cli_host=cli_host, **kw)
    return ['Started %s (%s, its own login) in %s; no peer pipe on %s.'
            % (name, cli_host, window.opened_in(name, kw.get('terminal')), cli_host)]


def _check_repo_args(repo, repo_path):
    if bool(repo) == bool(repo_path):
        raise LaunchError('Give --repo <name in launcher.repos> or --repo-path <folder>, one of them.')


def _repo_folder(settings, repo, repo_path):
    """The session's folder: `repo_path`, else launcher.repos' `repo`; a LaunchError when it is no folder."""
    folder = repo_path or settings.repo_path(repo)
    if not os.path.isdir(folder):
        raise LaunchError('No repo at %s' % folder)
    return folder


def first_prompt(prompt, brief, default_prompt, predecessor, coordinator):
    """A started session's first message: `prompt` (else `default_prompt`) with the standing brief
    named first, after the predecessor's lines (predecessor_text) when it succeeds one."""
    if not prompt:
        prompt = ('Start up now: read your standing brief %s first, then run your start-up routine and '
                  'begin.' % brief) if brief else default_prompt
    elif brief:
        prompt = 'Read your standing brief %s first. ' % brief + prompt
    if predecessor:
        prompt = predecessor_text(predecessor, coordinator) + prompt
    return prompt


def check_home_role(role):
    """A LaunchError unless a session of `role` may start in a home worktree (HOME_ROLES; a plain
    session keeps its folder, so it passes)."""
    if role != window.PLAIN and role not in HOME_ROLES:
        raise LaunchError(HOME_REFUSED % role)


def check_home_entry(settings, entry):
    """check_home_role for the session a sessions.json entry starts (entry_start_args)."""
    if isinstance(entry, dict):
        agent = entry.get('agent')
        agent = (agent if isinstance(agent, str) else settings.coordinator_agent) if agent else None
        check_home_role(window.role_for(agent, settings.coordinator_agent))


def home_folder(host, folder, name, whatif=False):
    """(start folder, main checkout or None, lines) for a session named `name` whose folder is
    `folder`. A main checkout gives the name's home worktree (home.py), made or refreshed here
    unless `whatif`; any other folder (a linked worktree, a folder outside git) is used as given.
    Refused (LaunchError, nothing started or created) when git cannot place the folder, a session
    named `name` is running (the home is its folder; it is never moved under it), or git does not
    ignore the home worktree's folder (it would show in the main checkout as untracked)."""
    place = host.place(folder)
    if place.kind == gitrepo.UNKNOWN:
        raise LaunchError('--home-worktree: git cannot place %s (%s); nothing was started.' % (folder, place.detail))
    if place.kind != gitrepo.MAIN:
        return folder, None, ['--home-worktree: %s is not a main checkout (%s); the session starts there.'
                              % (folder, 'a linked worktree' if place.kind == gitrepo.LINKED else 'not in git')]
    main = os.path.normpath(place.top)
    path = home.home_path(main, name)
    live = [p for p in _sessions(host) if lookup.rc_name(p.get('CommandLine'))
            and home.home_path(main, lookup.rc_name(p.get('CommandLine'))) == path]   # Deep-X, deep-x-: one home
    if live:
        running = sorted({lookup.rc_name(p.get('CommandLine')) for p in live})
        raise LaunchError("--home-worktree: a session named '%s' is already running (PID %s) in its home worktree "
                          "%s, the one '%s' would use; stop it first. Nothing was started."
                          % ("', '".join(running), lookup.pids(live), path, name))
    if host.git_ignored(main, path) is not True:      # git answers for a path that does not exist yet
        raise LaunchError('--home-worktree: git in %s does not ignore %s; add %s/ to its .gitignore (an '
                          'untracked folder in the main checkout stops a landing). Nothing was started.'
                          % (main, path, home.folder().replace(os.sep, '/')))
    if not whatif:
        os.makedirs(os.path.dirname(path), exist_ok=True)
    out = host.home_worktree(main, path, whatif)
    local = os.path.join(main, home.state_folder(), 'settings.local.json')
    if os.path.isfile(local):
        out.append('Warning: %s is untracked and is not in the home worktree; the host reads it from the start '
                   'folder, so this session runs without it.' % local)
    return path, main, out


def entry_start_args(settings, key, entry, account, prompt, predecessor=None, name=None, any_brief=False):
    """start() keyword arguments for a sessions.json entry: its repo, its stem as the name, its
    brief, and no agent for a plain entry. The brief goes to an agent entry only (a hand-off: a
    plain entry's prompt names its brief already), or to any entry with one when any_brief (reboot.py's
    one-shot, after a boot)."""
    args = dict(repo=entry.get('repo'), account=account, name=name or '%s-a%s' % (entry['stem'], account),
                prompt=prompt, predecessor=predecessor)
    if entry.get('agent'):
        if isinstance(entry['agent'], str):
            args['agent'] = entry['agent']
            role = agentname.bare(entry['agent'])
            if role in ROLE_AUTOCOMPACT:
                args['autocompact'] = ROLE_AUTOCOMPACT[role]
    else:
        args['no_agent'] = True
    if entry.get('brief') and (entry.get('agent') or any_brief):
        args['brief'] = entry['brief']
    return args


def packs_off(host, packs, folder):
    """(the packs of `packs` the .kit.json of `folder`'s MAIN checkout turns off, sorted; that
    checkout's folder name) (docs/launcher.md "Session settings"): a branch's own .kit.json never
    flips a pack. A folder git cannot place in a checkout turns none off; a .kit.json that cannot be
    read is a LaunchError."""
    from kitlib import config as kconfig
    if not packs:
        return [], None
    place = host.place(folder)
    main = (gitrepo.main_checkout_toplevel(folder, place)
            if place.kind in (gitrepo.MAIN, gitrepo.LINKED) else None)
    if not main:
        return [], None
    try:
        section = kconfig.load(main).section('packs')
    except kconfig.ConfigError as e:
        raise LaunchError('cannot tell which packs %s turns off: %s' % (kconfig.config_path(main), e)) from None
    return sorted(p for p in packs if section.get(p) is False), os.path.basename(os.path.normpath(main))


def _session_settings(host, mcp, name, out, role=None, folder=None):
    """(the --settings file, the JSON start writes there or None) for a session `name` in `folder`:
    none when the host has no session_spec (a refusal when `mcp` asks for servers) or the
    rendered file is missing (said in `out`). A pack the main checkout turns off (packs_off) gives
    the session a file of its own with that pack's plugin off."""
    spec = host.session_spec
    if spec is None:
        if mcp:
            raise LaunchError('--mcp needs the session settings, which this launcher has none of.')
        return None, None
    off, repo_name = packs_off(host, spec.packs, folder) if folder else ([], None)
    path, missing = sessionsettings.resolve(spec)
    if missing:
        out.append(missing)
        return None, None
    return sessionsettings.plan(spec, path, mcp, agent_temp(host), name, int(pipes.launch_ms(host.now())),
                                off, repo_name)


def start_entry(settings, host, key, account=None, prompt=None, whatif=False, home_worktree=False,
                permission_mode=None):
    """Start the sessions.json entry `key`. On the entry's own account it keeps the entry's recorded
    name (a recycle's <stem>-a<N>-r<M> included), so liveness, which checks that name, sees it come
    back; on another account it is <stem>-a<N>. `account` may be a number, 'current' (the account this
    process runs on, else pick-account's) or 'auto' (pick-account's). Refused while any session of its
    stem runs. Once started, the account and name are recorded in sessions.json (and coordinators.json
    for a repo's main coordinator), as a hand-off records them, so the hub finds the session by them.
    An entry of another host (its `host` field, state.host_of) starts that host's root (start's
    cli_host): `account` refused, its recorded name kept (else <stem>-<host>), and only the name
    recorded, in sessions.json alone (coordinators.json holds account numbers; a root has none)."""
    from kitlib.launcher import handoff        # at call time: handoff imports this module
    sessions = state.read_sessions(settings)
    entry = sessions.get(key)
    if not isinstance(entry, dict) or not entry.get('stem'):
        raise LaunchError('sessions.json has no entry %r with a stem.' % key)
    cli_host = state.host_of(entry, key)
    if cli_host != CLI_HOST:
        return _start_root_entry(settings, host, key, entry, cli_host, account, prompt, whatif, home_worktree,
                                 permission_mode)
    coordinators = state.read_coordinators(settings)   # before anything starts: a refusal here starts nothing
    if lookup.running_stem(host.processes(), entry['stem']):
        raise LaunchError("A session of '%s' (stem %s) is already running; stop it first or use handoff."
                          % (key, entry['stem']))
    out = []
    if account == 'current':
        account, note = A.resolve_current(settings, host.now(), host.environ)
        if note:
            out.append(note)
    elif account == 'auto':
        account = _pick_or(settings, host, account, out)
    same = not account or str(account) == str(entry.get('account'))
    account = account or entry.get('account')
    name = entry.get('name') if same and entry.get('name') else None
    args = entry_start_args(settings, key, entry, str(account), _entry_prompt(entry, prompt), name=name)
    out += start(settings, host, whatif=whatif, home_worktree=home_worktree, permission_mode=permission_mode,
                 **args)
    if whatif or not str(account).isdigit():         # no account number: nothing to record
        return out

    def record(sessions, coordinators, entry):
        handoff.record_move(settings, sessions, coordinators, key, entry, account, args['name'])
        return 'Recorded sessions.json %s : account=%s name=%s' % (key, account, args['name'])
    return out + _record_entry(settings, key, record)


def _entry_prompt(entry, prompt):
    """`prompt`, else for an entry with a state note the line that has it continue from that note."""
    if prompt is None and entry.get('state'):
        return ('Start up now: run your start-up routine, read %s, then continue the queue in the state '
                'note.' % entry['state'])
    return prompt


def _record_entry(settings, key, record, coordinators=True):
    """[the line] of record(sessions, coordinators, entry), run on sessions.json and (`coordinators`,
    else None) coordinators.json read again (start() can wait seconds, and a hub job may have written meanwhile); a read that
    fails or an entry gone is said instead, since the window is open and a fault here must not read
    as a failed launch."""
    try:
        sessions = state.read_sessions(settings)
        coordinators = state.read_coordinators(settings) if coordinators else None
    except LaunchError as e:
        return ['sessions.json not recorded (%s)' % e]
    entry = sessions.get(key)
    if not isinstance(entry, dict):
        return ['sessions.json not recorded: its entry %r is gone' % key]
    return [record(sessions, coordinators, entry)]


def _start_root_entry(settings, host, key, entry, cli_host, account, prompt, whatif, home_worktree,
                      permission_mode):
    """start_entry for an entry of another host (start's cli_host): see start_entry."""
    name = entry.get('name') or '%s-%s' % (entry['stem'], cli_host)
    out = start(settings, host, repo=entry.get('repo'), account=account, prompt=_entry_prompt(entry, prompt),
                brief=entry.get('brief'), name=name, whatif=whatif, home_worktree=home_worktree,
                permission_mode=permission_mode, cli_host=cli_host)
    if whatif:
        return out

    def record(sessions, coordinators, entry):      # the name only: coordinators.json holds account numbers
        entry['name'] = name
        state.write_json(state.path(settings, state.SESSIONS), sessions)
        return 'Recorded sessions.json %s : name=%s' % (key, name)
    return out + _record_entry(settings, key, record, coordinators=False)


def _pick_or(settings, host, account, out, limit=A.HEADROOM_LIMIT):
    if account in (None, '', 'auto'):
        n, _ = A.pick(settings, host.now(), limit)
        out.append('auto picked account %s' % n)
        return n
    return str(account)


def _sessions(host):
    """The launched sessions running now."""
    return lookup.claude_sessions(host.processes())


def _live(host, name):
    """The launched sessions named exactly `name` that are running now."""
    return lookup.find_exact(_sessions(host), name)


def _refuse_live(host, name, why):
    live = _live(host, name)
    if live:
        raise LaunchError("A session named '%s' is already running (PID %s): %s" % (name, lookup.pids(live), why))


def _check_path(flag, path):
    if path is not None and (not path.strip() or re.search(r'[\r\n]', path) or not os.path.isabs(path)):
        raise LaunchError('%s must be an absolute file path on one line.' % flag)


def deep_model():
    """The model a deep-worker starts on: CLI_HOST's for that role (hosts.json's `role_models`
    entry, else its model for the role's tier: kitlib.content.role_model). Unreadable is a
    LaunchError."""
    try:
        host = registry.host(CLI_HOST)
        model = kcontent.role_model(window.DEEP_WORKER, dict(host.tiers), dict(host.role_models), KIT)
    except registry.RegistryError as e:
        raise LaunchError('deep: %s; nothing was started.' % e) from None
    if not model:
        raise LaunchError('deep: no readable %s role file under %s; nothing was started.' % (window.DEEP_WORKER, KIT))
    return model


def deep(settings, host, repo_path, requester, slug, brief=None, brief_text=None, account='auto',
         autocompact=DEEP_AUTOCOMPACT, model=None, effort='xhigh', force=False, plan=False, brief_dir=None,
         home_worktree=False, predecessor=None, state=None, checkin=None, permission_mode=None, mcp=()):
    """A deep-worker session named deep-<slug>. Every check runs before anything is written; a
    --brief-text file is removed again when the launch fails. `predecessor`: the deep-worker it
    succeeds on another account (the hub's usage crossover): it is named deep-<slug>-a<N> and reads
    the predecessor's state note `state` first (DEEP_SUCCESSOR_PROMPT). `checkin`: the file it
    writes after that first reading (CHECKIN_NOTE)."""
    out = []
    if not SLUG.match(slug or ''):
        raise LaunchError("--slug '%s' must be 2-41 characters of a-z, 0-9 and '-', starting with a letter or digit." % slug)
    if not (requester or '').strip() or re.search(r'[\r\n]', requester):
        raise LaunchError("--requester must be the requesting session's name, on one line.")
    if bool(brief) == bool(brief_text):
        raise LaunchError('Give --brief <file> or --brief-text <text>, one of them.')
    if bool(predecessor) != bool(state):
        raise LaunchError('Give --predecessor <name> and --state <file> together, or neither.')
    if predecessor and (predecessor.strip() != predecessor or re.search(r"[\r\n']", predecessor)):
        raise LaunchError('--predecessor must be the session name, on one line, without quotes.')
    _check_path('--state', state)
    _check_path('--checkin', checkin)
    if not autocompact:
        raise LaunchError('--autocompact must be %d..%d tokens, not 0.' % AUTOCOMPACT)
    model = model or deep_model()
    _check_common(model, effort, autocompact)
    if not os.path.isdir(repo_path):
        raise LaunchError('No folder at %s' % repo_path)
    repo_path = os.path.abspath(repo_path)
    if brief:
        brief_path = brief if os.path.isabs(brief) else os.path.join(repo_path, brief)
        if not os.path.isfile(brief_path):
            raise LaunchError('No brief file at %s' % brief_path)
        brief_path = os.path.abspath(brief_path)
    acct = _pick_or(settings, host, account, out)
    A.launch_dir(settings, acct)
    A.check_headroom(settings, acct, host.now(), force, out)
    name = 'deep-' + slug + ('-a%s' % acct if predecessor else '')
    if predecessor == name:
        raise LaunchError("--predecessor '%s' is the name this session would take; pick another --account." % name)
    _refuse_live(host, name, 'stop it first or pick another --slug.')
    if brief_text:
        brief_dir = brief_dir or os.path.join(agent_temp(host), 'deep-briefs')
        brief_path = os.path.join(brief_dir, '%s-%s.md' % (name, host.now().strftime('%Y%m%dT%H%M%S')))
    fields = dict(name=name, requester=requester, brief=brief_path, predecessor=predecessor, state=state)
    prompt = (DEEP_SUCCESSOR_PROMPT if predecessor else DEEP_PROMPT) % fields
    if checkin:
        prompt += CHECKIN_NOTE % checkin
    wrote = False
    if brief_text:
        if plan:
            out.append('Would write the brief text (%d characters) to %s' % (len(brief_text), brief_path))
        else:
            os.makedirs(brief_dir, exist_ok=True)
            with open(brief_path, 'w', encoding='utf-8', newline='') as f:
                f.write(brief_text)
            wrote = True
            out.append('Wrote the brief to %s' % brief_path)
    try:
        out += start(settings, host, repo_path=repo_path, account=acct, name=name, agent='pm-kit:deep-worker',
                     model=model, effort=effort, autocompact=autocompact, prompt=prompt, whatif=plan,
                     home_worktree=home_worktree, permission_mode=permission_mode, mcp=mcp)
    except Exception:
        if wrote:
            try:
                os.remove(brief_path)
            except OSError:
                pass
            out.append('Launch failed; removed %s' % brief_path)
        raise _with_lines(out)
    out.append('After its report is in, stop it: %s' % stop_cmd(name))
    return out


def topic(settings, host, worktree, slug, brief, account='auto', model=None, effort=None, autocompact=None,
          force=False, plan=False, permission_mode=None, mcp=()):
    """A topic session named topic-<slug> (skill topic-session): a plain session (no agent) the owner
    drives, marked window.TOPIC, started in `worktree`, a linked worktree on the branch its records are
    batched for, with `brief` (a file; relative to the worktree) as its first read. Refused, nothing
    started, when the folder is not a linked worktree (never the main checkout), the brief is missing,
    or a session of that name is running."""
    out = []
    if not SLUG.match(slug or ''):
        raise LaunchError("--slug '%s' must be 2-41 characters of a-z, 0-9 and '-', starting with a letter or digit." % slug)
    _check_common(model, effort, DEFAULT_AUTOCOMPACT if autocompact is None else autocompact)
    if not os.path.isdir(worktree or ''):
        raise LaunchError('No folder at %s' % worktree)
    worktree = os.path.abspath(worktree)
    place = host.place(worktree)
    if place.kind != gitrepo.LINKED:
        raise LaunchError('%s is not a linked worktree (%s): a topic session builds in its own worktree on its '
                          "batch's branch, never in a main checkout; make one with the repo's worktree tool first. "
                          'Nothing was started.'
                          % (worktree, 'a main checkout' if place.kind == gitrepo.MAIN else place.detail))
    if not brief:
        raise LaunchError('Give --brief <file>: the topic session reads it first.')
    brief_path = os.path.abspath(brief if os.path.isabs(brief) else os.path.join(worktree, brief))
    if not os.path.isfile(brief_path):
        raise LaunchError('No brief file at %s' % brief_path)
    name = 'topic-' + slug
    acct = _pick_or(settings, host, account, out)
    A.launch_dir(settings, acct)
    A.check_headroom(settings, acct, host.now(), force, out)
    _refuse_live(host, name, 'stop it first or pick another --slug.')
    prompt = ("You are %s, a topic session: a plain session the owner drives directly, in the worktree %s. "
              "Read your brief %s first and work from it with the owner. Pull each record before you work on it "
              "(backlog.py -C <this worktree> --session <key> pull <ID>, the key your brief names; drop "
              "--session when the records carry no session:). Create no records: backlog.py add is refused for "
              "this session; tell the owner what you found, and the owner files it or asks a coordinator to. "
              "Never edit the main checkout, and never merge, land or push. When the owner says the work is done, "
              "run the touched tests and SendMessage the coordinator your brief names the branch, the tip, "
              "the touched-test results and the records it covers; no gate runs before review, the "
              "coordinator asks for the one final gate on the reviewed tip and lands it."
              % (name, worktree, brief_path))
    out += start(settings, host, repo_path=worktree, account=acct, name=name, no_agent=True, model=model,
                 effort=effort, autocompact=autocompact, prompt=prompt, whatif=plan, mark=window.TOPIC,
                 permission_mode=permission_mode, mcp=mcp)
    out.append('When its report is in and the branch has landed, stop it: %s' % stop_cmd(name))
    return out


def _with_lines(out):
    """The exception being handled, as a LaunchError carrying the lines said before it."""
    e = sys.exc_info()[1]
    if isinstance(e, LaunchError):
        e.lines = out + e.lines
        return e
    return LaunchError('%s: %s' % (type(e).__name__, e), out)


def consultant(settings, host, repo_path, repo=None, account='auto', autocompact=CONSULTANT_DEFAULT_AUTOCOMPACT,
               model=LONG_MODEL, effort='high', notes_path=NOTES_DEFAULT, force=False, replace=False, plan=False,
               home_worktree=False, checkin=None, permission_mode=None, mcp=()):
    """The consultant session consultant-<repo>; one per repo unless --replace (an account hand-off).
    notes_path None is consultant_notes_path; then an old notes file in the repo (OLD_NOTES) is
    copied to it on first use, just before the window opens, and never changed or deleted
    (_copy_old_notes). With home_worktree, a notes file in the main checkout is refused.
    `checkin`: the file it writes once it has read its notes (CHECKIN_NOTE)."""
    if home_worktree:
        check_home_role(window.CONSULTANT)
    _check_path('--checkin', checkin)
    out = []
    if not os.path.isdir(repo_path):
        raise LaunchError('No folder at %s' % repo_path)
    repo_path = os.path.abspath(repo_path)
    repo = repo or consultant_repo(os.path.basename(os.path.normpath(repo_path)))
    if not SLUG.match(repo):
        raise LaunchError("--repo '%s' must be 2-41 characters of a-z, 0-9 and '-', starting with a letter or digit." % repo)
    if not autocompact or not CONSULTANT_AUTOCOMPACT[0] <= int(autocompact) <= CONSULTANT_AUTOCOMPACT[1]:
        raise LaunchError('--autocompact must be %d..%d tokens (never above 500k), not %s.'
                          % (CONSULTANT_AUTOCOMPACT + (autocompact,)))
    _check_common(model, effort, None)
    default = notes_path is None
    if default:
        notes_path = consultant_notes_path(host, repo)
    if not (notes_path or '').strip() or re.search(r"[\r\n']", notes_path):
        raise LaunchError('--notes-path must be a file path on one line, without quotes.')
    name = 'consultant-' + repo
    notes = os.path.abspath(notes_path if os.path.isabs(notes_path) else os.path.join(repo_path, notes_path))
    if os.path.isdir(notes):
        raise LaunchError('--notes-path %s is a folder, not a file.' % notes)
    in_repo = os.path.normcase(notes).startswith(os.path.normcase(repo_path.rstrip('\\/') + os.sep))
    if home_worktree and in_repo:
        raise LaunchError("--home-worktree: the notes file %s is in the main checkout %s, which a session started in "
                          "a home worktree cannot write (the guard's write jail); leave out --notes-path (agent "
                          'temp). Nothing was started.' % (notes, repo_path))
    acct = _pick_or(settings, host, account, out)
    A.launch_dir(settings, acct)
    A.check_headroom(settings, acct, host.now(), force, out)
    live = _live(host, name)
    if live:
        if not replace:
            raise LaunchError("A session named '%s' is already running (PID %s): one consultant per repo. Ask it, "
                              "stop it first, or pass --replace for a hand-off." % (name, lookup.pids(live)), out)
        out.append("--replace: a session named '%s' is already running (PID %s). After the new one says ready, "
                   "stop the old one:" % (name, lookup.pids(live)))
        out += ['  ' + stop_cmd(name, pid=p.get('ProcessId')) for p in live]
    digest = os.path.join(repo_path, DIGEST)
    if not os.path.isfile(digest):
        out.append('Warning: no conventions digest at %s; the consultant will say so when it starts.' % digest)
    if in_repo:
        if host.git_ignored(repo_path, notes) is False:
            out.append("Warning: git does not ignore %s; add it to the repo's .gitignore before the consultant's "
                       'first call.' % notes)
    prompt = CONSULTANT_PROMPT % dict(name=name, repo_path=repo_path, notes=notes)
    if checkin:
        prompt += CHECKIN_NOTE % checkin
    old = os.path.join(repo_path, OLD_NOTES)
    copied = _copy_old_notes(old, notes, plan, out) if default and os.path.isfile(old) else False
    if copied is not False and live:
        out.append('Warning: the running %s still writes %s; what it writes after this copy stays there.'
                   % (name, old))
    try:
        out += start(settings, host, repo_path=repo_path, account=acct, name=name, agent='pm-kit:consultant', model=model,
                     effort=effort, autocompact=autocompact, prompt=prompt, whatif=plan, home_worktree=home_worktree,
                     permission_mode=permission_mode, mcp=mcp)
    except Exception:
        if copied:
            try:
                os.remove(notes)
                out.append('Launch failed; removed the copy %s (the old file %s is unchanged).' % (notes, old))
            except OSError as e:
                out.append('Launch failed; could not remove the copy %s (%s); the old file %s is unchanged.'
                           % (notes, e, old))
        raise _with_lines(out)
    out.append('To stop it: %s' % stop_cmd(name))
    return out


def _copy_old_notes(old, notes, plan, out):
    """Copy the old notes file `old` to `notes` when `notes` does not exist: True when copied, None
    when `plan` (it would be), False when `notes` exists (a warning names the old file). The old file
    is only read. The copy is an exclusive create, so a notes file made meanwhile is never overwritten."""
    kept = 'Warning: %s is no longer read; the notes file is %s. The old file is left as it is.' % (old, notes)
    if os.path.exists(notes):
        out.append(kept)
        return False
    if plan:
        out.append('Would copy the old notes file %s to %s; the old file would be left as it is.' % (old, notes))
        return None
    try:
        with open(old, 'rb') as f:
            data = f.read()
        os.makedirs(os.path.dirname(notes), exist_ok=True)
        with open(notes, 'xb') as f:
            f.write(data)
    except FileExistsError:
        out.append(kept)
        return False
    except OSError as e:
        raise LaunchError('could not copy the old notes file %s to %s: %s; nothing was started.' % (old, notes, e), out)
    out.append('Copied the old notes file %s to %s; the old file is left as it is and is no longer read.' % (old, notes))
    return True


def homes(settings, host, repo=None, repo_path=None, remove=None, whatif=False, git=None):
    """The home worktrees of a main checkout (home.list_homes), or remove one (home.remove): `remove`
    is a session name or its home-<name> folder name: the home of the session named `remove` when
    one exists, else, for a name starting home-, the home of the session named by the rest (so a
    session named home-automation keeps its own home). Refused when the folder is not a main
    checkout, the name is empty, or while a session runs whose home it is."""
    if remove is not None and not remove.strip():
        raise LaunchError('--remove needs a session name or a home-<name> folder name. Nothing was removed.')
    if remove is not None and remove.strip().lower().startswith(home.PREFIX) \
            and not remove.strip()[len(home.PREFIX):].strip('-. '):
        raise LaunchError("--remove '%s' names no session: give the session name or home-<name>. Nothing was "
                          'removed.' % remove)
    if bool(repo) == bool(repo_path):
        raise LaunchError('Give --repo <name in launcher.repos> or --repo-path <folder>, one of them.')
    folder = repo_path or settings.repo_path(repo)
    if not os.path.isdir(folder):
        raise LaunchError('No repo at %s' % folder)
    place = host.place(folder)
    if place.kind != gitrepo.MAIN:
        raise LaunchError('%s is not a main checkout (%s); home worktrees belong to a main checkout. Nothing was '
                          'changed.' % (folder, place.detail))
    main = os.path.normpath(place.top)
    git = git or cmd.call
    home.readable('launch.py homes', 'nothing was listed or removed')
    running = {}
    for p in _sessions(host):
        n = lookup.rc_name(p.get('CommandLine'))
        if n:
            running.setdefault(home.canon(home.home_path(main, n)), []).append((n, p))
    if remove is None:
        found = home.list_homes(main, git)
        if not found:
            return ['No home worktrees in %s.' % main]
        out = ['Home worktrees of %s:' % main]
        for h in found:
            dirty = h['dirty']
            state = ('folder missing' if dirty is None else 'clean' if not dirty else
                     '%d uncommitted, untracked or ignored file(s): %s' % (len(dirty), home.shown(dirty)))
            line = '  %s  at %s  %s  %s' % (os.path.basename(h['path']), (h['head'] or '?')[:10],
                                            'locked' if h['locked'] is not None else 'unlocked', state)
            for n, p in running.get(home.canon(h['path']), ()):
                line += '  in use by the running session %s (PID %s)' % (n, p.get('ProcessId'))
            out.append(line)
        return out
    path = home.home_path(main, remove.strip())
    if remove.strip().lower().startswith(home.PREFIX) and home.canon(path) not in home.registered(main, git):
        path = home.home_path(main, remove.strip()[len(home.PREFIX):])
    live = running.get(home.canon(path))
    if live:
        raise LaunchError("a session named '%s' is running (PID %s) in its home worktree %s; stop it first. Nothing "
                          'was removed.' % ("', '".join(sorted({n for n, _ in live})),
                                            ', '.join(str(p.get('ProcessId')) for _, p in live), path))
    return home.remove(main, path, whatif, git)
