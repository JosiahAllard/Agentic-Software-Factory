"""kitlib.hubsite.servesources: where the hub server's parts come from (Sources), and this
machine's, read from its machine config (machine_sources). kitlib.hubsite.serve builds the server
from a Sources; a test hands it one of stand-ins.

  Sources(...)                                  where each part comes from
  machine_sources(home=None, sync=True, jobs=())
                                                this machine's Sources, from its machine config,
                                                with the timed jobs it is handed
  agents_dir(), skills_dirs()                   the kit's agent definitions and skill sources
"""
import json
import os
import threading
import time

from kitlib import hubbacklog, kitroot, pmwatch
from kitlib.config import pm as pmconfig, pmdata
from kitlib.config import user
from kitlib.config.types import ConfigError
from kitlib.hubclient import token as _token

from . import backlog, derived, gitsync, repoweb

STATIC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'web')


class Sources(object):
    """Where the server's parts come from. A part that is None is a view the server does not
    have (or, for `sync`, a server that commits nothing).

      tokens       the credential folder (kitlib.hubclient.token.folder)
      static_dir   the page's folder; a missing one answers 404
      pm_data      kitlib.config.pmdata's {path, branch, remote}, or None
      notices      the machine lock's notice folder
      findings     the maintenance lint's results folder, <pm_data>/maint-lint (one
                   <repo>/result.json each: kitlib.maintlint.result, and its skip marker);
                   the findings view and the lint_runs view (GET findings' runs) read it;
                   None: no findings and no runs
      repos        callable(the store's repos documents) -> [{name, aliases}]
      known_repos  callable() -> the PM's configured repo names, which the store's repo-alias
                   check accepts without a repos/ document; None: none
      usage        callable() -> the lines kitlib.launcher.usage prints
      agents       the folder of agent definitions
      skills       the folders of skill sources, ((folder, kit-relative folder), ...): skills_dirs
      backlog      callable(refresh_s) -> a kitlib.hubsite.backlog.Views (or its like: get, start,
                   stop, days, clock, timer_error; a callable `wait`, when it has one, is
                   wrapped by build(), and its get() is then also called with `stop=`, the
                   timer's event: kitlib.hubsite.serveviews, "Views")
      sync         callable(store_dir, commit_every_s, remote=, branch=, push=) -> a
                   kitlib.hubsite.gitsync.GitSync (or its like: start, stop, sync_once, status)
      access_keys  callable(team) -> the tunnel gate's key source (get(kid)); None:
                   kitlib.hubsite.access.KeyCache, which asks Cloudflare for the team's keys
                   when a token first needs one. Called only when the tunnel listener starts.
                   What it raises turns the tunnel off (TUNNEL_FAILED). A key source may also
                   have ready() (are there keys now: health's `tunnel`; one without it never
                   counts as having them, so health says TUNNEL_BOUND while its tokens are
                   checked all the same), `error` and stop() (called first at the close)
      access_now   callable() -> the Unix time the tunnel gate checks a token's times against;
                   None: time.time
      push         push notifications (not the store's git push): the host's delivery object,
                   deliver(recipient, text) and resolve(recipient) (kitlib.hubsite.push); None:
                   no push notifications
      push_dir     the folder push notifications keep their outbox and undelivered log in (the
                   launcher's state folder); push notifications run only when both are set
      lock         the machine lock's door for the Api's lock routes (kitlib.hubsite.lockdoor
                   LockDoor, or its like: revision, view, stats); None: those routes answer
                   `unavailable`
      jobs         the timed jobs (kitlib.hubsite.jobs): [make(sources) -> jobs.Job or None],
                   one per job, each with its `folder` (serve.code_folders) and `module` (the
                   hubjobs package's makers: hubjobs.machine_sources passes them to
                   machine_sources; a scratch store has none); [] or None: none
      home         the home folder machine_sources read the machine config under (None: the
                   user's), for a job that reads it again
      pending      callable(for_key) -> the pending items for a session key (Api.pending: each
                   with kind, id, from, at). Set by build() once the Api exists, before the
                   jobs are made; None before. Read only: unlike GET pending it sets no handed/seen
                   marks (the routing's own clean-up of marks for items gone is not one).
      handoffs     callable() -> {session key: its newest hand-off record} (api.newest_handoffs).
                   Set by build() as `pending` is; None before. Read only.
      settings     callable() -> {id: document} of the store's settings/ (the owner's crossover
                   mode and coordinator switches, kitlib.hubsite.apisettings). Set by build() as
                   `pending` is; None before. Read only.
      repo_name    callable(repo_id) -> the configured repository name whose origin is repo_id,
                   or None: the Api's own (kitlib.hubsite.serverepos, its remembered remotes and
                   its tie-break on the launcher's keys). Set by build() as `pending` is; None
                   before.
      demo_untriaged  callable() -> [(project, repo_id, untriaged, total, problem)] of the demo
                   artifact store the hub opened (kitlib.demosite.triage.counts), or None when
                   hub.demo.artifacts is off or it could not open: the demo-feedback job's one
                   reach into demosite, which hubjobs never imports. Set by build() as `pending`
                   is; None before.
      run_job      callable(job name) -> one run of that timed job now (jobs.Jobs.run_now). Set by
                   build() once the jobs are made; None before.
      coord_start, coord_starts
                   the restart job's owner starts: callable(key, account) queues one and runs the
                   job (through run_job), callable() -> {queued, last}. Set by that job's make
                   (kitlib.hubjobs.coord_restart "Owner starts"); None without it. build() hands
                   both to the Api (POST and GET coordinators, kitlib.hubsite.apicoords).
    """

    def __init__(self, tokens=None, static_dir=STATIC_DIR, pm_data=None, notices=None, repos=None,
                 usage=None, agents=None, backlog=None, sync=None, access_keys=None,
                 access_now=None, known_repos=None, push=None, push_dir=None, lock=None,
                 findings=None, skills=None, jobs=None, home=None):
        self.jobs = list(jobs or [])
        self.home = home
        self.pending = None
        self.handoffs = None
        self.settings = None
        self.repo_name = None
        self.demo_untriaged = None
        self.run_job = None
        self.coord_start = None
        self.coord_starts = None
        self.findings = findings
        self.lock = lock
        self.push = push
        self.push_dir = push_dir
        self.known_repos = known_repos
        self.tokens = tokens
        self.static_dir = static_dir
        self.pm_data = pm_data
        self.notices = notices
        self.repos = repos
        self.usage = usage
        self.agents = agents
        self.skills = skills
        self.backlog = backlog
        self.sync = sync
        self.access_keys = access_keys
        self.access_now = access_now


