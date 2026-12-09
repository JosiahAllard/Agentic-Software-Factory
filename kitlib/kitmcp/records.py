"""The `kit-records` server's backlog and ledger writes (docs/mcp-port.md "Grants and the shared
operation", F2; design table in docs/modules/kitmcp-design.md): each backlog tool is one
tools/backlog.py write verb, run through kitlib.backlog.write, the one write sequence the CLI runs
too, so the role check, the plan, its refusals and the audit line are the CLI's. It returns the
CLI's lines (the audit step's NOTE or WARNING last) and exit code 0 (server.result); a refusal is
an error result (server.refusal: usage, not-found, failed, refused).

  backlog_add, backlog_pull, backlog_set, backlog_block, backlog_unblock, backlog_release,
  backlog_close, backlog_retire, ledger_add

ledger_add is `ledger.py add` through kitlib.ledger.write (rule_change, add_entry), with the
CLI's lines (the id, each `warning:`, `commit <sha>`, the push line) and no `when` or host: the
commit's host is the entry's (Caller.host), else PM_KIT_HOST, else the hosts.json default. Its
role check is the roles.py `ledger-add` row (the leads), made here before anything is read; the
ledger CLI checks no role. Known limit: the role is the mark of the session that started the
server, so a subagent of a coordinator session whose role lists mcp-kit-records (a builder, the
docs writer) passes as the coordinator.

Each takes `checkout` (an absolute path to any checkout; the record store is the one backlog.py
-C <checkout> opens, and the branch the checkout's own: no `--as`) and the verb's own words
(kitlib.backlog.policy.VERB_FIELDS, required as there); `backlog_set` takes the pricing fields
`priority`, `priority_by` and `effort` (policy.SET_FIELDS) and `add_scope` and `drop_scope` beside
them. The store is fetched first, as the CLI does. Identity is the server's (docs/mcp-port.md
"Invariants"): the role is the session's mark (policy.cli_role over the Server's environment,
Caller.environ: read by the ceiling at start and by the check on each call), the session the server's
PM_KIT_SESSION_NAME; no tool takes a role, session or branch.
A row only the owner may take (policy.top_only) is refused on this path for every caller, the
owner included (write.run, via MCP); the guard refuses a subagent's such call before it runs
(kitlib.guard.rolepolicy.kit_grant). Above the read server's ceiling: the owner and a role whose
capabilities list mcp-kit-records (or are `capabilities: all`) get the tools (server.ceiling).
Nothing here prints: stdio is the wire.
"""
from kitlib.mcpwire import ToolError

from .server import checkout, result, tool_error

READ_ONLY = False
INSTRUCTIONS = ('The kit\'s backlog record writes (docs/mcp-port.md F2): add, pull, set, block, unblock, '
                'release, close and retire, each as backlog.py runs it (the same role check, refusals and '
                'audit line), and ledger_add, as ledger.py add runs it (the roles.py ledger-add row, '
                'read from the mark of the session that started this server: the coordinator and the '
                'owner, and so a subagent of a coordinator session too). Each takes `checkout`, an absolute path to a checkout. Rows only the owner may '
                'take are refused here for everyone.')

# The tools, in order: backlog_<verb>, then ledger_add.
VERBS = ('add', 'pull', 'set', 'block', 'unblock', 'release', 'close', 'retire')
LEDGER_ROW = 'ledger-add'       # the kitlib/backlog/roles.py row ledger_add's caller must be allowed

_CHECKOUT = {'type': 'string', 'description': 'An absolute path to a checkout of the repository.'}


def _d(text):
    return {'type': 'string', 'description': text}


def _list(text):
    return {'type': 'array', 'items': {'type': 'string'}, 'description': text}


