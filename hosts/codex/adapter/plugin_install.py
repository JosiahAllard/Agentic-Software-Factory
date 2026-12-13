"""hosts.codex.adapter.plugin_install: Codex's install of the pm-kit plugin from the plugin export
(docs/plugin-source.md "Codex"). plugin_copy.Step runs it when config.toml names the marketplace
`pm-kit`; kitlib.pluginsource never names this host.

  read_config(home)                config.toml of the Codex home as a dict (Missing, Refused)
  export_source(config)            the [marketplaces.pm-kit] local source folder, or None
  cache_versions(home)             the version folders of <home>\\plugins\\cache\\pm-kit\\pm-kit
  in_use(home)                     the <sha12>s those versions' export markers name (prune keeps them)
  manifest_version(folder)         the version <folder>\\.codex-plugin\\plugin.json gives, or None
  hooks_current(export, home, config)
                                   whether Codex holds the export's pm-kit-hooks plugin, byte for byte
  marketplace(export, out, apply)  <root>\\.agents\\plugins\\marketplace.json names the export folder
                                   (pm-kit) and its hosts\\codex\\shell\\hooks-plugin (pm-kit-hooks):
                                   Codex's marketplace (`codex plugin marketplace add <root>` reads it)
  install(export, home, config, out, apply, environ, run, running)
                                   the dry run names `codex plugin add pm-kit@pm-kit`; apply runs it
                                   when the cache does not hold the export's version, then
                                   `codex plugin add pm-kit-hooks@pm-kit` when hooks_current is False;
                                   deferred (DEFERRED, the export root's codex pending flag) while
                                   Codex runs or an add is denied (os error 5); an apply clears the
                                   flag first, so only a deferral in this run leaves it. True when
                                   pm-kit is current or added in this run (a dry run: past the
                                   refusals), whatever the pm-kit-hooks add did
  install_agents(export, home, out, apply)
                                   the export's kit-<role>.toml roles into <home>\\agents, the folder
                                   Codex loads custom agents from (a plugin cannot carry them)
  clear_deferral(export, out)      clear the export root's codex pending flag (plugin_copy.Step, on apply)
  codex_running()                  whether a process named codex.exe (Windows) or codex (Linux) runs
  switch_lines(home, root)         the owner's hand steps from the hand-made pm-kit-local copy to the export

Codex runs a plugin only from its cache: `codex plugin add` copies the folder the marketplace names
(the export folder of <root>\\.agents\\plugins\\marketplace.json) into
<CODEX_HOME>\\plugins\\cache\\pm-kit\\<plugin>\\<version> and removes the version it held before.
It does not copy again on its own when the marketplace names a newer folder, so this runs it.
The kit's hooks are the second plugin, pm-kit-hooks, whose bytes never change with the kit:
Codex's hook trust covers every byte of a plugin's folder, so the owner trusts its hooks once
(docs/plugin-source.md "Codex hooks plugin"). Nothing here writes hook trust.
Nothing here writes config.toml or the cache itself: Codex does, in that one command. A codex.exe
that cannot be found (PM_KIT_CODEX_EXE, else PATH, else the desktop app's own: sessions.native_codex)
is a line naming the command to run by hand. Every problem is a line, never an exit code.
A running Codex holds its cache, and `codex plugin add` then fails with os error 5: so while
codex_running() says so, or when an add fails that way (a name check can miss the desktop app),
no add runs, the line is DEFERRED (or, for os error 5, a deferral line that keeps the tail of what
Codex said, since something else, antivirus or a cache ACL, can deny it too) and the export root's
pending flag (kitlib.pluginsource.state set_pending, label `codex`) holds that line; the hub's plugin job
retries the refresh while it is set, and the session start names it. Every apply clears the flag
before it decides (plugin_copy.Step, and install itself), so any ending but a deferral in this run
(current, installed, a FAILED line, a refusal, no Codex set up) leaves none; a marked session's
skip leaves it as it is, since that run decides nothing.
The agent roles (install_agents) follow pm-kit: plugin_copy.Step runs it only when install returns
True. A role file is the kit's when its first line is the renderer's generated-file line
(content.banner of content.role_source); others are never written or removed. On Windows, a
PermissionError from os.replace or os.remove of a role file (Codex or a scanner holding it) is a
deferral, which sets the pending flag: the hub's retry of the flag is the wait (the module map
gives hosts no edge to kitlib.fs and its waiting replace); every other OSError,
and any on Linux, is a FAILED line and sets none, since the hub retries a pending flag for ever.
"""
import json
import os
import re
import subprocess
import tomllib

