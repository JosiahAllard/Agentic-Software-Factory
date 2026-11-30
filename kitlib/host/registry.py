"""hosts.json, the host registry, read as data (ARCHITECTURE.md "Hosts").

  load(path)                  {name: Host}, the whole file checked; RegistryError on any fault
  names(path)                 the registered host names, in file order
  host(name, path)            one Host; RegistryError for a name the registry lacks
  default(path)               the one host marked "default": what an unset PM_KIT_HOST means
  selected(environ, path)     PM_KIT_HOST's host (blank or unset: the default), checked
  choose(flag, environ, path) a --host value when one was given, else selected()
  default_profile(path)       the default host's HostProfile
  profiles(path)              every host's HostProfile, in file order
  union(field, path)          a profile field's distinct values over every host, in file order
  process_names(path)         the running platform's agent images over every host, in file order
  unowned_images(path)        {image: host's attribution name} of the hosts whose chats are never
                              the owner (hooks with no subagent identity)
  unowned_caller(tree, path)  why this process runs for such a host (one of its images above it,
                              or a tree or registry that cannot be read), else None
  hostless_caller(tree, path, environ)  why this process runs for any agent host (a session
                              variable set, an agent image above it, or a tree or registry that
                              cannot be read), else None
  host_folders(path)          the repo folder each host keeps its own files in (".claude")
  state_path(home, *parts)    a path in the kit's per-user state folder (~/.claude)
  host_module_name(path)      the default host's file readers' module: <adapter>.<name>_host
  host_module(path)           that module, imported by its computed name (ImportError for a host
                              without one)

kitlib never imports a host's adapter statically. The registry hands out the adapter's module NAME,
and the entry point that wants the adapter imports it (tools/_host.py); hosts.json is data, so
reading it here keeps the layer rule. host_module is the one import by computed name kitlib makes
of a host's file readers (the session watch's transcripts, the launcher's credentials). `path` defaults to PATH, the hosts.json at the kit root; tests pass
their own. Each call reads the file again: it is small, and a cache would outlive a test's file.

An entry: {"adapter": "<module>", "shell": "<repo path>", "platforms": ["windows", ...],
"capabilities": {...}, "profile": {...}, "hook": {...},
"tiers": {"light", "standard", "strong", "deep" -> model}}, optionally "role_models": {role -> model}
(a role this host runs on that model, not its tier's: kitlib.host.content Role.model_for; each a
role name; tests/content/test_roster.py checks each is a role file) and, on exactly one host,
"default": true. The profile's "process_names" is per platform ({"windows": [...], "linux": [...]},
one entry for each of the host's "platforms"); its HostProfile carries the whole map as
((platform, images), ...), and process_names() reads the running platform's list of each
(kitlib.platform.NAME, imported only then), so loading the registry needs no kitlib.platform.
boot/hook.py reads "shell" and "hook" itself, with json alone, before the kit boots (HookSpec).
"""
from dataclasses import dataclass
import json
import os
import re

from kitlib.host import Attribution, HostCapabilities, HostProfile, SessionTrailer


def kit_path(here=None):
    """The kit's hosts.json: beside the kitlib this module is in as it is spelled (kitroot.root()),
    else, when that has none, beside the folder it really is. A kitlib
    reached through a link runs from the link's spelling, and the kit's hosts.json is beside the
    real kitlib, not beside the link.
    `here` stands in for this file (tests)."""
    here = os.path.abspath(here or __file__)
    spelled = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(here))), 'hosts.json')
    if os.path.isfile(spelled):
        return spelled
    real = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.realpath(here)))),
                        'hosts.json')
    return real if os.path.isfile(real) else spelled


PATH = kit_path()
ENV = 'PM_KIT_HOST'
# The kit plugin's name, as .claude-plugin/plugin.json gives it (the lock MCP server's test checks the two
# agree); every host's shell names the kit's plugin so.
PLUGIN_NAME = 'pm-kit'
PLUGIN_ID = '%s@%s' % (PLUGIN_NAME, PLUGIN_NAME)   # the kit plugin in an install record: plugin@marketplace, both named PLUGIN_NAME
TIERS = ('light', 'standard', 'strong', 'deep')

