"""A fake machine for the guard's rule tests: real folders in a temp dir (so .kit.json loads
through kitlib.config), a fake git that answers classify, refs and gate-OK reads from tables,
and PreToolUse payloads shaped as Claude Code sends them. Nothing here touches a real
repository, the real lock store or the real machine config."""
import json
import os
import shutil
import tempfile
from unittest import mock

from kitlib.backlog import opener
from kitlib.config import user
from kitlib.git import repo
from kitlib.guard import context

SHA_HEAD = '1' * 40
SHA_WT = '2' * 40
SHA_REMOTE_MAIN = '3' * 40
SHA_GATED = '4' * 40
APPROVER = 'a' * 17                     # the analyst World.approve's record names (`design_by`)
_APPROVED = set()                       # (_key(git dir), branch) of every World.approve
_REAL = opener.branch_designs           # as imported, before _designs takes its place


def fwd(p):
    return p.replace('\\', '/')


def _key(path):
    return os.path.normcase(os.path.realpath(os.path.abspath(path)))


def _designs(root, branch):
    """opener.branch_designs, once World.approve has run: a worktree `root` of this layout
    (<main>/.claude/worktrees/<name>) whose git dir and `branch` were approved holds one pulled
    record approved by APPROVER and still current; any other `root` gets the real answer. The
    approved git dirs are temp folders, so no real checkout is ever answered here."""
    main = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(root))))
    if (_key(os.path.join(main, '.git', 'worktrees', os.path.basename(root))), branch) in _APPROVED:
        return [('EX-WORLD-DESIGN', False, APPROVER, True)], None
    return _REAL(root, branch)


def short_name(path):
    """The 8.3 short spelling of the existing `path` (GetShortPathNameW), or None when its volume
    gives none (the long name back)."""
    try:
        import ctypes
        buf = ctypes.create_unicode_buffer(1024)
        n = ctypes.WinDLL('kernel32').GetShortPathNameW(path, buf, len(buf))
    except (ImportError, OSError, AttributeError):
        return None
    short = buf.value if 0 < n < len(buf) else ''
    return short if short and os.path.normcase(short) != os.path.normcase(path) else None


def short_name_root():
    """A temp folder on a volume that gives 8.3 short names (tempfile's folder, then
    %LOCALAPPDATA%\\Temp), for World(root=...); None when neither does."""
    for root in (tempfile.gettempdir(), os.path.join(os.environ.get('LOCALAPPDATA', ''), 'Temp')):
        if not os.path.isdir(root):
            continue
        probe = tempfile.mkdtemp(prefix='kit-guard-probe-', dir=root)
        try:
            if short_name(probe):
                return root
        finally:
            shutil.rmtree(probe, ignore_errors=True)
    return None


class FakeGit(object):
    def __init__(self, world):
        self.w = world
        self.clean = {}                       # path -> bool
        self.ancestors = set()                # (sha, branch)

    def where(self, cwd):
        return 'wt' if cwd and os.path.normcase(os.path.abspath(cwd)).startswith(os.path.normcase(self.w.wt)) else 'main'

    def resolve(self, rev, cwd, peel='commit'):
        table = {'main': {'HEAD': SHA_HEAD, 'main': SHA_HEAD, 'refs/heads/main': SHA_HEAD, 'kit/wt': SHA_WT,
                          'gated': SHA_GATED},
                 'wt': {'HEAD': SHA_WT, 'main': SHA_HEAD, 'kit/wt': SHA_WT, 'gated': SHA_GATED}}
        sha = table[self.where(cwd)].get(rev)
        return (sha, None) if sha else (None, '%s does not name a commit' % rev)

    def current_branch(self, cwd):
        return ('kit/wt' if self.where(cwd) == 'wt' else 'main'), None

    def remote_tip(self, remote, name, cwd):
        return (SHA_REMOTE_MAIN, None) if name == 'main' else (None, 'no such ref')

    def is_ancestor(self, a, b, cwd):
        return (a, b) in self.ancestors, None

    def is_clean(self, cwd):
        return self.clean.get(os.path.normcase(os.path.abspath(cwd)), False), None


