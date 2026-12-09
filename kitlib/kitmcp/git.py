"""The `kit-git` server's builder tools (docs/mcp-port.md "Servers and tools", F8; design table in
docs/modules/kitmcp-design.md): a builder's commit and base sync, each through the one kitlib
function its CLI calls, returning the CLI's lines and exit code (server.result). Above the read
server's ceiling: only the owner and a role whose capabilities list mcp-kit-git get them
(server.ceiling); the guard's kit-git arm (kitlib.guard.rolepolicy.kit_grant) refuses a no-edit
role and a checkout that is not this session's worktree or a sibling of it.

  commit     kitlib.commit.run.commit, as tools/commit.py (no --owner-authored, --owner-approved,
             --lander-main-checkout, --body-file or --host: those are the owner's, the lander's or
             the CLI's)
  sync_base  kitlib.syncbase.sync, as tools/sync_base.py --no-wait (no --host). The call is
             synchronous: up to syncbase.FETCH_TIMEOUT for the fetch and MERGE_TIMEOUT for the
             merge, then the doc budget

Each takes `checkout`, a linked worktree directly in this host's worktree folder
(server.linked_worktree); the main checkout is refused with the CLI's own text. The host (the
trailer's provider) is the entry's (Caller.host), else PM_KIT_HOST in the server's environment,
else hosts.json's default (registry.choose), and the model variable is read from the server's
environment, as the CLI reads its own. The session is the server's, never an argument.
"""
from kitlib.mcpwire import ToolError

from .server import host_name, linked_worktree, result

READ_ONLY = False
INSTRUCTIONS = ('A builder\'s git writes (docs/mcp-port.md F8): commit and sync_base, each as its CLI runs '
                'it (the same checks, refusals and trailers). Each takes `checkout`, an absolute path to '
                'the session\'s linked worktree.')

_CHECKOUT = {'type': 'string', 'description': 'An absolute path to a linked worktree of the repository.'}
_MODEL = {'type': 'string', 'description': 'The model name for the Co-Authored-By trailer (else the host\'s '
                                          'model variable in the server\'s environment).'}


def _obj(props, required=()):
    return {'type': 'object', 'properties': dict({'checkout': _CHECKOUT}, **props),
            'required': ['checkout'] + list(required), 'additionalProperties': False}


def _d(text):
    return {'type': 'string', 'description': text}


# name -> (description, input schema)
TOOLS = {
    'commit': ('Commit the named paths in a linked worktree (commit.py -C <checkout> -m <subject> '
               '<paths>), with the trailers commit.py writes.',
               _obj({'subject': _d('The commit subject (-m).'),
                     'paths': {'type': 'array', 'items': {'type': 'string'},
                               'description': 'The paths to commit, each named explicitly.'},
                     'body': _d('The commit body (-b).'),
                     'model': _MODEL,
                     'allow_empty': {'type': 'boolean',
                                     'description': 'With no paths, commit only the message and its '
                                                    'trailers (--allow-empty).'}},
                    ['subject', 'paths'])),
    'sync_base': ('Merge the named base commit into a linked worktree (sync_base.py -C <checkout> '
                  '<target> --no-wait): it never waits for a landing in flight.',
                  _obj({'target': _d('The base commit hash the coordinator named.'),
                        'model': _MODEL,
                        'base': _d('The base branch, when it is not the work base.')},
                       ['target'])),
}


def _provider(caller):
    """The trailer's host: registry.choose over the entry's host and the server's environment."""
    from kitlib.host import registry
    try:
        return registry.choose(caller.host, caller.environ)
    except registry.RegistryError as e:
        raise ToolError('usage', 'host: %s' % e) from None


def _no_route(target):
    """A checkout outside this host's worktree folder has no route here: the message names the folder."""
    return ''


def _worktree(args, caller, what, tool):
    """The top of args['checkout'] (server.linked_worktree; `tool` names the CLI in its main-checkout
    text)."""
    return linked_worktree(args, host_name(caller), what, tool, _no_route)[0]


def _outcome(outcome):
    return result(outcome.code, outcome.lines)


def t_commit(args, caller):
    from kitlib.commit import run as C
    top = _worktree(args, caller, 'a commit', 'commit.py')
    return _outcome(C.commit(C.request(top, args['subject'], args['paths'], b=args.get('body') or '',
                                       model=args.get('model'), provider=_provider(caller),
                                       allow_empty=bool(args.get('allow_empty')), cwd=top,
                                       env=caller.environ)))


def t_sync_base(args, caller):
    from kitlib import syncbase
    top = _worktree(args, caller, 'a merge', 'sync_base.py')
    return _outcome(syncbase.sync(top, args['target'], args.get('model'), args.get('base'), wait=False,
                                  provider=_provider(caller), env=caller.environ))