_NAME = re.compile(r'[a-z][a-z0-9-]*\Z')
_ENV_NAME = re.compile(r'[A-Za-z_][A-Za-z0-9_]*\Z')
_ENV_PREFIX = re.compile(r'[A-Z][A-Z0-9_]*_\Z')
_FILE_NAME = re.compile(r'[A-Za-z0-9._@-]+\Z')
_NPM_PACKAGE = re.compile(r'@[a-z0-9][a-z0-9._-]*/[a-z0-9][a-z0-9._-]*\Z')
_TRAILER_KEY = re.compile(r'[A-Za-z][A-Za-z0-9-]*\Z')
_EMAIL = re.compile(r'[^\s<>@]+@[^\s<>@]+\Z')
_MODULE = re.compile(r'[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)*\Z')
_KEYS = {'adapter', 'shell', 'platforms', 'capabilities', 'profile', 'hook', 'tiers'}
_OPTIONAL_KEYS = {'default', 'role_models'}
# How boot/hook.py's fast path may skip a call to a tool not in guarded_tools: in every session
# ("all"), or never ("none"), for a host whose every call the guard must see (one whose hooks cannot
# tell a subagent apart: its chats are never the owner, so no session of it may skip the guard).
FAST_PATHS = ('all', 'none')
# The operating systems a host can declare it runs on. Windows is
# the only one the kit supports today; the field says so per host instead of the code assuming it.
PLATFORMS = ('windows', 'linux', 'macos')


class RegistryError(ValueError):
    """hosts.json is missing or malformed, or names no such host."""


@dataclass(frozen=True)
class HookSpec:
    """What boot/hook.py, the one hook entry of every host, reads before the kit boots (hosts.json
    "hook", with json alone). `tool_event` the hook event (one of capabilities.hook_events) whose
    calls the guard judges; every other hook event is a start event that adds context.
    `tool_field` the dotted key of the tool's name in that event's payload ("tool_name",
    "call.name"). `guarded_tools` the tools a guard rule or the host's own policy can refuse, each
    a name or a prefix ending in `*` ("mcp__*"): a call to any other tool is allowed before the kit
    boots in every session, or goes to the guard like any other (`fast_path`, one of FAST_PATHS)."""
    tool_event: str
    tool_field: str
    guarded_tools: tuple
    fast_path: str

    def guarded(self, tool):
        """Whether a call to `tool` (a string) reaches the guard: boot/hook.py's rule, here for tests."""
        return any(tool.startswith(g[:-1]) if g.endswith('*') else tool == g for g in self.guarded_tools)


@dataclass(frozen=True)
class Host:
    """One registry entry. `adapter` is a module name, never imported here; `tiers` is
    ((tier, model), ...) in TIERS order; `role_models` ((role, model), ...) by role, () when none;
    `platforms` the PLATFORMS it runs on, in file order."""
    name: str
    adapter: str
    shell: str
    platforms: tuple
    capabilities: HostCapabilities
    profile: HostProfile
    hook: HookSpec
    tiers: tuple
    default: bool = False
    role_models: tuple = ()


def _pairs(items):
    out = {}
    for key, value in items:
        if key in out:
            raise RegistryError('hosts.json: duplicate key %r' % key)
        out[key] = value
    return out


def _text(where, value):
    if not isinstance(value, str) or not value.strip():
        raise RegistryError('hosts.json: %s must be a non-empty string' % where)
    return value


def _flag(where, value):
    if not isinstance(value, bool):
        raise RegistryError('hosts.json: %s must be true or false' % where)
    return value


def _texts(where, value):
    if not isinstance(value, list) or not value:
        raise RegistryError('hosts.json: %s must be a non-empty list of strings' % where)
    return tuple(_text(where, v) for v in value)


def _relpath(where, value):
    """A repo path: relative, forward slashes, no `.` or `..` step, so no entry points outside."""
    _text(where, value)
    parts = value.rstrip('/').split('/')
    if '\\' in value or ':' in value or value.startswith('/') or any(p in ('', '.', '..') for p in parts):
        raise RegistryError('hosts.json: %s must be a relative path inside the kit' % where)
    return value.rstrip('/')


def _object(where, value, keys):
    if not isinstance(value, dict) or set(value) != set(keys):
        raise RegistryError('hosts.json: %s must have exactly the keys %s'
                            % (where, ', '.join(sorted(keys))))
    return value