MARKET = 'pm-kit'                    # the export's marketplace (kitlib.host.registry.PLUGIN_NAME)
PLUGIN = 'pm-kit'
KEY = PLUGIN + '@' + MARKET
OLD_MARKET = 'pm-kit-local'          # the old hand-made copy: switch steps only, never written
OLD_KEY = PLUGIN + '@' + OLD_MARKET
HOOKS_PLUGIN = 'pm-kit-hooks'       # the kit's hooks: fixed bytes, trusted once (content.HOOKS_PLUGIN_REL)
HOOKS_KEY = HOOKS_PLUGIN + '@' + MARKET
HOOKS_DIR = ('hosts', 'codex', 'shell', 'hooks-plugin')
MANIFEST = ('.codex-plugin', 'plugin.json')
MARKETPLACE = ('.agents', 'plugins', 'marketplace.json')
MARKER = '.pm-kit-export'            # kitlib.pluginsource.layout.MARKER: Codex copies it into its cache
INSTALL_TIMEOUT = 120                # seconds for `codex plugin add`
_SHA12 = re.compile(r'^[0-9a-f]{12}$')
_VERSION = re.compile(r'^[0-9A-Za-z][0-9A-Za-z._+-]{0,63}$')
# A cache folder that is a version: digits first (1.0.0, 0.4.0-main.5566), so a stray folder (headers)
# never makes the cache look stale.
_VERSION_DIR = re.compile(r'^[0-9]+(\.[0-9]+)*([-+][0-9A-Za-z._+-]{0,60})?$')
PENDING_LABEL = 'codex'              # the export root's pending flag (kitlib.pluginsource.state.set_pending)
DEFERRED = 'codex: deferred: Codex is running; close it and run plugin_refresh.py --apply'
_DENIED = '(os error 5)'             # what codex plugin add says when a running Codex holds the cache
_SAID_TAIL = 200                     # characters of codex's own output a denied add keeps
AGENTS_DIR = 'agents'                # <CODEX_HOME>\agents: Codex's own custom agents (install_agents)
AGENT_SUFFIX = '.toml'


class Missing(Exception):
    """Codex is not set up here: no config.toml."""


class Refused(Exception):
    """config.toml cannot be read."""


def read_config(home):
    """config.toml of the Codex home `home` as a dict. Missing when there is none; Refused when it
    is a link or cannot be read as TOML."""
    from kitlib.pluginsource.layout import _is_link
    config = os.path.join(os.path.realpath(home), 'config.toml')
    if os.path.lexists(config) and _is_link(config):
        raise Refused('%s is a link: never followed' % config)
    try:
        with open(config, 'rb') as fh:
            return tomllib.load(fh)
    except FileNotFoundError:
        raise Missing('no %s: Codex is not set up here' % config)
    except (OSError, tomllib.TOMLDecodeError, UnicodeDecodeError) as e:
        raise Refused('cannot read %s: %s' % (config, e))


def markets(config):
    """config.toml's [marketplaces] table, {} when there is none or it is not a table."""
    m = config.get('marketplaces')
    return m if isinstance(m, dict) else {}


def _plain(path):
    """`path` without the \\\\?\\ prefix Codex writes before a local source (\\\\?\\UNC\\ -> \\\\)."""
    if path.startswith('\\\\?\\UNC\\'):
        return '\\\\' + path[len('\\\\?\\UNC\\'):]
    if path.startswith('\\\\?\\'):
        return path[len('\\\\?\\'):]
    return path


def export_source(config, market=MARKET):
    """The local source folder [marketplaces.<market>] names, or None (absent, not local, relative)."""
    entry = markets(config).get(market)
    if not isinstance(entry, dict) or entry.get('source_type', 'local') != 'local':
        return None
    source = entry.get('source')
    if not isinstance(source, str) or not source:
        return None
    source = _plain(source)
    return source if os.path.isabs(source) else None


def _same(a, b):
    norm = lambda p: os.path.normcase(os.path.normpath(os.path.realpath(p)))   # noqa: E731
    return norm(a) == norm(b)


def cache_dir(home, plugin=PLUGIN):
    return os.path.join(home, 'plugins', 'cache', MARKET, plugin)