TOPLEVEL_MISS_S = 60.0      # seconds a folder git found no top level for is not asked again


def _toplevels(clock=time.monotonic):
    """pmconfig._toplevel with what it finds kept: a callable(folder) -> the basename of its git
    top level, git asked once per folder for the process's life. A miss (no git, not a work
    tree, a timeout) is kept for TOPLEVEL_MISS_S only, so a failed run neither starts git on
    every read nor leaves the name out for good. Called from several threads (requests, the
    backlog timer, waits): a dict get and set each, and two callers that both miss each run git
    once, nothing worse."""
    tops = {}

    def toplevel(folder):
        kept = tops.get(folder)
        if kept is not None and (kept[0] or clock() - kept[1] < TOPLEVEL_MISS_S):
            return kept[0]
        name = pmconfig._toplevel(folder)
        tops[folder] = (name, clock())
        return name
    return toplevel


LAUNCHER_TTL_S = 60.0       # the longest a kept read of launcher.repos answers (_LauncherRepos)
LAUNCHER_MISS_TTL_S = 5.0   # the longest a kept failure to read it answers


class _LauncherRepos(object):
    """callable() -> {name: folder}, the machine config's launcher.repos under `home` (None: the
    user's), kept the way serverepos._RemoteIds keeps a remote: a kept read answers while the
    stat (mtime, size) of both files lsettings.load reads (kitlib.config.user.key_file, local.json,
    and readable_file, config.json) is the one it was read under, and it is younger than
    LAUNCHER_TTL_S, or LAUNCHER_MISS_TTL_S for a read that failed. So an entry the owner or an
    onboard approval (kitlib.hubsite.onboard) adds counts on the next read, with no hub restart;
    a rewrite the stat misses (same size, same mtime tick) within the TTL; and a config briefly
    unreadable drops the launcher-only repos for a few seconds only. {} when launcher is unset or
    the config cannot be read (ConfigError, OSError): the repo list is then what pm_start names.
    `clock` gives monotonic seconds (tests). A lock guards the kept answer; the read runs outside
    it, so two callers that miss at once both read and the later answer is kept."""

    def __init__(self, home=None, clock=time.monotonic, ttl_s=LAUNCHER_TTL_S,
                 miss_ttl_s=LAUNCHER_MISS_TTL_S):
        self._home = home
        self._clock = clock
        self._ttl_s = ttl_s
        self._miss_ttl_s = miss_ttl_s
        self._got = None            # (stat key, clock when read, read ok, {name: folder})
        self._lock = threading.Lock()

    def _stat(self):
        key = []
        for find in (lambda: user.key_file(self._home, 'launcher'),
                     lambda: user.readable_file(self._home)):
            try:
                path = find()
                st = os.stat(path)
                key.append((path, st.st_mtime_ns, st.st_size))
            except (ConfigError, OSError, TypeError, ValueError):
                key.append(None)
        return tuple(key)

    def __call__(self):
        from kitlib.launcher import settings as lsettings
        key, now = self._stat(), self._clock()
        with self._lock:
            got = self._got
        if got is not None and got[0] == key and now - got[1] < (
                self._ttl_s if got[2] else self._miss_ttl_s):
            return got[3]
        try:
            repos, ok = lsettings.load(self._home).repos, True
        except (ConfigError, OSError):
            repos, ok = {}, False
        with self._lock:
            self._got = (key, now, ok, repos)
        return repos


