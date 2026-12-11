"""The one Server over a kit tool module (docs/modules/kitmcp-design.md; docs/mcp-port.md "Shared
wiring and results"): JSON-RPC 2.0 over stdio through kitlib.mcpwire, one tool module per server.

A tool module holds:
  TOOLS          {name: (description, input schema)}
  READ_ONLY      True when no tool of the module writes (the tools' readOnlyHint)
  INSTRUCTIONS   the server's initialize instructions
  t_<name>(args, caller) -> payload     one handler per tool, raising ToolError to refuse

Server(name, module=None, environ=None, review=None, host=None, load_adapter=None) reads the
session name once, at start, from kitlib.host.sessionmark.SESSION_NAME_ENV (None when unset or
empty) and hands every handler a Caller(session, review, host, environ, readers): `review` is the
host's design review reader the entry passes in (docs/new-host.md `agent_review`; None: the host has
none), `host` the hosts.json name of the host whose entry serves it (None: the entry names none),
never read from PM_KIT_HOST, `environ` the Server's own (a write tool's role check reads the role
there, as the ceiling did), and `readers` the review host's readers the verdict queue asks
(kitlib.landing.queueing.host_readers over `load_adapter`, the entry's probe of the host's adapter
module, strict; None when the entry hands no loader). Making `readers` imports and loads nothing:
kitlib.landing.queueing is imported at its first ask, so a broken adapter never stops a server's
start. No tool takes a `session`, `role` or `branch` argument (docs/mcp-port.md "Invariants").

The session ceiling (docs/mcp-port.md "Invariants", "Fail closed"; grant check (c)): for a kit
write server (kitlib.host.content.WRITE_SERVERS) the session's role is read once, at start
(kitlib.backlog.policy.cli_role: its mark, else the owner unless it is unowned, then unlisted).
The owner, or a role whose role file lists the server's capability (KIT_SERVERS) or is
`capabilities: all` (kitlib.content.role_lists), gets the tools; any other role is listed none,
and every call is refused (`refused`). The read server has no ceiling.

Results (docs/mcp-port.md "Results"):
  ok       result(code, lines): {ok: true, code: the CLI's exit code, lines: its output}
  error    {ok: false, error: {code, message, field, instead}}, isError true. ToolError's own codes
           ('invalid', 'usage', 'refused', 'bad-checkout' ...), refusal(exc) for a kitlib
           refusal, 'internal' for an exception nothing maps. `instead` is '' when the source
           gives none. call never raises.

refusal(exc) -> ToolError or None    a kitlib refusal as its error code (message before
                                      "Instead:", instead after it)
row_refusal(row, environ)             the roles.py refusal of a row a handler checks itself
                                      (kit-records ledger_add, kit-land's verdict tools), or None
checkout(args, field)                the checkout argument: absolute, real path, a git work tree;
                                      its top level
main_checkout(args)                   that top level when it is the repository's main checkout
                                      (kit-coord's worktree tools, kit-land's land_submit and
                                      verdict tools); else bad-checkout

The worktree check of the tools that act on a branch's worktree (kit-coord's publish, kit-git):
host_name(caller)                     the host whose worktree folder they use: the entry's, else
                                      hosts.json's default; never PM_KIT_HOST
host_slug(main, path, field, host, instead)
                                      `path` when it is one folder directly in that host's worktree
                                      folder; another host's folder is refused by name (the owner's)
linked_worktree(args, host, what, tool, instead, field)
                                      (top, main) of a linked worktree in that folder; the main
                                      checkout is refused with kitlib.git.checkout.main_refusal's
                                      text, the CLI's own
"""
import collections
import os
import traceback

from kitlib import mcpwire
from kitlib.host import sessionmark
from kitlib.mcpwire import ToolError

SERVER_VERSION = '0.1.0'
PROTOCOLS = ('2025-06-18', '2025-03-26', '2024-11-05')    # newest first
UNKNOWN_TOOL = 'unknown_tool'