def cache_versions(home, plugin=PLUGIN):
    """The version folders Codex holds for <plugin>@pm-kit (digits first: _VERSION_DIR), sorted; []
    when there are none. OSError
    when the folder exists and cannot be listed."""
    top = cache_dir(home, plugin)
    try:
        names = os.listdir(top)
    except FileNotFoundError:
        return []
    return sorted(n for n in names if _VERSION_DIR.match(n) and os.path.isdir(os.path.join(top, n)))


def in_use(home):
    """The export folder names the export markers of Codex's pm-kit cache versions name: the export
    folders Codex installed from (Codex copies the marker with the rest): the marker's `folder`
    (written when packs are laid over: a digest, not the sha's), else its <sha12>. OSError when the cache cannot be
    listed or a marker that is there cannot be read; a version with no marker names nothing."""
    found = set()
    for version in cache_versions(home):
        path = os.path.join(cache_dir(home), version, MARKER)
        try:
            with open(path, encoding='utf-8') as fh:
                data = json.load(fh)
        except FileNotFoundError:
            continue
        except ValueError as e:
            raise OSError('cannot read %s: %s' % (path, e))
        data = data if isinstance(data, dict) else {}
        folder, sha = data.get('folder'), data.get('sha')
        if isinstance(folder, str) and len(folder) == 12 and _SHA12.match(folder):
            found.add(folder)
        elif isinstance(sha, str) and _SHA12.match(sha[:12]):
            found.add(sha[:12])
    return found


def manifest_version(folder):
    """The plain version <folder>\\.codex-plugin\\plugin.json gives, or None (no file, unreadable,
    no plain version)."""
    try:
        with open(os.path.join(folder, *MANIFEST), encoding='utf-8-sig') as fh:
            version = json.load(fh).get('version')
    except (OSError, ValueError, AttributeError):
        return None
    return version if isinstance(version, str) and _VERSION.match(version) and '..' not in version else None


def files(top):
    """{path from `top` with /: bytes} of every file under `top`; {} when there is no such folder.
    OSError when one cannot be read."""
    out = {}
    for base, dirs, names in os.walk(top):
        dirs.sort()
        for name in names:
            path = os.path.join(base, name)
            with open(path, 'rb') as fh:
                out[os.path.relpath(path, top).replace(os.sep, '/')] = fh.read()
    return out


def hooks_current(export, home, config):
    """True when config.toml names pm-kit-hooks@pm-kit and Codex's cache holds one version of it
    whose files are the export's hosts\\codex\\shell\\hooks-plugin, byte for byte. OSError when
    either cannot be read."""
    plugins = config.get('plugins') if isinstance(config.get('plugins'), dict) else {}
    if not isinstance(plugins.get(HOOKS_KEY), dict):
        return False
    have = cache_versions(home, HOOKS_PLUGIN)
    return len(have) == 1 and files(os.path.join(cache_dir(home, HOOKS_PLUGIN), have[0])) == files(
        os.path.join(export, *HOOKS_DIR))


def marketplace_body(folder):
    """Codex's marketplace whose plugin pm-kit is the export folder ./<folder> of the same root, and
    whose plugin pm-kit-hooks is that folder's hosts/codex/shell/hooks-plugin."""
    entry = lambda name, path: {'name': name, 'source': {'source': 'local', 'path': path},   # noqa: E731
                                'policy': {'installation': 'AVAILABLE', 'authentication': 'ON_INSTALL'},
                                'category': 'Developer Tools'}
    return {'name': MARKET,
            'interface': {'displayName': 'PM kit'},
            'plugins': [entry(PLUGIN, './%s' % folder), entry(HOOKS_PLUGIN, './%s/%s' % (folder, '/'.join(HOOKS_DIR)))]}


