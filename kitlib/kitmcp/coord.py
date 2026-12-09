"""The `kit-coord` server's coordinator tools (docs/mcp-port.md "Servers and tools", F3; design
table in docs/modules/kitmcp-design.md): each calls the kitlib function its CLI calls and returns
the CLI's lines and exit code (server.result). Above the read server's ceiling: only the owner and
a role whose capabilities list mcp-kit-coord get them (server.ceiling).

  worktree_new           kitlib.worktree.new.create, as tools/new_worktree.py (no --wait, no
                         --approval, no --host: the session's own host folder)
  worktree_remove        kitlib.worktree.remove.remove, as tools/worktree_remove.py's plain verb
  design_review_publish  kitlib.landing.verdicts.publish_design: the design review pointer, and
                         with `record` the approval on that backlog record (`design-approve`,
                         written as kit-records writes: this session, the role check, via MCP)

Each takes `checkout`. worktree_new and worktree_remove take the main checkout only; a target or
a published worktree is one folder directly in this host's worktree folder (_slug): never another
host's folder (refused by name: the owner's trees), a scratch tree, the main checkout or a path
below a worktree. This host is the entry's (Caller.host, else hosts.json's default), never
PM_KIT_HOST, so worktree_new makes its tree in that folder only. The session is the server's,
never an argument.
"""
import os

from kitlib.mcpwire import ToolError

from .server import checkout, result, tool_error

READ_ONLY = False
INSTRUCTIONS = ('The kit coordinator\'s tools (docs/mcp-port.md F3): make a worktree, remove a landed one, '
                'publish an approved design review. Each takes `checkout`, an absolute path; the worktree '
                'tools take the main checkout. Coordinator only.')

_CHECKOUT = {'type': 'string', 'description': 'An absolute path to a checkout of the repository.'}
_MAIN = {'type': 'string', 'description': 'An absolute path to the repository\'s main checkout.'}


def _obj(checkout_schema, props, required=()):
    return {'type': 'object', 'properties': dict({'checkout': checkout_schema}, **props),
            'required': ['checkout'] + list(required), 'additionalProperties': False}


def _d(text):
    return {'type': 'string', 'description': text}


# name -> (description, input schema)
TOOLS = {
    'worktree_new': ('Make the worktree for a new or existing branch in this host\'s worktree folder '
                     '(new_worktree.py, never waiting for a landing in flight).',
                     _obj(_MAIN, {'branch': _d('<area>/<slug>.'),
                                  'existing': {'type': 'boolean', 'description': 'Resume a branch that exists.'},
                                  'base': _d('Start a new branch from this branch or full commit hash.')},
                          ['branch'])),
    'worktree_remove': ('Remove a landed worktree that nothing holds, then delete its branch '
                        '(worktree_remove.py <path>).',
                        _obj(_MAIN, {'target': _d('An absolute path to a worktree directly in this host\'s '
                                                  'worktree folder.')}, ['target'])),
    'design_review_publish': ('Write the design review pointer (kit-design-review) of a linked worktree '
                              'after judging the review as the guard does (verdicts.publish_design); with '
                              '`record`, first write the approval onto that backlog record.',
                              _obj(_CHECKOUT, {'reviewer': _d('The design reviewer\'s agent id.'),
                                               'record': _d('The backlog record the branch holds, its '
                                                            '`## Design` the design file\'s text.')},
                                   ['reviewer'])),
}


def _main(args):
    """The top of args['checkout'] when it is the repository's main checkout; else bad-checkout."""
    from kitlib.git import repo
    top = checkout(args)
    if repo.classify(top).kind != repo.MAIN:
        raise ToolError('bad-checkout', '%s is not the main checkout: the worktree tools act from it' % top,
                        'checkout')
    return top


def _host(caller):
    """The host whose worktree folder these tools use: the entry's (Caller.host), else hosts.json's
    default; never PM_KIT_HOST. ToolError('refused') for a hosts.json that cannot answer."""
    from kitlib.host import registry
    try:
        return registry.host(caller.host).name if caller.host else registry.default()
    except (registry.RegistryError, StopIteration) as e:
        raise tool_error('refused', 'kit configuration: %s' % (str(e) or 'hosts.json marks no default host'))


def _slug(main, path, field, host, instead):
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


def _remove_instead(main):
    """The route for a remove target outside the worktree folders: worktree_remove.py, only for a
    tree git registers that is not the main checkout (the CLI's own checks then decide)."""
    from kitlib.git import repo
    from kitlib.worktree.holders import canon

    def instead(target):
        trees, _ = repo.worktrees(main)
        linked = [canon(t.path) for t in (trees or [])[1:]]
        if target in linked:
            return ('Instead: run worktree_remove.py %s from the main checkout; its own checks decide '
                    'whether a tree outside the worktree folder goes' % target)
        return ''
    return instead


def _publish_instead(target):
    from kitlib.landing import verdicts
    return verdicts.DESIGN_INSTEAD


def _outcome(outcome):
    return result(outcome.code, outcome.lines)


def t_worktree_new(args, caller):
    from kitlib.worktree import new
    top = _main(args)
    why = new.check_args(args['branch'], bool(args.get('existing')), args.get('base'))
    if why:
        raise ToolError('usage', why, 'branch')
    return _outcome(new.create(top, args['branch'], existing=bool(args.get('existing')),
                               base=args.get('base'), wait=False, host=_host(caller)))


def t_worktree_remove(args, caller):
    from kitlib.worktree import remove
    top = _main(args)
    return _outcome(remove.remove(top, _slug(top, args['target'], 'target', _host(caller),
                                             _remove_instead(top))))


def t_design_review_publish(args, caller):
    from kitlib.git import repo
    from kitlib.landing import verdicts
    top = checkout(args)
    place = repo.classify(top)
    if place.kind != repo.LINKED:
        raise ToolError('bad-checkout', '%s is not a linked worktree: a design review approves a branch\'s '
                        'worktree' % top, 'checkout')
    main = repo.main_checkout_toplevel(top)
    if main is None:
        raise ToolError('bad-checkout', 'git cannot tell the main checkout of %s' % top, 'checkout')
    _slug(main, top, 'checkout', _host(caller), _publish_instead)
    lines, why = verdicts.publish_design(top, args['reviewer'], caller.review, record=args.get('record'),
                                         session=caller.session, environ=caller.environ)
    if why:
        raise tool_error('refused', '%s; nothing was written. %s'
                         % (why, verdicts.design_instead(args.get('record'))))
    return result(0, lines)