# What a handler gets of its caller: the session name, the host's design review reader, the
# host the entry serves, the Server's environment and the verdict queue's readers (module docstring).
Caller = collections.namedtuple('Caller', 'session review host environ readers', defaults=(None, None))


def split_instead(text):
    """(message, instead) of a refusal's text: the text before `Instead:` and the text after it
    ('' when it has none), each stripped."""
    head, _, tail = str(text).partition('Instead:')
    return head.strip(), tail.strip()


def tool_error(code, text, field=None):
    """A ToolError whose error carries `instead`, split out of `text` (split_instead)."""
    message, instead = split_instead(text)
    e = ToolError(code, message, field)
    e.error['instead'] = instead
    return e


def refusal(exc):
    """The ToolError a kitlib refusal maps to, or None when `exc` is none of them (an internal
    error). backlog Usage 'usage', NotFound 'not-found', Failure 'failed', any other Refusal
    'refused'; ledger Usage 'usage', Refused 'refused', Failed 'failed' (its warnings before its
    text); offer.PartitionError 'partition'; kitlib.config ConfigError 'refused' ("kit
    configuration: ..."); modulemap MapError 'failed' ("NOT CHECKED: ..."). backlog Ended is no
    refusal: its handler reports it as an ok result."""
    from kitlib.backlog import errors as berr
    from kitlib.backlog import offer as omod
    from kitlib.config import ConfigError
    from kitlib.ledger import errors as lerr
    from kitlib.modulemap import MapError
    if isinstance(exc, berr.Refusal):
        code = ('usage' if isinstance(exc, berr.Usage) else 'not-found' if isinstance(exc, berr.NotFound)
                else 'failed' if isinstance(exc, berr.Failure) else 'refused')
        return tool_error(code, exc)
    if isinstance(exc, lerr.Usage):
        return tool_error('usage', exc)
    if isinstance(exc, lerr.Refused):
        return tool_error('refused', exc)
    if isinstance(exc, lerr.Failed):
        return tool_error('failed', '; '.join(list(exc.warnings) + [str(exc)]))
    if isinstance(exc, omod.PartitionError):
        return tool_error('partition', 'the partition does not add up: %s' % exc)
    if isinstance(exc, ConfigError):
        return tool_error('refused', 'kit configuration: %s' % exc)
    if isinstance(exc, MapError):
        return tool_error('failed', 'NOT CHECKED: %s' % exc)
    return None


def row_refusal(row, environ):
    """The roles.py refusal of the row `row` for the session whose environment is `environ`
    (policy.role_refusal, the text policy.check raises for a backlog write); None when its role may
    take the row. A roles.py with no such row refuses every role (policy.refusal of no row: fail
    closed). For a row whose shared function checks no role: ledger_add's (the ledger, services,
    cannot import the backlog) and kit-land's verdict tools (verdict.py checks none)."""
    from kitlib.backlog import policy, roles
    return policy.role_refusal(policy.cli_role(environ), [n for n in (row,) if n in roles.ACTIONS], environ)


def checkout(args, field='checkout'):
    """The top level of the git work tree args[field] names: an absolute path, judged by its real
    path; else ToolError('bad-checkout', ..., field). F1's whole known-repository check
    (design decision 1: read tools; no known_repos lookup)."""
    from kitlib.git import repo
    path = args.get(field)
    if not isinstance(path, str) or not path.strip() or not os.path.isabs(path):
        raise ToolError('bad-checkout', '%s must be an absolute path to a checkout' % field, field)
    top, why = repo.toplevel(os.path.realpath(path))
    if top is None:
        raise ToolError('bad-checkout', why, field)
    return top


def main_checkout(args):
    """The top of args['checkout'] when it is the repository's main checkout; else bad-checkout."""
    from kitlib.git import repo
    top = checkout(args)
    if repo.classify(top).kind != repo.MAIN:
        raise ToolError('bad-checkout', '%s is not the main checkout: this tool acts from the main '
                        'checkout only' % top, 'checkout')
    return top


