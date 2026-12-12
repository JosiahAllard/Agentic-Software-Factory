"""Mark roots and the home config folders (docs/guard-jail-roles.md "Write jail"; docs/kit-json.md "Moving the
machine config folder"): no mark root may be on, over or in the home config folder, though the
machine config is read from the PM repository (kitlib.config.user.locate's OK). A file in it is
the source of the owner's move (kitlib.config.user.MOVE_DOC) and turns a machine without a pointer UNMOVED, so a session
must not write one. The same holds for a root of every other kind: the session's own root, a data
root and a temp root. A config still in the home folder (UNMOVED) gives no mark roots at all."""
import json
import os

from kitlib.config import user
from .claudehost import decide

from .test_jail import COORDINATOR, Base
from .world import event


class MarkRootsHomeFolder(Base):

    def setUp(self):
        Base.setUp(self)
        self.new_dir = os.path.join(self.w.home, user.DIR_NAME)

    def config(self, roots):
        """The PM repository's config (World.user_config) with `roots` for the mark coordinator."""
        self.w.user_config({'guard_mark_roots': {'coordinator': roots}})

    def test_a_root_on_the_new_home_folder_cannot_write_there(self):
        for path in ('~/' + user.DIR_NAME, self.new_dir, '~/%s/sub' % user.DIR_NAME):
            with self.subTest(path):
                self.config([{'path': path, 'mode': 'open'}])
                self.jailed(self.write(os.path.join(self.new_dir, user.FILE_NAME), env=COORDINATOR, sub=False))
                self.jailed(self.write(os.path.join(self.new_dir, 'sub', 'x.json'), env=COORDINATOR, sub=False))

    def test_a_sibling_of_the_folder_is_still_a_root(self):
        self.config([{'path': '~/%s-notes' % user.DIR_NAME, 'mode': 'open'}])
        self.allowed(self.write(os.path.join(self.w.home, user.DIR_NAME + '-notes', 'x.md'), env=COORDINATOR, sub=False))

    def test_a_config_still_in_the_home_folder_gives_no_mark_roots(self):
        notes = os.path.join(self.w.home, 'notes')
        os.makedirs(self.new_dir, exist_ok=True)
        with open(os.path.join(self.new_dir, user.FILE_NAME), 'w', encoding='utf-8') as f:
            json.dump({'guard_mark_roots': {'coordinator': [{'path': notes, 'mode': 'open'}]}}, f)
        self.assertEqual(user.locate(self.w.home).state, user.UNMOVED)
        self.jailed(self.write(os.path.join(notes, 'x.md'), env=COORDINATOR, sub=False))


class GroupMemberHoldingTheConfigFolder(Base):
    """A guard_repo_groups path that is a main checkout holding the home config folder counts for
    nothing (jail.member, touches_config): no session reaches it, so none writes the machine config."""

    def test_a_listed_checkout_over_the_config_folder_opens_nothing(self):
        from kitlib.git import repo
        from kitlib.guard import jail
        new_dir = os.path.join(self.w.home, user.DIR_NAME)
        os.makedirs(new_dir)
        world = self.w.classify
        git = os.path.join(self.w.home, '.git')
        home = os.path.normcase(self.w.home)
        self.w.classify = lambda p: (repo.Place(repo.MAIN, self.w.home, '', git, git)
                                     if os.path.normcase(os.path.abspath(p)).startswith(home) else world(p))
        self.w.user_config({'guard_repo_groups': {'g': [self.w.main, self.w.home]}})
        self.assertEqual(jail.group_tops(self.w.ctx(environ={}), self.w.wt), [])
        self.jailed(self.write(os.path.join(new_dir, user.FILE_NAME), env=COORDINATOR, sub=False), 'machine-config')
        self.jailed(self.write(os.path.join(self.w.home, 'notes.txt'), env=COORDINATOR, sub=False))


class OwnRootNotAConfigFolder(Base):
    """A session run outside git in the home config folder (or in one inside or over it) has
    no own root there: it cannot write config.json there, the move's source, while the machine
    config (with the ledger the guard protects) is read from the PM repository."""

    def setUp(self):
        Base.setUp(self)
        self.new_dir = os.path.join(self.w.home, user.DIR_NAME)
        os.makedirs(os.path.join(self.new_dir, 'sub'))
        with open(os.path.join(self.new_dir, user.FILE_NAME), 'w', encoding='utf-8') as f:
            json.dump({'ledger_path': os.path.join(self.w.base, 'ledger.md')}, f)
        self.assertEqual(user.home_location(self.w.home).state, user.NEW)
        self.w.user_config({'ledger_path': os.path.join(self.w.base, 'ledger.md')})

    def each_session(self):
        return (('marked', dict(env=COORDINATOR, sub=False)), ('subagent', dict(sub=True)))

    def test_a_session_in_the_new_folder_cannot_write_its_config_file(self):
        for cwd in (self.new_dir, os.path.join(self.new_dir, 'sub')):
            for who, kw in self.each_session():
                with self.subTest(cwd=cwd, who=who):
                    self.jailed(self.write(os.path.join(self.new_dir, user.FILE_NAME), cwd=cwd, **kw))
                    with open(os.path.join(self.new_dir, user.FILE_NAME), encoding='utf-8') as f:
                        self.assertIn('ledger_path', f.read())

    def test_a_session_over_the_home_folder_has_no_own_root(self):
        # base holds home, so a root there would hold the config folder
        for who, kw in self.each_session():
            with self.subTest(who):
                self.jailed(self.write(os.path.join(self.new_dir, user.FILE_NAME), cwd=self.w.base, **kw))

    def test_a_plain_folder_beside_them_is_still_its_own_root(self):
        notes = os.path.join(self.w.home, user.DIR_NAME + '-notes')
        os.makedirs(notes)
        self.allowed(self.write(os.path.join(notes, 'x.md'), cwd=notes, env=COORDINATOR, sub=False))