def marketplace(export, out, apply=False):
    """Write <root>\\.agents\\plugins\\marketplace.json (root: the folder holding the export folder
    `export`) naming that folder, unless it already does; the dry run names the write. True when
    the file names the export afterwards (a dry run: whether it does now). A write that fails is a
    line and False, so nothing is installed from a marketplace naming another folder."""
    from kitlib.pluginsource.layout import _is_link
    root, folder = os.path.split(os.path.abspath(export))
    path = os.path.join(root, *MARKETPLACE)
    body = marketplace_body(folder)
    try:
        with open(path, encoding='utf-8') as fh:
            if json.load(fh) == body:
                return True
    except (OSError, ValueError):
        pass
    if not apply:
        out('codex: would write %s naming ./%s' % (path, folder))
        return False
    tmp = path + '.tmp'
    try:
        for part in (os.path.join(root, MARKETPLACE[0]), os.path.dirname(path), path):
            if os.path.lexists(part) and _is_link(part):
                raise OSError('%s is a link: never followed' % part)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(tmp, 'w', encoding='utf-8', newline='\n') as fh:
            json.dump(body, fh, indent=2)
            fh.write('\n')
        os.replace(tmp, path)
    except OSError as e:
        out('codex: FAILED: cannot write the Codex marketplace %s (%s): nothing installed' % (path, e))
        return False
    out('codex: marketplace %s names ./%s' % (path, folder))
    return True


def hand_command(home, key=KEY):
    return 'codex plugin add %s (with CODEX_HOME=%s)' % (key, home)


def switch_lines(home, root):
    """The owner's hand steps from the hand-made pm-kit-local copy to the export, in order, as lines."""
    return ['codex: the pm-kit plugin is the hand-made %s copy; to install it from the export instead, close Codex '
            'and run, with CODEX_HOME=%s:' % (OLD_MARKET, home),
            'codex:   1. codex plugin remove %s' % OLD_KEY,
            'codex:   2. codex plugin marketplace remove %s' % OLD_MARKET,
            'codex:   3. codex plugin marketplace add "%s"' % root,
            'codex:   4. codex plugin add %s' % KEY,
            'codex:   5. codex plugin add %s' % HOOKS_KEY,
            'codex:   then start Codex and trust the four %s hooks it lists (once: later kit versions '
            'do not change them)' % HOOKS_PLUGIN]


def _run(argv, env):
    from kitlib.proc import spawn
    return spawn.run(argv, env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=INSTALL_TIMEOUT)


def codex_running():
    """True when a process named codex.exe (codex on Linux) runs (the CLI, or the desktop app's).
    On Linux it matches the process comm `codex` (a release-asset name or the npm node launcher is
    not matched). False when none does or the list cannot be had: the add's os error 5 is the fallback."""
    from hosts.codex.adapter.sessions import exe_name
    from kitlib.proc import process
    try:
        return any(name.lower() == exe_name() for _pid, _ppid, name in process.snapshot())
    except OSError:
        return False


def denied_line(key, said):
    """The deferral line of an add of `key` denied with os error 5, with the tail of what Codex said
    (`said`) on one line: the trigger may be Codex holding its cache or something else."""
    tail = ' '.join(said[-_SAID_TAIL:].split()) or 'no output'
    return ('codex: deferred: codex plugin add %s was denied (os error 5: Codex running, or something else holding '
            'its cache): %s; close Codex, or fix the cause, and run plugin_refresh.py --apply' % (key, tail))


def _pending(export, out, deferred, line=DEFERRED):
    """Set (deferred, holding `line`) or clear the export root's codex pending flag; one that cannot
    be written is a line."""
    from kitlib.pluginsource import state as plugin_state
    root = os.path.dirname(os.path.abspath(export))
    try:
        if deferred:
            plugin_state.set_pending(root, PENDING_LABEL, line)
        else:
            plugin_state.clear_pending(root, PENDING_LABEL)
    except OSError as e:
        out('codex: cannot %s the pending flag in %s: %s' % ('set' if deferred else 'clear', root, e))


def clear_deferral(export, out):
    """Clear the export root's codex pending flag: an apply does so before it decides, so only a
    deferral in that run sets it again."""
    _pending(export, out, False)


def _defer(export, out, line=DEFERRED):
    out(line)
    _pending(export, out, True, line)


