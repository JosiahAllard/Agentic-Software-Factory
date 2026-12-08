"""The one Server over a kit tool module (docs/modules/kitmcp-design.md; docs/mcp-port.md "Shared
wiring and results"): JSON-RPC 2.0 over stdio through kitlib.mcpwire, one tool module per server.

A tool module holds:
  TOOLS          {name: (description, input schema)}
  READ_ONLY      True when no tool of the module writes (the tools' readOnlyHint)
  INSTRUCTIONS   the server's initialize instructions
  t_<name>(args, caller) -> payload     one handler per tool, raising ToolError to refuse

Server(name, module=None, environ=None, review=None, host=None) reads the session name once, at
start, from kitlib.host.sessionmark.SESSION_NAME_ENV (None when unset or empty) and hands every
handler a Caller(session, review, host, environ): `review` is the host's design review reader the entry
passes in (docs/new-host.md `agent_review`; None: the host has none), `host` the hosts.json name of
the host whose entry serves it (None: the entry names none), never read from PM_KIT_HOST, and
`environ` the Server's own (a write tool's role check reads the role there, as the ceiling did). No tool takes a `session`, `role` or
`branch` argument (docs/mcp-port.md "Invariants").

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
checkout(args, field)                 the checkout argument: absolute, real path, a git work tree;
                                      its top level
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
# host the entry serves and the Server's environment (module docstring).
Caller = collections.namedtuple('Caller', 'session review host environ', defaults=(None,))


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


class Server:
    """The tools of one kit server: `name` a kitlib.kitmcp.SERVERS name, `module` its tool module
    (default: that server's), `environ` where the session name and, for a write server, the role
    are read once (default os.environ), `review` the host's design review reader, `host` the
    entry's host."""

    def __init__(self, name, module=None, environ=None, review=None, host=None):
        from kitlib import kitmcp
        self.name = name
        self.tools = module if module is not None else kitmcp.tool_module(name)
        env = os.environ if environ is None else environ
        self.caller = Caller(env.get(sessionmark.SESSION_NAME_ENV) or None, review, host, env)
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