def _capabilities(name, raw):
    w = '%s.capabilities' % name
    c = _object(w, raw, ('hook_events', 'supports_ask', 'subagent_identity_in_hooks', 'mcp',
                         'skills', 'agent_format'))
    return HostCapabilities(
        _texts(w + '.hook_events', c['hook_events']), _flag(w + '.supports_ask', c['supports_ask']),
        _flag(w + '.subagent_identity_in_hooks', c['subagent_identity_in_hooks']),
        _flag(w + '.mcp', c['mcp']), _flag(w + '.skills', c['skills']),
        _text(w + '.agent_format', c['agent_format']))


def _hook(name, raw, capabilities):
    w = '%s.hook' % name
    h = _object(w, raw, ('tool_event', 'tool_field', 'guarded_tools', 'fast_path'))
    event = _text(w + '.tool_event', h['tool_event'])
    if event not in capabilities.hook_events:
        raise RegistryError('hosts.json: %s.tool_event must be one of %s.capabilities.hook_events' % (w, name))
    field = _text(w + '.tool_field', h['tool_field'])
    if any(not part for part in field.split('.')):
        raise RegistryError('hosts.json: %s.tool_field must be a dotted key' % w)
    tools = _texts(w + '.guarded_tools', h['guarded_tools'])
    if any('*' in t[:-1] or t == '*' for t in tools) or len(set(tools)) != len(tools):
        raise RegistryError('hosts.json: %s.guarded_tools must be distinct names, a prefix ending in * '
                            'allowed' % w)
    if h['fast_path'] not in FAST_PATHS:
        raise RegistryError('hosts.json: %s.fast_path must be one of %s' % (w, ', '.join(FAST_PATHS)))
    return HookSpec(event, field, tools, h['fast_path'])


def _session_trailer(w, raw):
    """None for null; else exactly key/env/url: a trailer key (letters, digits, `-`), a variable
    name, and a URL with no space holding `{id}` once and no other field."""
    if raw is None:
        return None
    t = _object(w, raw, ('key', 'env', 'url'))
    key, env, url = _text(w + '.key', t['key']), t['env'], _text(w + '.url', t['url'])
    if not _TRAILER_KEY.match(key):
        raise RegistryError('hosts.json: %s.key must be a trailer key (letters, digits and -)' % w)
    if not (isinstance(env, str) and _ENV_NAME.match(env)):
        raise RegistryError('hosts.json: %s.env must be an environment variable name' % w)
    rest = url.replace('{id}', '', 1)
    if '{id}' not in url or '{' in rest or '}' in rest or any(c.isspace() for c in url):
        raise RegistryError('hosts.json: %s.url must hold {id} once, no other field and no space' % w)
    return SessionTrailer(key, env, url)


def _attribution(w, raw):
    # session_trailer is the one optional key: a host without it has none.
    keys = ('name', 'email', 'model_env', 'model_pattern')
    a = _object(w, raw, keys + (('session_trailer',) if isinstance(raw, dict)
                                and 'session_trailer' in raw else ()))
    name, email = _text(w + '.name', a['name']), _text(w + '.email', a['email'])
    if name != ' '.join(name.split()) or not _EMAIL.match(email):
        raise RegistryError('hosts.json: %s needs a single-spaced name and a plain email' % w)
    model_env, pattern = a['model_env'], a['model_pattern']
    if model_env is not None and not (isinstance(model_env, str) and _ENV_NAME.match(model_env)):
        raise RegistryError('hosts.json: %s.model_env must be an environment variable name or null' % w)
    if pattern is not None:
        _text(w + '.model_pattern', pattern)
        try:
            re.compile(pattern)
        except re.error as e:
            raise RegistryError('hosts.json: %s.model_pattern is not a regex: %s' % (w, e)) from None
    return Attribution(name, email, model_env, pattern,
                       _session_trailer(w + '.session_trailer', a.get('session_trailer')))


def _name_format(where, value):
    """An agent name format: {plugin} at most once, then {name} once and last, nothing else."""
    _text(where, value)
    head, sep, tail = value.partition('{name}')
    if not sep or tail or '{name}' in head or head.replace('{plugin}', '', 1).count('{') \
            or head.replace('{plugin}', '', 1).count('}'):
        raise RegistryError('hosts.json: %s must end in {name} and have no field but {plugin}'
                            % where)
    return value