# Each word's schema, as backlog.py's option says it; (verb, word) first, then the word alone.
_WORDS = {
    'summary': _d('At most 120 characters (--summary).'),
    'found_on': _d('The branch the finding was made on, or none (--found-on).'),
    'why_not_folded': _d('Why the finding is not fixed on that branch (--why-not-folded).'),
    'scope': _list('The paths the work touches (--scope, each).'),
    'uses': _list('A resource .kit.json declares that the record needs while pulled (--uses, each).'),
    'effort': _d('s, m or l (--effort).'),
    'ref': _d('A reference (--ref).'),
    'reopen': {'type': 'boolean', 'description': 'Reopen an ended id (--reopen).'},
    'body': _d('The record body: what the summary leaves out (the text --body-file reads).'),
    'reason': _d('Why (--reason).'),
    'owner_ask': _d('What the owner is asked, citing the hub id (--owner-ask).'),
    'until': _d('The condition that ends the hold, with one blocker (--until).'),
    'blocker': _d('A record blocked on item:<id> that this pull is for (--blocker).'),
    'design': {'type': 'boolean', 'description': 'A design pull: it claims no scope until the branch '
               'pulls it again (--design).'},
    'why': _d('Why (--why).'),
    ('block', 'on'): _list('The blockers to add (--on, each).'),
    ('unblock', 'on'): _d('The blocker to clear; none: every one (--on).'),
    ('set', 'priority'): {'type': 'integer', 'description': 'The priority, 1-5 (--priority).'},
    ('set', 'priority_by'): {'type': 'string', 'enum': ['owner', 'agent'],
                             'description': 'Who set the priority (--priority-by); the role check judges it.'},
    ('set', 'effort'): _d('s, m or l (--effort).'),
    ('set', 'add_scope'): _list('Paths to add to the scope, keeping the rest (--add-scope, each).'),
    ('set', 'drop_scope'): _list('Paths to remove from the scope, keeping the rest (--drop-scope, each).'),
}

_SAYS = {
    'add': 'File a new backlog record (backlog.py add).',
    'pull': 'Pull a record onto the checkout\'s branch (backlog.py pull).',
    'set': 'Set a record\'s priority, scope edits or body (backlog.py set).',
    'block': 'Block a record on one or more blockers (backlog.py block).',
    'unblock': 'Clear a record\'s blocker, or every one (backlog.py unblock).',
    'release': 'Give up the checkout branch\'s pull of a record (backlog.py release).',
    'close': 'Close a record (backlog.py close).',
    'retire': 'Retire a record (backlog.py retire).',
}


def _schema(verb):
    from kitlib.backlog import policy
    required, optional = policy.VERB_FIELDS[verb]
    names = list(required) + list(optional)
    if verb == 'set':
        names = list(policy.SET_PARAMS) + names
    props = {'checkout': _CHECKOUT, 'id': _d('The record id.')}
    for name in names:
        props[name] = _WORDS.get((verb, name)) or _WORDS[name]
    return {'type': 'object', 'properties': props, 'required': ['checkout', 'id'] + list(required),
            'additionalProperties': False}


def _ledger_schema():
    from kitlib.ledger import fmt

    def flag(text):
        return {'type': 'boolean', 'description': text}
    props = {
        'checkout': {'type': 'string', 'description': 'An absolute path to a checkout: the ledger files '
                     'the machine config names for it, and the linked worktree a repo\'s own rulings/ '
                     'must be written in.'},
        'repo': _d('One of the machine config ledger_repos (the one-file ledger: also `all`) (--repo).'),
        'prov': {'type': 'string', 'enum': list(fmt.PROVS), 'description': 'The provenance (--prov).'},
        'q': _d('The question (--q).'),
        'a': _d('The answer (--a).'),
        'decides': _d('What it decides (--decides).'),
        'source': _d('Where it was decided (--source).'),
        'supersedes': _d('The id it supersedes, or - (--supersedes; default -).'),
        'rule': _d('Also set rule KEY (<topic-slug>.<slug>) in the repo\'s rulebook, citing this entry; '
                   'needs topic and checked (--rule).'),
        'topic': _d('The rule\'s `##` heading in the rulebook (--topic).'),
        'rule_text': _d('The rule\'s text (default: decides) (--rule-text).'),
        'book': _d('With rule: write this rulebook (`all`: the shared one, or an existing book) instead '
                   'of the one repo maps to (--book).'),
        'checked': _d('The `checked:` hash ledger.py conflicts printed (--checked).'),
        'commit': flag('Commit the ledger file (and the rulebook a rule change writes) after the write '
                       '(--commit).'),
        'push': flag('Implies commit, then push the branch to repo.remote (--push).'),
        'title': _d('The commit subject summary (default: the start of decides) (--title).'),
        'branch_ok': flag('Allow commit off the main branch (--branch-ok).'),
        'model': _d('The model named in the Co-Authored-By trailer (--model; default: the server\'s '
                    'environment, as the CLI reads it).'),
    }
    return {'type': 'object', 'properties': props,
            'required': ['checkout', 'repo', 'prov', 'q', 'a', 'decides', 'source'],
            'additionalProperties': False}