def _with_launcher(cfg, launcher):
    """The pm_start config `cfg` with launcher.repos merged in (`launcher`, a _LauncherRepos, or
    None for `cfg` as it is): its names join "repos" and its folders fill "repo_paths", where an
    entry of cfg's own repo_paths still wins. A "repos" or "repo_paths" that is not a list or an
    object is left as it is, for its reader to refuse."""
    got = launcher() if launcher is not None else None
    if not got:
        return cfg
    out = dict(cfg)
    own = cfg.get('repos')
    if own is None or isinstance(own, list):
        out['repos'] = list(own or []) + sorted(n for n in got if isinstance(n, str) and n)
    paths = cfg.get('repo_paths')
    if paths is None or isinstance(paths, dict):
        out['repo_paths'] = dict(got)
        out['repo_paths'].update(paths or {})
    return out


def _repo_pairs(cfg, toplevel=None, launcher=None):
    """A callable giving backlog.Views its (name, root) pairs from the pm_start config `cfg`
    with launcher.repos merged in (_with_launcher; `launcher` a _LauncherRepos, None for none),
    each root as kitlib.hubbacklog.repo_root finds it. The PM repository's root is asked of git
    once, and so is each folder pmconfig.known_repos names a repository by (`toplevel`, a
    _toplevels(); default a new one); sessions_file and launcher.repos are read on each call."""
    found = []
    toplevel = toplevel or _toplevels()

    def pairs():
        if not found:
            top = hubbacklog.git(os.path.dirname(os.path.abspath(cfg['sessions_file'])),
                                 'rev-parse', '--show-toplevel')
            found.append(top.decode('utf-8').strip())
        merged = _with_launcher(cfg, launcher)
        return backlog.repo_list(pmconfig.known_repos(merged, toplevel=toplevel), found[0],
                                 merged.get('repo_paths'))
    return pairs


def agents_dir(environ=None):
    """The rendered agents folder of the host this server runs for (PM_KIT_HOST, else the
    registry's default: kitlib.host.registry.selected): <kit>/<its shell>/agents. None when
    hosts.json cannot name one, so the agents view is simply not there."""
    from kitlib.host import registry
    try:
        shell = registry.host(registry.selected(environ)).shell
    except registry.RegistryError:
        return None
    return os.path.join(kitroot.root(), os.path.normpath(shell), 'agents')


def skills_dirs():
    """The kit's skill sources, ((folder, kit-relative folder), ...): kitlib.content.skill_folders
    of the kit (content/skills, then each content/packs/<pack>/skills), never a host's rendered copy."""
    from kitlib import content as kcontent
    root = kitroot.root()
    return tuple((os.path.join(root, *rel.split('/')), rel) for rel, _pack in kcontent.skill_folders(root))