def _env_prefixes(where, value):
    """Upper-case variable-name prefixes, each ending in `_` (CLAUDE_)."""
    prefixes = _texts(where, value)
    if not all(_ENV_PREFIX.match(p) for p in prefixes):
        raise RegistryError('hosts.json: %s must be upper-case prefixes ending in _' % where)
    return prefixes


def _file_name(where, value):
    """One path part: a program's file name, no slash, no whitespace, not . or .."""
    if not isinstance(value, str) or not _FILE_NAME.match(value) or value in ('.', '..'):
        raise RegistryError('hosts.json: %s must be a file name, no / and no spaces, not . or ..' % where)
    return value


def _npm_package(where, value):
    """A scoped npm package name, @scope/name, each part lower-case and starting with a letter or
    digit (so never . or ..)."""
    if not isinstance(value, str) or not _NPM_PACKAGE.match(value):
        raise RegistryError('hosts.json: %s must be a scoped npm package name, @scope/name' % where)
    return value


def _process_names(where, value, platforms):
    """{platform: [image, ...]} over PLATFORMS, with an entry for each platform the host declares
    (one it does not declare yet may be listed ahead), kept whole as ((platform, images), ...).
    It is not resolved to the running platform here: loading the registry never imports
    kitlib.platform, so the hook reaches run(), where a kitlib that will not import is a deny."""
    if (not isinstance(value, dict) or not set(platforms) <= set(value)
            or not set(value) <= set(PLATFORMS)):
        raise RegistryError('hosts.json: %s must map each of %s, and at least the host platforms '
                            '(%s), to its process images'
                            % (where, ', '.join(PLATFORMS), ', '.join(platforms)))
    return tuple((k, _texts('%s.%s' % (where, k), v)) for k, v in value.items())


def _profile(name, raw, platforms):
    w = '%s.profile' % name
    p = _object(w, raw, ('owner_paths', 'worktrees_directory', 'state_directory', 'process_names',
                         'mcp_tool_format', 'session_env', 'skills_directory', 'attribution',
                         'agent_name_format', 'session_process', 'env_prefixes', 'cli_program',
                         'cli_package'))
    session_env = _text(w + '.session_env', p['session_env'])
    if not _ENV_NAME.match(session_env):
        raise RegistryError('hosts.json: %s.session_env must be an environment variable name' % w)
    return HostProfile(
        _texts(w + '.owner_paths', p['owner_paths']),
        _relpath(w + '.worktrees_directory', p['worktrees_directory']),
        _text(w + '.state_directory', p['state_directory']),
        _process_names(w + '.process_names', p['process_names'], platforms),
        _text(w + '.mcp_tool_format', p['mcp_tool_format']),
        session_env,
        _relpath(w + '.skills_directory', p['skills_directory']),
        _attribution(w + '.attribution', p['attribution']),
        _name_format(w + '.agent_name_format', p['agent_name_format']),
        _text(w + '.session_process', p['session_process']),
        _env_prefixes(w + '.env_prefixes', p['env_prefixes']),
        _file_name(w + '.cli_program', p['cli_program']),
        _npm_package(w + '.cli_package', p['cli_package']))


def _entry(name, raw):
    if not isinstance(name, str) or not _NAME.match(name):
        raise RegistryError('hosts.json: host name %r must be lowercase letters, digits and -' % (name,))
    if not isinstance(raw, dict) or not _KEYS <= set(raw) <= _KEYS | _OPTIONAL_KEYS:
        raise RegistryError('hosts.json: %s must have the keys %s (and optionally %s)'
                            % (name, ', '.join(sorted(_KEYS)), ', '.join(sorted(_OPTIONAL_KEYS))))
    adapter = _text(name + '.adapter', raw['adapter'])
    if not _MODULE.match(adapter):
        raise RegistryError('hosts.json: %s.adapter must be a dotted module name' % name)
    tiers = _object(name + '.tiers', raw['tiers'], TIERS)
    platforms = _texts(name + '.platforms', raw['platforms'])
    if not set(platforms) <= set(PLATFORMS) or len(set(platforms)) != len(platforms):
        raise RegistryError('hosts.json: %s.platforms must name each of %s at most once'
                            % (name, ', '.join(PLATFORMS)))
    capabilities = _capabilities(name, raw['capabilities'])
    return Host(name, adapter, _relpath(name + '.shell', raw['shell']), platforms,
                capabilities, _profile(name, raw['profile'], platforms), _hook(name, raw['hook'], capabilities),
                tuple((t, _text('%s.tiers.%s' % (name, t), tiers[t])) for t in TIERS),
                _flag(name + '.default', raw.get('default', False)),
                _role_models(name + '.role_models', raw.get('role_models', {})))