class World(object):
    """base/repo is a main checkout (push_block on), base/repo/.claude/worktrees/wt its linked
    worktree, base/pmdata another linked worktree of it (the PM data worktree when the machine
    config or a kit-pm-data.json record says so; its own .kit.json names repo "data"),
    base/plain no checkout, base/unknown a place git cannot tell about. base/kit (kit_dir) stands
    for the kit checkout the guard runs from (Ctx.kit): the folder its advised lock tool is under.
    base/pmrepo (pm_repo) holds the machine config user_config writes, in its .pm-kit folder
    (config_dir), as the PM repository's two files. `root` is the folder base is made in
    (tempfile's own by default; short_name_root for a volume with 8.3 names)."""

    def __init__(self, kit=None, root=None):
        self.base = tempfile.mkdtemp(prefix='kit-guard-', dir=root)
        self.main = os.path.join(self.base, 'repo')
        self.wt = os.path.join(self.main, '.claude', 'worktrees', 'wt')
        self.data = os.path.join(self.base, 'pmdata')
        self.data_git_dir = os.path.join(self.main, '.git', 'worktrees', 'pmdata')
        self.plain = os.path.join(self.base, 'plain')
        self.unknown = os.path.join(self.base, 'unknown')
        self.home = os.path.join(self.base, 'home')
        self.pm_repo = os.path.join(self.base, 'pmrepo')
        self.config_dir = os.path.join(self.pm_repo, user.DIR_NAME)
        self.config_file = os.path.join(self.config_dir, user.FILE_NAME)
        self.local_file = os.path.join(self.config_dir, user.LOCAL_FILE_NAME)
        self.location = None                  # the Location user_config hands every ctx()
        self.temp = os.path.join(self.base, 'tmp')
        self.kit_dir = os.path.join(self.base, 'kit')
        for d in (self.wt, self.data, self.plain, self.unknown, self.home, self.temp, self.kit_dir):
            os.makedirs(d)
        with open(os.path.join(self.main, '.kit.json'), 'w', encoding='utf-8') as f:
            json.dump(kit if kit is not None else {'repo': {'name': 'demo', 'push_block': True}}, f)
        with open(os.path.join(self.data, '.kit.json'), 'w', encoding='utf-8') as f:
            json.dump({'repo': {'name': 'data', 'main_branch': 'pmdata'}}, f)
        self.ledger = os.path.join(self.base, 'pm', 'rulings', 'LEDGER.md')
        self.approve_wt = True                # the first ctx() records wt's design approval (approve)
        self.git = FakeGit(self)
        self.records = {SHA_GATED}
        self.held = False
        self.environ = {}

    def cleanup(self):
        shutil.rmtree(self.base, True)

    @staticmethod
    def approve(git_dir, branch):
        """The design approval of `branch` in the linked worktree git dir `git_dir`
        (<main>/.git/worktrees/<name>, its worktree <main>/.claude/worktrees/<name>): from now on
        kitlib.backlog.opener.branch_designs answers that worktree and branch with one pulled record
        whose `## Design` is the one approved (design_first reads only that; _designs). The reviewer
        id differs from world.event's agent id, which design_first would refuse as its own reviewer.
        ctx() records wt's once, not __init__, so a subclass's own `git init` and `git worktree add`
        find no git dir there before them."""
        os.makedirs(git_dir, exist_ok=True)
        if not os.path.exists(os.path.join(git_dir, 'commondir')):     # as git makes a linked worktree's
            with open(os.path.join(git_dir, 'commondir'), 'w', encoding='utf-8') as f:
                f.write('../..\n')
        _APPROVED.add((_key(git_dir), branch))
        opener.branch_designs = _designs

    def stub_main_checkout(self, case):
        """The mock standing in for kitlib.git.repo.main_checkout_toplevel in `case`, answering this
        layout's main: the layout is folders with no git behind it, so git cannot be asked. Undone
        at the case's cleanup."""
        patch = mock.patch('kitlib.git.repo.main_checkout_toplevel', return_value=self.main)
        stub = patch.start()
        case.addCleanup(patch.stop)
        return stub

    def user_config(self, data):
        """The machine config `data` as the PM repository's files (kitlib.config.user.locate's
        OK): kitlib.config.user LOCAL_KEYS in local.json (written only when it holds one), every
        other key but pm_data in config.json. pm_data is the Location's derived one, taken from
        `data` as given (none when it has none), so a test still pins how the guard takes a value
        that fails kitlib.config.pmdata.check_settings. Every ctx() after it reads this Location."""
        data = dict(data)
        pm_data = data.pop('pm_data', None)
        local = {k: v for k, v in data.items() if k in user.LOCAL_KEYS}
        policy = {k: v for k, v in data.items() if k not in user.LOCAL_KEYS}
        os.makedirs(self.config_dir, exist_ok=True)
        with open(self.config_file, 'w', encoding='utf-8') as f:
            json.dump(policy, f)
        if local:
            with open(self.local_file, 'w', encoding='utf-8') as f:
                json.dump(local, f)
        elif os.path.exists(self.local_file):
            os.remove(self.local_file)
        self.location = user.Location(user.OK, self.config_file, self.local_file, self.config_dir,
                                      self.pm_repo, pm_data, None, None, self.home, self.config_file)

    def classify(self, path):
        p = os.path.normcase(os.path.abspath(path))
        nc = os.path.normcase
        if p.startswith(nc(self.wt)):
            return repo.Place(repo.LINKED, self.wt, '', os.path.join(self.main, '.git', 'worktrees', 'wt'),
                              os.path.join(self.main, '.git'))
        if p.startswith(nc(self.data)):
            return repo.Place(repo.LINKED, self.data, '', self.data_git_dir, os.path.join(self.main, '.git'))
        if p.startswith(nc(self.main)):
            git = os.path.join(self.main, '.git')
            return repo.Place(repo.MAIN, self.main, '', git, git)
        if p.startswith(nc(self.unknown)):
            return repo.Place(repo.UNKNOWN, None, 'git did not answer: timed out', None, None)
        return repo.Place(repo.NONE, None, 'not a git repository', None, None)

    def gate_ok(self, root, sha):
        return ({'commit': sha}, None) if sha in self.records else (None, 'no gate-OK record for %s' % sha)

    def ctx(self, **kw):
        if self.approve_wt:
            self.approve_wt = False
            self.approve(os.path.join(self.main, '.git', 'worktrees', 'wt'), 'kit/wt')
        args = dict(environ=self.environ, home=self.home, classify=self.classify, gate_ok=self.gate_ok,
                    git=self.git, lock_held=lambda: (self.held, None if self.held else 'MACHINE_LOCK_RUN is not set'),
                    tempdir=self.temp, kit=self.kit_dir)
        if self.location is not None:
            args['location'] = lambda: self.location
        args.update(kw)
        return context.Ctx(**args)