def _add(key, home, out, environ=None, run=None, running=None, export=None):
    """Run `codex plugin add <key>` with CODEX_HOME=`home`: True when it exited 0, else a line and
    False. While Codex runs (`running`, default codex_running), or when the add fails with os
    error 5, it is DEFERRED instead and the pending flag of `export`'s root set."""
    from hosts.codex.adapter.sessions import native_codex
    if (running or codex_running)():
        _defer(export, out)
        return False
    env = dict(os.environ if environ is None else environ, CODEX_HOME=home)
    try:
        exe = native_codex(None, env)
    except ValueError as e:
        out('codex: not installed (%s): run by hand: %s' % (e, hand_command(home, key)))
        return False
    try:
        r = (run or _run)([exe, 'plugin', 'add', key], env)
    except subprocess.TimeoutExpired:
        out('codex: FAILED: codex plugin add %s did not finish in %d s: run by hand: %s'
            % (key, INSTALL_TIMEOUT, hand_command(home, key)))
        return False
    except OSError as e:
        out('codex: FAILED: codex plugin add %s could not start (%s): run by hand: %s' % (key, e, hand_command(home, key)))
        return False
    said = ((r.stdout or b'') + (r.stderr or b''))
    said = (said.decode('utf-8', errors='replace') if isinstance(said, bytes) else said).strip()
    if r.returncode != 0 and _DENIED in said:
        _defer(export, out, denied_line(key, said))
        return False
    if r.returncode != 0:
        out('codex: FAILED: codex plugin add %s exited %s: %s' % (key, r.returncode, said[-400:] or 'no output'))
        return False
    return True


def install(export, home, config, out, apply=False, environ=None, run=None, running=None):
    """Install the export folder `export` into the Codex home `home` (its parsed config.toml:
    `config`) by `codex plugin add pm-kit@pm-kit`, when [marketplaces.pm-kit] names the export
    root (the folder holding `export`) and the cache does not hold the export's version; then
    install_hooks, unless that add failed. `run` (argv, env) -> CompletedProcess: the tests'
    stand-in for running codex.exe; `running` () -> bool: theirs for codex_running. An apply clears
    the pending flag first; a deferred add sets it again (_add).
    True when pm-kit is current, or was added in this run (a dry run: when it got past the
    refusals), whatever install_hooks then did: a pm-kit-hooks add that is deferred or fails has
    its own line (and a deferral its flag), and the roles still follow the pm-kit Codex holds.
    False on a refusal, and when the pm-kit add is deferred or fails."""
    root = os.path.dirname(os.path.abspath(export))
    if apply:
        clear_deferral(export, out)
    source = export_source(config)
    if source is None:
        out('codex: refused, nothing installed: config.toml gives [marketplaces.%s] no local source folder' % MARKET)
        return False
    if not _same(source, root):
        out("codex: refused, nothing installed: config.toml's [marketplaces.%s] is %s, not the plugin export "
            'root %s' % (MARKET, source, root))
        return False
    version = manifest_version(export)
    if version is None:
        out('codex: the export %s has no %s with a version yet: nothing to install' % (export, '/'.join(MANIFEST)))
        return False
    plugins = config.get('plugins') if isinstance(config.get('plugins'), dict) else {}
    try:
        have = cache_versions(home)
    except OSError as e:
        out('codex: refused, nothing installed: cannot list %s: %s' % (cache_dir(home), e))
        return False
    if isinstance(plugins.get(KEY), dict) and have == [version]:
        out('codex: pm-kit %s is installed from the export: current' % version)
        install_hooks(export, home, config, out, apply, environ, run, running)
        return True
    was = ', '.join(have) or 'none'
    if not apply:
        out('codex: would run %s: the cache holds %s, the export is %s' % (hand_command(home), was, version))
        install_hooks(export, home, config, out, apply, environ, run, running)
        return True
    if not _add(KEY, home, out, environ, run, running, export):
        return False
    try:
        now = cache_versions(home)
    except OSError as e:
        now = []
        out('codex: cannot list %s after the install: %s' % (cache_dir(home), e))
    if version not in now:
        out('codex: FAILED: codex plugin add exited 0 but the cache holds %s, not %s' % (', '.join(now) or 'none', version))
        return False
    # The hooks are pm-kit-hooks', which this version does not change: no new trust.
    out('codex: installed pm-kit %s from %s (was %s); a running Codex loads it at its next start' % (version, export, was))
    install_hooks(export, home, config, out, apply, environ, run, running)
    return True