class NoRootOfAnyKindOnAConfigFolder(Base):
    """A data root or a temp root on, over or inside the config folder is dropped as an own or
    mark root is (jail.roots): a .kit.json guard.data_roots entry, or TMP, AGENT_TEMP or the system
    temp folder, at the home folder or above would otherwise let a jailed session write
    config.json. A read-only data root there is kept: it only denies."""

    def setUp(self):
        Base.setUp(self)
        self.new_dir = os.path.join(self.w.home, user.DIR_NAME)
        os.makedirs(os.path.join(self.new_dir, 'sub'))

    def targets(self):
        return [os.path.join(d, user.FILE_NAME) for d in (self.new_dir,)]

    def data_root(self, path, mode):
        self.w.kit({'repo': {'name': 'demo', 'push_block': True},
                    'guard': {'data_roots': [{'path': path, 'mode': mode}]}})

    def each_session(self, env=None):
        env = env or {}
        return (('marked', dict(env=dict(COORDINATOR, **env), sub=False)), ('subagent', dict(env=env, sub=True)))

    def test_a_data_root_on_or_over_the_home_folder_cannot_write_a_config_file(self):
        for path in (self.w.home, self.w.base, self.new_dir, os.path.join(self.new_dir, 'sub')):
            for mode in ('open', 'add-only'):
                self.data_root(path, mode)
                for who, kw in self.each_session():
                    for target in self.targets():
                        with self.subTest(path=path, mode=mode, who=who, target=target):
                            self.jailed(self.write(target, **kw))

    def test_a_temp_root_on_or_over_the_home_folder_cannot_write_a_config_file(self):
        for var in ('TMP', 'AGENT_TEMP'):
            for path in (self.w.home, self.w.base, self.new_dir):
                for who, kw in self.each_session({var: path}):
                    for target in self.targets():
                        with self.subTest(var=var, path=path, who=who, target=target):
                            self.jailed(self.write(target, **kw))

    def test_a_system_temp_folder_over_the_home_folder_cannot_write_a_config_file(self):
        for temp in (self.w.home, self.w.base):
            for target in self.targets():
                with self.subTest(temp=temp, target=target):
                    ev = event('Write', {'file_path': target, 'content': 'x'}, self.w.wt, True)
                    self.jailed(decide(ev, self.w.ctx(environ={}, tempdir=temp)))

    def test_a_data_or_temp_root_beside_the_config_folders_still_works(self):
        notes = os.path.join(self.w.home, user.DIR_NAME + '-notes')
        agents = os.path.join(self.w.home, 'agenttemp')
        for d in (notes, agents):
            os.makedirs(d)
        self.data_root(notes, 'open')
        for who, kw in self.each_session({'AGENT_TEMP': agents}):
            with self.subTest(who):
                self.allowed(self.write(os.path.join(notes, 'x.md'), **kw))
                self.allowed(self.write(os.path.join(agents, 'x.txt'), **kw))

    def test_a_read_only_data_root_over_the_home_folder_still_denies(self):
        agents = os.path.join(self.w.home, 'agenttemp')
        os.makedirs(agents)
        self.data_root(self.w.home, 'read-only')
        for who, kw in self.each_session({'AGENT_TEMP': agents}):
            with self.subTest(who):
                d = self.jailed(self.write(os.path.join(agents, 'x.txt'), **kw))
                self.assertIn('read-only', d.reason)
                self.jailed(self.write(self.targets()[0], **kw))

    def test_a_read_only_mark_root_over_the_home_folder_still_denies(self):
        agents = os.path.join(self.w.home, 'agenttemp')
        os.makedirs(agents)
        self.w.user_config({'guard_mark_roots': {'coordinator': [{'path': self.w.home, 'mode': 'read-only'}]}})
        env = dict(COORDINATOR, AGENT_TEMP=agents)
        d = self.jailed(self.write(os.path.join(agents, 'x.txt'), env=env, sub=False))
        self.assertIn('read-only', d.reason)
        self.allowed(self.write(os.path.join(agents, 'x.txt'), env={'AGENT_TEMP': agents}))