_UNPLACED_DENY = []


def deny_unplaced():
    """Hold the rule unplaced at deny (as the owner's machine config can) until allow_unplaced():
    a module of tests that pin which writes the guard cannot place calls it from setUpModule, so
    each case still asserts the refusal itself. Its default, warn, is pinned in test_cheap.py."""
    from unittest import mock
    from kitlib.guard import modes, rules
    p = mock.patch.dict(modes.DEFAULTS, {rules.UNPLACED: modes.DENY})
    p.start()
    _UNPLACED_DENY.append(p)


def deny_softened():
    """Hold every rule the kit's modes soften (modes.DEFAULTS: unplaced, and the rules dropped as
    blocks) at deny, until allow_unplaced(): for a module of tests that pin those rules' refusals
    from before the cheap guard. Their defaults are pinned in test_cheap.py."""
    from unittest import mock
    from kitlib.guard import modes
    p = mock.patch.dict(modes.DEFAULTS, dict.fromkeys(list(modes.DEFAULTS), modes.DENY))
    p.start()
    _UNPLACED_DENY.append(p)


def allow_unplaced():
    """Undo deny_unplaced() or deny_softened() (tearDownModule)."""
    _UNPLACED_DENY.pop().stop()


# test_prefix_parity.py sets this to a function that renames every subagent's agent_type, so the
# tests it names run again with the plugin-prefixed names; None leaves agent_type as given.
AGENT_TYPE = None


def event(tool, tool_input, cwd, sub=False, agent_type='senior-worker'):
    """A PreToolUse payload as Claude Code sends it; a subagent's carries agent_id and agent_type."""
    ev = {'session_id': '8f5c9cf4-0000-4000-8000-000000000000',
          'transcript_path': 'C:/u/x/.claude/projects/p/8f5c9cf4.jsonl',
          'cwd': cwd, 'permission_mode': 'default', 'hook_event_name': 'PreToolUse',
          'tool_name': tool, 'tool_input': tool_input}
    if sub:
        ev['agent_id'] = 'a0335183081908f5a'
        ev['agent_type'] = AGENT_TYPE(agent_type) if AGENT_TYPE else agent_type
    return ev


def bash(command, cwd, sub=False):
    return event('Bash', {'command': command, 'description': 'test'}, cwd, sub)


def ps(command, cwd, sub=False):
    return event('PowerShell', {'command': command, 'description': 'test'}, cwd, sub)