def _configured_repos(cfg, toplevel=None, launcher=None):
    """A callable giving pmconfig.known_repos of the pm_start config `cfg` with launcher.repos
    merged in (_with_launcher), the store's repo-alias check's names. As in _repo_pairs, git is
    asked once: each folder's git top level (the PM's repository and the kit's, two git runs) is
    kept (`toplevel`, a _toplevels(); default a new one), while sessions_file and launcher.repos
    are read on each call, so
    a new coordinator's repository counts at once, as on the repo menu (derived.repos). () when
    the names cannot be read, since a store write must never fail on them: KeyError no
    sessions_file, ValueError bad "repos" or bad JSON, OSError an unreadable sessions file,
    AttributeError a sessions file whose JSON is not an object, TypeError a sessions_file that is
    not a path. No git is not an error: pmconfig._toplevel gives None and the name is left out.
    Anything else is a bug in this code and is left to raise."""
    toplevel = toplevel or _toplevels()

    def names():
        try:
            return list(pmconfig.known_repos(_with_launcher(cfg, launcher),
                                             toplevel=toplevel)) + sorted(
                {k for ks in _session_aliases(cfg).values() for k in ks}, key=str.lower)
        except (KeyError, ValueError, OSError, AttributeError, TypeError):
            return ()
    names.session_keys = lambda: _session_aliases(cfg)     # api._schedule_repo maps keys to repos
    return names


def _session_aliases(cfg):
    """{repo: [hub keys]} from the sessions file of `cfg`: each session's key (what the hub's
    repo tags use, such as `kit` for the kit's repository) is an alias of that session's "repo".
    {} when the file cannot be read, is not an object or names no repo, so the hub falls back to
    the repo names alone."""
    try:
        sessions = json.loads(pmconfig._read(cfg['sessions_file']))
        out = {}
        for key, e in sessions.items():
            if (isinstance(e, dict) and isinstance(e.get('repo'), str) and e['repo']
                    and isinstance(key, str) and key and key.lower() != e['repo'].lower()):
                out.setdefault(e['repo'], []).append(key)
        return out
    except (KeyError, ValueError, OSError, AttributeError, TypeError):
        return {}


def _repos_with_session_keys(cfg, stored, toplevel, launcher=None):
    """derived.repos of `cfg` with launcher.repos merged in (_with_launcher), each repository's
    session keys added to its aliases."""
    found = derived.repos(_with_launcher(cfg, launcher), stored, toplevel=toplevel)
    keys = {r.lower(): ks for r, ks in _session_aliases(cfg).items()}
    for r in found:
        r['aliases'] = r['aliases'] + [k for k in keys.get(r['name'].lower(), ())
                                       if k not in r['aliases']]
    return found


def machine_sources(home=None, sync=True, jobs=()):
    """This machine's Sources, read from the machine config under `home` (default the user's).
    It writes nothing and starts no git. sync=False: no git sync and none of `jobs` (a scratch
    store). `jobs`: the timed jobs' makers (Sources.jobs), handed by the caller. The lock
    door reads the machine lock (its own fixed folder, not `home`) on its first call, never
    here. ConfigError when the machine config cannot be used."""
    path = user.readable_file(home)
    cfg = pmconfig.load_config(path)
    try:
        pm = pmdata.machine_settings(home)
    except pmdata.PmDataError as e:
        raise ConfigError(str(e))
    src = Sources(tokens=_token.folder(home), pm_data=pm,
                  notices=pmwatch.configured_notice_dir(path),
                  agents=agents_dir(), skills=skills_dirs(),
                  sync=gitsync.GitSync if sync else None, home=home)
    # The timed jobs, as handed (no line here per job). `sync` is false only for a scratch store
    # (tools/hub.py serve --store), which runs no machine job.
    if sync:
        src.jobs.extend(jobs)
    if pm and pm.get('path'):
        from kitlib.maintlint import result as lint_result
        src.findings = os.path.join(pm['path'], lint_result.FOLDER)
    from . import lockdoor          # here: only the machine's server reads the machine lock
    src.lock = lockdoor.LockDoor()
    if pmwatch.launcher_configured(home):
        def report():
            from kitlib.launcher import settings as launcher_settings   # here: only this needs it
            from kitlib.launcher import usage as launcher_usage
            return launcher_usage.report(launcher_settings.load(home))
        src.usage = report
    if cfg and cfg.get('sessions_file'):
        tops = _toplevels()         # one memo: the repo menu, the alias check, the backlog
        launcher = _LauncherRepos(home)     # one kept read of launcher.repos for all three
        webs = repoweb.Webs(_repo_pairs(cfg, tops, launcher))   # each repo's web address
        src.repos = lambda stored: webs.annotate(
            _repos_with_session_keys(cfg, stored, tops, launcher))
        src.known_repos = _configured_repos(cfg, tops, launcher)
        src.backlog = lambda refresh_s: backlog.Views(_repo_pairs(cfg, tops, launcher), refresh_s)
    return src