# name -> (description, input schema)
TOOLS = {'backlog_' + verb: (_SAYS[verb], _schema(verb)) for verb in VERBS}
TOOLS['ledger_add'] = ('Append one rulings-ledger entry, with its rule change and commit when asked '
                       '(ledger.py add). The roles.py ledger-add row: the coordinator and the owner '
                       '(by the session that started this server).', _ledger_schema())


def _strings(args):
    """ToolError('invalid') for an array argument with an item that is not a string."""
    for key, value in args.items():
        if isinstance(value, list) and not all(isinstance(v, str) for v in value):
            raise ToolError('invalid', '%s must be an array of strings' % key, key)


def _write(verb, args, caller):
    """The write `verb` with `args`: the request (policy.request_of) and its own checks
    (write.inputs) before the store is opened and fetched, then write.run with `via` MCP."""
    from kitlib.backlog import opener, policy, write
    from kitlib.worktree import quiet as wquiet
    _strings(args)
    req = policy.request_of(verb, args)
    write.inputs(req)
    top = checkout(args)
    ctx = opener.open_for(top, fetch=True, session=caller.session, branch=None, probes=wquiet.PROBES)
    out = write.run(ctx, req, via=write.MCP, environ=caller.environ)
    return result(0, list(out.lines) + (['%s: %s' % out.said] if out.said else []))


def t_backlog_add(args, caller):
    return _write('add', args, caller)


def t_backlog_pull(args, caller):
    return _write('pull', args, caller)


def t_backlog_set(args, caller):
    return _write('set', args, caller)


def t_backlog_block(args, caller):
    return _write('block', args, caller)


def t_backlog_unblock(args, caller):
    return _write('unblock', args, caller)


def t_backlog_release(args, caller):
    return _write('release', args, caller)


def t_backlog_close(args, caller):
    return _write('close', args, caller)


def t_backlog_retire(args, caller):
    return _write('retire', args, caller)


def _ledger_refusal(environ):
    """The roles.py refusal of the `ledger-add` row for the session whose environment is `environ`
    (policy.role_refusal, the text policy.check raises for a backlog write); None when its role may
    take the row. A roles.py with no such row refuses every role (policy.refusal of no row: fail
    closed). The check is here, not in kitlib.ledger.write.add_entry: the ledger (services) cannot
    import the backlog (work)."""
    from kitlib.backlog import policy, roles
    return policy.role_refusal(policy.cli_role(environ), [n for n in (LEDGER_ROW,) if n in roles.ACTIONS],
                               environ)


def t_ledger_add(args, caller):
    """ledger.py add: the role check (the `ledger-add` row), then the rule's words
    (write.rule_change), then kitlib.ledger.write.add_entry with `here` the checkout. The host for
    the commit trailer is the entry's (Caller.host; Claude's entry passes none; the Codex entry passes
    `codex`), else PM_KIT_HOST
    in the server's environment, else the hosts.json default (registry.choose); a name hosts.json
    lacks is usage."""
    from kitlib.host import registry
    from kitlib.ledger import views
    from kitlib.ledger import write as lwrite
    from kitlib.ledger.errors import Usage
    text = _ledger_refusal(caller.environ)
    if text:
        raise tool_error('refused', text)
    top = checkout(args)
    found, repos = views.ledger_files(top)
    rule = lwrite.rule_change(found.rules, args.get('rule'), args.get('topic'), args.get('rule_text'),
                              args.get('checked'), args.get('book'))
    commit = None
    if args.get('commit') or args.get('push'):
        try:
            host = registry.choose(caller.host, caller.environ)
        except registry.RegistryError as e:
            raise Usage('host: %s' % e) from None
        commit = lwrite.Commit(bool(args.get('push')), args.get('title'), bool(args.get('branch_ok')),
                               args.get('model'), host)
    entry = lwrite.Entry(args['repo'], args['prov'], args['q'], args['a'], args['decides'], args['source'],
                         args.get('supersedes') or '-')
    got = lwrite.add_entry(found, repos, entry, here=top, rule=rule, commit=commit)
    lines = [got.id] + ['warning: %s' % w for w in got.warnings]
    if got.sha is not None:
        lines.append('commit %s' % got.sha)
    if got.pushed is not None:
        lines.append(got.pushed)
    return result(0, lines)