def host_name(caller):
    """The host whose worktree folder a tool uses: the entry's (Caller.host), else hosts.json's
    default; never PM_KIT_HOST. ToolError('refused') for a hosts.json that cannot answer."""
    from kitlib.host import registry
    try:
        return registry.host(caller.host).name if caller.host else registry.default()
    except (registry.RegistryError, StopIteration) as e:
        raise tool_error('refused', 'kit configuration: %s' % (str(e) or 'hosts.json marks no default host'))


def host_slug(main, path, field, host, instead):
    """`path` (absolute) as holders.canon gives it, when it is one folder directly in `host`'s
    worktree folder of the main checkout `main`; else ToolError('refused', ..., field). A path in
    another host's folder is refused by name: those trees are the owner's, and no route is named.
    Any other path gets `instead(target)` (an "Instead: ..." text, or '' for none)."""
    from kitlib.config import ConfigError, load
    from kitlib.host import registry
    from kitlib.worktree import hostdirs
    from kitlib.worktree.holders import canon
    if not isinstance(path, str) or not os.path.isabs(path):
        raise ToolError('bad-checkout', '%s must be an absolute path' % field, field)
    try:
        cfg = load(main)
        folder = hostdirs.folder(cfg, host)
        others = [f for f in hostdirs.folders(cfg) if canon(os.path.join(main, f)) != canon(os.path.join(main, folder))]
    except (ConfigError, registry.RegistryError) as e:
        raise tool_error('refused', 'kit configuration: %s' % e)
    target, parent = canon(path), canon(os.path.join(main, folder))
    if os.path.dirname(target) == parent and os.path.basename(target):
        return target
    named = next((f for f in others if os.path.dirname(target) == canon(os.path.join(main, f))
                  or target == canon(os.path.join(main, f))), None)
    if named:
        raise tool_error('refused', '%s is in %s, another host\'s worktree folder: those trees are the '
                         'owner\'s, and this server acts on %s only; nothing was changed'
                         % (path, named, folder), field)
    raise tool_error('refused', ('%s is not one folder directly in %s: this server acts on that folder\'s '
                                 'worktrees only; nothing was changed. %s'
                                 % (path, folder, instead(target))).strip(), field)


def linked_worktree(args, host, what, tool, instead, field='checkout'):
    """(top, main) for args[field] when it is a linked worktree directly in `host`'s worktree folder
    (host_slug); else ToolError. The main checkout is refused ('bad-checkout') with
    kitlib.git.checkout.main_refusal(top, what, tool, the .kit.json rule_pointer): `tool` is the CLI's
    name, so the text is the CLI's own (commit.py, sync_base.py)."""
    from kitlib.config import ConfigError, load
    from kitlib.git import checkout as gitcheckout
    from kitlib.git import repo
    top = checkout(args, field)
    place = repo.classify(top)
    if place.kind == repo.MAIN:
        try:
            pointer = load(top).section('checkout_guard').get('rule_pointer')
        except ConfigError:
            pointer = None
        raise ToolError('bad-checkout', gitcheckout.main_refusal(top, what, tool, pointer), field)
    if place.kind != repo.LINKED:
        raise ToolError('bad-checkout', '%s is not a linked worktree: %s is written in a branch\'s worktree'
                        % (top, what), field)
    main = repo.main_checkout_toplevel(top)
    if main is None:
        raise ToolError('bad-checkout', 'git cannot tell the main checkout of %s' % top, field)
    host_slug(main, top, field, host, instead)
    return top, main


def result(code, lines, **more):
    """The ok payload: the CLI's exit code and its lines (and any `more` keys)."""
    return dict({'ok': True, 'code': code, 'lines': list(lines)}, **more)