def install_hooks(export, home, config, out, apply=False, environ=None, run=None, running=None):
    """`codex plugin add pm-kit-hooks@pm-kit` when hooks_current is False: the dry run names it.
    Codex asks the owner to trust the hooks of a new or changed pm-kit-hooks; this never does.
    True when nothing is left to add: current, installed, or no hooks plugin in the export."""
    stub = os.path.join(export, *HOOKS_DIR)
    if not os.path.isfile(os.path.join(stub, *MANIFEST)):
        out('codex: the export %s has no %s: %s not installed' % (export, '/'.join(HOOKS_DIR + MANIFEST), HOOKS_PLUGIN))
        return True
    try:
        if hooks_current(export, home, config):
            out('codex: %s is installed: current' % HOOKS_PLUGIN)
            return True
        had = cache_versions(home, HOOKS_PLUGIN)
        same = len(had) == 1 and files(os.path.join(cache_dir(home, HOOKS_PLUGIN), had[0])) == files(stub)
    except OSError as e:
        out('codex: refused, %s not installed: %s' % (HOOKS_PLUGIN, e))
        return
    if not apply:
        out("codex: would run %s: Codex does not hold the export's %s" % (hand_command(home, HOOKS_KEY), HOOKS_PLUGIN))
        return
    if not _add(HOOKS_KEY, home, out, environ, run, running, export):
        return False
    try:
        now = cache_versions(home, HOOKS_PLUGIN)
        ok = len(now) == 1 and files(os.path.join(cache_dir(home, HOOKS_PLUGIN), now[0])) == files(stub)
    except OSError as e:
        ok = False
        out('codex: cannot read %s after the install: %s' % (cache_dir(home, HOOKS_PLUGIN), e))
    if not ok:
        out("codex: FAILED: codex plugin add %s exited 0 but the cache does not hold the export's %s"
            % (HOOKS_KEY, '/'.join(HOOKS_DIR)))
        return
    if same:
        out('codex: installed %s again from %s, its bytes unchanged' % (HOOKS_PLUGIN, export))
    elif not had:
        out('codex: installed %s from %s: Codex asks the owner once to trust its four hooks at its next start; '
            'they run the installed pm-kit, so a new kit version asks nothing' % (HOOKS_PLUGIN, export))
    else:
        out('codex: %s changed: Codex shows its four hooks as modified and asks the owner once more to trust '
            'them at its next start' % HOOKS_PLUGIN)
    return True


def _role_of(name):
    """The role whose agent file name (content.agent_name, then .toml) is `name`, else None."""
    from hosts.codex.adapter import content
    prefix = content.agent_name('')
    if name.startswith(prefix) and name.endswith(AGENT_SUFFIX) and len(name) > len(prefix) + len(AGENT_SUFFIX):
        return name[len(prefix):-len(AGENT_SUFFIX)]
    return None


def _kits(path, role):
    """True when the file `path` is the kit's agent file for `role`: its first line is '# ' and the
    renderer's generated-file line (content.banner of content.role_source), compared up to the
    source and its colon, so a later render command does not orphan an older copy. OSError when it
    cannot be read."""
    from hosts.codex.adapter import content
    source = content.role_source(role)
    line = content.banner(source)
    head = '# ' + line[:line.index(source) + len(source) + 1]
    with open(path, 'rb') as fh:
        return fh.readline().decode('utf-8', errors='replace').startswith(head)


def _held(e):
    """Whether `e`, from os.replace or os.remove of a role file, is a file held open (Windows
    only: a PermissionError there is a sharing refusal; on Linux it is the mode)."""
    from kitlib import platform
    return isinstance(e, PermissionError) and platform.NAME == 'windows'


def _drop(path):
    try:
        os.remove(path)
    except OSError:
        pass