def _role_models(where, value):
    """((role, model), ...) by role: each key a role name, each value a model."""
    if not isinstance(value, dict):
        raise RegistryError('hosts.json: %s must be an object of role name -> model' % where)
    for role in value:
        if not _NAME.match(role):
            raise RegistryError('hosts.json: %s: %r is not a role name' % (where, role))
    return tuple(sorted((r, _text('%s.%s' % (where, r), m)) for r, m in value.items()))


def load(path=None):
    """{name: Host} in file order. Refuses the whole file on any fault: a host half-read is worse
    than none, since a tool would act on the wrong worktree folder or attribution."""
    path = path or PATH
    try:
        with open(path, 'rb') as f:
            data = json.loads(f.read().decode('utf-8'), object_pairs_hook=_pairs)
    except (OSError, UnicodeDecodeError, ValueError) as e:
        if isinstance(e, RegistryError):
            raise
        raise RegistryError('hosts.json cannot be read (%s): %s' % (path, e)) from None
    if not isinstance(data, dict) or not data:
        raise RegistryError('hosts.json must be an object of one or more hosts')
    hosts = {name: _entry(name, raw) for name, raw in data.items()}
    defaults = [h.name for h in hosts.values() if h.default]
    if len(defaults) != 1:
        raise RegistryError('hosts.json must mark exactly one host "default": true (found %d)'
                            % len(defaults))
    return hosts


def names(path=None):
    return tuple(load(path))


def host(name, path=None):
    hosts = load(path)
    if name not in hosts:
        raise RegistryError('unknown host %r: hosts.json has %s' % (name, ', '.join(hosts)))
    return hosts[name]


def default(path=None):
    return next(h.name for h in load(path).values() if h.default)


HOST_MODULE = '%s_host'             # a host's file readers' module in its adapter package, by host name


def host_module_name(path=None):
    """<the default host's adapter package>.<its name>_host."""
    name = default(path)
    return host(name, path).adapter + '.' + HOST_MODULE % name


def host_module(path=None):
    """The default host's file readers (host_module_name), imported by that computed name. A host
    without one gives ModuleNotFoundError naming it; an error inside the module propagates."""
    import importlib
    return importlib.import_module(host_module_name(path))


def selected(environ=None, path=None):
    """The host PM_KIT_HOST names in `environ` (default os.environ); blank or unset is the default
    host, so a session that sets nothing keeps today's behaviour. A name the registry lacks is
    refused, never guessed at."""
    environ = os.environ if environ is None else environ
    name = (environ.get(ENV) or '').strip()
    if not name:
        return default(path)
    return host(name, path).name


def choose(flag, environ=None, path=None):
    """A tool's --host value when given, else selected(): the one precedence every tool uses."""
    if flag is not None:
        return host(flag, path).name
    return selected(environ, path)


def profiles(path=None):
    """Every registered host's HostProfile, in file order: for core code that must know each host
    at once (the lock's agent-host test, the owner paths), not only the selected one."""
    return tuple(h.profile for h in load(path).values())


def union(field, path=None):
    """The distinct values of the HostProfile `field` over every host, in file order; the items of
    a tuple field each count. RegistryError as load(); AttributeError for a field it lacks."""
    out = []
    for profile in profiles(path):
        value = getattr(profile, field)
        out.extend(value if isinstance(value, tuple) else (value,))
    return tuple(dict.fromkeys(out))


def process_names(path=None):
    """The distinct agent process images of the running platform (kitlib.platform.NAME, read
    now) over every host, in file order: () when no host lists that platform. RegistryError as
    load()."""
    from kitlib import platform
    out = []
    for profile in profiles(path):
        out.extend(dict(profile.process_names).get(platform.NAME, ()))
    return tuple(dict.fromkeys(out))


def unowned_images(path=None):
    """{lower-case image: attribution name} of the running platform's agent processes of every
    host whose hooks carry no subagent identity (capabilities.subagent_identity_in_hooks false):
    a chat of such a host is never the owner (docs/guard-fallback.md "Session mark"), so a tool it runs
    never acts as the owner. RegistryError as load()."""
    from kitlib import platform
    out = {}
    for h in load(path).values():
        if not h.capabilities.subagent_identity_in_hooks:
            for image in dict(h.profile.process_names).get(platform.NAME, ()):
                out.setdefault(image.lower(), h.profile.attribution.name)
    return out