def _error(error):
    """The error payload of a ToolError's dict, `instead` always present."""
    return {'ok': False, 'error': dict({'instead': ''}, **error)}


def ceiling(name, environ, kit=None):
    """Why the session of `environ` may not use the kit server `name`, or None when it may (module
    docstring, "The session ceiling"). Always None for a server that is not a write server."""
    from kitlib.backlog import policy, roles
    from kitlib.host.content import KIT_SERVERS, WRITE_SERVERS
    if name not in WRITE_SERVERS:
        return None
    role = policy.cli_role(environ)
    if role == roles.OWNER:
        return None
    from kitlib import content, kitroot
    cap = KIT_SERVERS[name]
    if content.role_lists(role, cap, kit or kitroot.root()):
        return None
    return ('the kit MCP server %s is above this session\'s ceiling: the %s role\'s capabilities do not '
            'list %s (docs/mcp-port.md "Fail closed"). Instead: report the change to your caller; the '
            'kit read server\'s tools to look first' % (name, role or 'unlisted', cap))


def _readers(load_adapter):
    """Caller.readers over `load_adapter`: queueing.host_readers(load_adapter, strict=True), made
    at the first ask, so no server imports kitlib.landing at start (an edge the map has)."""
    made = []

    def readers(name):
        if not made:
            from kitlib.landing import queueing
            made.append(queueing.host_readers(load_adapter, strict=True))
        return made[0](name)
    return readers


class Server:
    """The tools of one kit server: `name` a kitlib.kitmcp.SERVERS name, `module` its tool module
    (default: that server's), `environ` where the session name and, for a write server, the role
    are read once (default os.environ), `review` the host's design review reader, `host` the
    entry's host, `load_adapter` the entry's loader of the review host's adapter module (the
    verdict queue's readers; module docstring)."""

    def __init__(self, name, module=None, environ=None, review=None, host=None, load_adapter=None):
        from kitlib import kitmcp
        self.name = name
        self.tools = module if module is not None else kitmcp.tool_module(name)
        env = os.environ if environ is None else environ
        readers = _readers(load_adapter) if load_adapter is not None else None
        self.caller = Caller(env.get(sessionmark.SESSION_NAME_ENV) or None, review, host, env, readers)
        self.refused = ceiling(name, env)
        self.info = {'name': name, 'version': SERVER_VERSION, 'protocols': PROTOCOLS,
                     'instructions': self.tools.INSTRUCTIONS}

    def tool_list(self):
        if self.refused:
            return []
        read_only = bool(self.tools.READ_ONLY)
        return [{'name': n, 'description': d, 'inputSchema': s,
                 'annotations': {'readOnlyHint': read_only, 'destructiveHint': not read_only}}
                for n, (d, s) in self.tools.TOOLS.items()]

    def known(self, name):
        return isinstance(name, str) and name in self.tools.TOOLS

    def call(self, name, args):
        """(payload, is_error) for one tool call. Never raises."""
        if not self.known(name):
            return _error({'code': UNKNOWN_TOOL, 'message': 'unknown tool %s' % (name,),
                           'field': 'name'}), True
        if self.refused:
            return _error(tool_error('refused', self.refused).error), True
        try:
            a = mcpwire.check_args(self.tools.TOOLS[name][1], args if args is not None else {})
            return getattr(self.tools, 't_' + name)(a, self.caller), False
        except ToolError as e:
            return _error(e.error), True
        except Exception as e:        # a kitlib refusal, or a bug that must not take the server down
            mapped = refusal(e)
            if mapped is not None:
                return _error(mapped.error), True
            return _error({'code': 'internal', 'message': '%s: %s' % (type(e).__name__, e),
                           'field': None, 'trace': traceback.format_exc(limit=5)}), True

    def handle(self, msg):
        """One JSON-RPC message (or a batch list) -> the response, or None for notifications."""
        return mcpwire.dispatch(self, msg, self.info)


serve = mcpwire.serve