def install_agents(export, home, out, apply=False):
    """Put the export's agent roles, content.CodexContent.role_path of each (AGENTS_REL/kit-<role>.toml),
    into <home>\\agents, the folder Codex loads custom agents from: a plugin cannot carry them
    (docs/plugin-source.md "Codex"). A role missing there, or there as the kit's (_kits) with other
    bytes, is written byte for byte (a .tmp beside it, made new with O_EXCL, then os.replace;
    the .tmp is removed when that fails); the kit's file of a role the export no longer has is
    removed (os.remove; a file already gone counts as removed). A file not named kit-<role>.toml
    is never read; a kit-<role>.toml that is not the kit's, or a name there only in another case
    (Kit-a.toml: Windows ignores case), is a line and is left as it is. An export with no role
    file writes and removes nothing. A link on the way is refused. The dry run names the changes.
    Each file's error is its own line and the rest go on. A file os.replace or os.remove is
    refused as held (_held) is a deferral (_defer: one line naming each file and its error, the
    pending flag set; the hub's retry of the flag is the wait): Windows does not tell a held file from a read-only one or an access
    deny, so those defer on every run until the owner fixes the file the line names. Every other
    error is a FAILED line and sets no flag: the hub retries a pending flag for ever."""
    from hosts.codex.adapter import content
    from kitlib.pluginsource.layout import _is_link
    src = os.path.join(export, *content.AGENTS_REL.split('/'))
    try:
        roles = sorted(r for r in map(_role_of, os.listdir(src)) if r)
    except FileNotFoundError:
        roles = []
    except OSError as e:
        out('codex: FAILED: cannot list %s (%s): agent roles left as they are' % (src, e))
        return
    if not roles:
        out('codex: the export %s has no %s/%s*%s: agent roles left as they are'
            % (export, content.AGENTS_REL, content.agent_name(''), AGENT_SUFFIX))
        return
    target = os.path.join(home, AGENTS_DIR)
    path = lambda role: os.path.join(target, content.agent_name(role) + AGENT_SUFFIX)   # noqa: E731
    try:
        if os.path.lexists(target) and _is_link(target):
            raise OSError('%s is a link: never followed' % target)
        want = {}
        for role in roles:
            with open(os.path.join(export, *content.CodexContent.role_path(role).split('/')), 'rb') as fh:
                want[role] = fh.read()
        there = sorted(r for r in map(_role_of, os.listdir(target)) if r) if os.path.isdir(target) else []
    except OSError as e:
        out('codex: FAILED: agent roles not written to %s: %s' % (target, e))
        return
    writes, removes, failed = [], [], []
    for role in roles:
        if role in there:
            continue
        if os.path.lexists(path(role)):     # not listed as kit-<role>.toml, yet there: Kit-a.toml on Windows
            out("codex: %s is there in another case (Windows ignores case): not the kit's, left as it is" % path(role))
        else:
            writes.append(role)
    for role in there:
        try:
            if _is_link(path(role)):
                raise OSError('a link: never followed')
            if not _kits(path(role), role):
                out("codex: %s is not the kit's (no generated-file line): left as it is" % path(role))
                continue
            with open(path(role), 'rb') as fh:
                same = fh.read() == want.get(role)
        except OSError as e:
            failed.append('codex: FAILED: agent role %s not read: %s' % (path(role), e))
            continue
        if role not in want:
            removes.append(role)
        elif not same:
            writes.append(role)
    writes.sort()
    if not apply:
        if writes or removes:
            out('codex: would write agent roles %s and remove %s in %s'
                % (', '.join(writes) or 'none', ', '.join(removes) or 'none', target))
        elif not failed:
            out('codex: agent roles current (%s)' % target)
        for line in failed:
            out(line)
        return
    try:
        os.makedirs(target, exist_ok=True)
    except OSError as e:
        out('codex: FAILED: agent roles not written to %s: %s' % (target, e))
        return
    held, wrote, removed = [], 0, 0
    for role in writes:
        tmp = path(role) + '.tmp'
        try:
            _drop(tmp)                      # one a stopped run left; a link goes, never its target
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_BINARY', 0))
            with os.fdopen(fd, 'wb') as fh:   # O_EXCL: a link made at the name is never written through
                fh.write(want[role])
        except OSError as e:
            _drop(tmp)
            failed.append('codex: FAILED: agent role %s not written: %s' % (path(role), e))
            continue
        try:
            os.replace(tmp, path(role))
            wrote += 1
        except OSError as e:
            _drop(tmp)
            if _held(e):
                held.append('%s (%s)' % (path(role), e))
            else:
                failed.append('codex: FAILED: agent role %s not written: %s' % (path(role), e))
    for role in removes:
        try:
            os.remove(path(role))
            removed += 1
        except FileNotFoundError:
            removed += 1                    # already gone: what the remove was for
        except OSError as e:
            if _held(e):
                held.append('%s (%s)' % (path(role), e))
            else:
                failed.append('codex: FAILED: retired agent role %s not removed: %s' % (path(role), e))
    if wrote or removed:
        out('codex: agent roles: wrote %d, removed %d in %s; Codex reads them when it starts' % (wrote, removed, target))
    elif not failed and not held:
        out('codex: agent roles current (%s)' % target)
    for line in failed:
        out(line)
    if held:
        _defer(export, out, 'codex: deferred: agent role files held open or denied: %s; close Codex, or clear the '
                            "file's read-only bit or access deny, and run plugin_refresh.py --apply" % '; '.join(held))