def ancestor_images():
    """The lower-case image names of this process's ancestors, nearest first, as the machine
    lock's caller walks them (kitlib.lock.store.caller: one process snapshot, through an exited
    ancestor a handle keeps openable). An ancestor with no listed name is left out, and the walk
    ends where the chain breaks (an exited ancestor no handle keeps): unowned_caller's known
    limit. Raises when the snapshot cannot be made."""
    from kitlib.proc import process
    snap = process.snapshot()
    names = {p: n for p, _pp, n in snap}
    chain, _exited = process.ancestry(os.getpid(), process.own_ctime(), {p: pp for p, pp, _n in snap},
                                      through_exited=True)
    return [(names.get(p) or '').lower() for p, _ct in chain if names.get(p)]


def unowned_caller(tree=None, path=None):
    """Why this process runs for a host whose chats are never the owner (unowned_images), in
    words for a refusal, else None. Read from the process tree (`tree`, default ancestor_images:
    a callable giving the ancestors' image names), never from what a caller says: one of those
    images anywhere above this process, or a tree or hosts.json that cannot be read (fail
    closed). The owner's own shell and the default host's chats give None. The known limit: a run
    whose ancestry the walk cannot follow (a detached start whose launcher has exited, no handle
    keeping it openable) shows only what it can reach, so a broken chain with none of those
    images left in it is taken as the owner's."""
    return _tree_why(lambda: unowned_images(path), tree)


def hostless_caller(tree=None, path=None, environ=None):
    """Why this process runs for an agent host, any of them, in words for a refusal, else None: a
    host's session variable (HostProfile.session_env) set in `environ` (default os.environ), one of
    any host's agent images (process_names, the running platform's) anywhere above this process
    (`tree`: unowned_caller), or a tree or hosts.json that cannot be read (fail closed). The owner's
    plain terminal gives None. Known limits: unowned_caller's broken chain (here a cleared session
    variable plus a detached start), and a terminal under an image an agent host shares (a VS Code
    terminal's node) is refused."""
    environ = os.environ if environ is None else environ
    try:
        env = next((n for n in union('session_env', path) if n in environ), None)
    except Exception as e:
        return _unread(e)
    if env is not None:
        return 'it runs in an agent session (%s is set), which is never the owner' % env

    def images():
        from kitlib import platform
        return {image.lower(): profile.attribution.name for profile in profiles(path)
                for image in dict(profile.process_names).get(platform.NAME, ())}
    return _tree_why(images, tree)


def _tree_why(images, tree):
    """Why an image `images()` maps ({lower-case image: attribution name}) runs above this process
    (`tree`, default ancestor_images), or either cannot be read, in words; else None."""
    try:
        chats = images()
        above = [i.casefold() for i in (tree or ancestor_images)()]
    except Exception as e:
        return _unread(e)
    hit = next((i for i in above if i in chats), None)
    if hit is None:
        return None
    return 'it runs under %s, a %s chat, which is never the owner' % (hit, chats[hit])


def _unread(e):
    return ("this process's tree or hosts.json could not be read (%s), so it is not taken as the owner's"
            % type(e).__name__)


def default_profile(path=None):
    """The default host's HostProfile: what a kit default that predates hosts stands for (the
    repo's worktrees_dir, the machine's kit state folder)."""
    return host(default(path), path).profile


def host_folders(path=None):
    """The top repo folder each host keeps its own files in (its settings, skills and agent
    worktrees), from the folder entries of its owner_paths ("x/"), each once, in file order:
    what a scan of a repository's own sources leaves out."""
    return tuple(dict.fromkeys(p.rstrip('/').split('/')[0]
                               for p in union('owner_paths', path) if p.endswith('/')))


def state_path(home, *parts, path=None):
    """`parts` under the kit's per-user state folder in `home`: the default host's profile
    state_directory, so it is one folder per machine whatever PM_KIT_HOST says, and the folder the
    kit has always used (~/.claude: the machine lock's store, the installed lock tool)."""
    return os.path.join(home, default_profile(path).state_directory, *parts)
