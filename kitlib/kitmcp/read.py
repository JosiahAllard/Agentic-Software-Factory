"""The `kit` server's read tools (docs/mcp-port.md "Servers and tools", F1; design table in
docs/modules/kitmcp-design.md): each calls the kitlib function its CLI calls and returns the CLI's
lines and exit code (server.result). Open to every caller.

Read tools never fetch and never write: the backlog tools read the local copy of the store
(fetch=False), preflight has no --fetch, --write-state or --board, module_map_scope keeps no scope
record. Every tool takes `checkout`, an absolute path to a work tree of the repository
(server.checkout). The session is the server's (server.Server), never an argument; a branch looked
at is `ref`, never `branch`.

The shared functions are imported inside each handler, so the guard's import of TOOLS
(hosts/codex/adapter/policy.py kit_read_call) loads only this module and the two value lists.
"""
from kitlib import ledger
from kitlib.backlog import record as rmod
from kitlib.mcpwire import ToolError

from .server import checkout, result, tool_error

READ_ONLY = True
INSTRUCTIONS = ('The kit\'s read tools (docs/mcp-port.md): docs, code map, module scope, ledger, backlog, '
                'preflight, landed, review pack, branch overlap, worktree paths and the landing queue. Each '
                'takes `checkout`, an absolute path to a checkout, and returns the CLI\'s lines and exit code. '
                'Nothing here writes or fetches.')

_CHECKOUT = {'type': 'string', 'description': 'An absolute path to a checkout (any work tree of the repository).'}
_STR = {'type': 'string'}
_BOOL = {'type': 'boolean'}
_STRS = {'type': 'array', 'items': {'type': 'string'}}


def _obj(props, required=()):
    return {'type': 'object', 'properties': dict({'checkout': _CHECKOUT}, **props),
            'required': ['checkout'] + list(required), 'additionalProperties': False}


def _d(text):
    return dict(_STR, description=text)


# name -> (description, input schema); every tool reads
TOOLS = {
    'doc_find': ('The doc index entries matching a topic (doc_index.py --find).',
                 _obj({'words': _d('The topic words.')}, ['words'])),
    'doc_section': ('One doc section, found by its heading text, from any tracked .md (doc_index.py --section).',
                    _obj({'heading': _d('The heading text.'), 'doc': _d('Only this file (repo-relative).')},
                         ['heading'])),
    'doc_tools': ('The Tools section of the doc index (doc_index.py --tools).', _obj({})),
    'codemap': ('Where code lives (codemap.py): a folder\'s files, types and members by name, one file\'s '
                'types and members, or one Python function or class with line numbers.',
                _obj({'dir': _d('List this folder\'s files and their types.'),
                      'find': _d('Find types (substring) and members (exact) by name.'),
                      'file': _d('List one file\'s types and members.'),
                      'symbol': _d('Print one function or class (Class.method too).'),
                      'path': _d('With symbol: a file or folder to look in.')})),
    'module_map_scope': ('The changed modules and the modules they widen to (module_map.py --scope); keeps '
                         'no scope record.',
                         _obj({'base': _d('The rev the change is measured from (default: the main branch).')})),
    'ledger_rules': ('The rulebooks (ledger.py rules): a repo\'s (the shared one then its own), or all.',
                     _obj({'repo': _d('The checkout folder name whose rulebooks to show.'),
                           'all': dict(_BOOL, description='Every rulebook.'),
                           'sources': dict(_BOOL, description='Add each rule\'s log ids.'),
                           'topic': _d('Keep the rules whose heading, key or text holds this word.')})),
    'ledger_list': ('One line per ruling of a provenance since a day (ledger.py list).',
                    _obj({'prov': {'type': 'string', 'enum': list(ledger.PROVS)},
                          'since': _d('YYYY-MM-DD, inclusive.'),
                          'repo': _d('One repo\'s view.')}, ['prov', 'since'])),
    'ledger_show': ('One ledger entry by its id (ledger.py show).', _obj({'id': _d('The entry id.')}, ['id'])),
    'backlog_next': ('The startable backlog items offered to this session (backlog.py next), from the local '
                     'copy of the store.',
                     _obj({'all': dict(_BOOL, description='Every startable item, no cap.'),
                           'cap': {'type': 'integer', 'description': 'At most this many (>= 1).'},
                           'with': dict(_STRS, description='Record ids to offer with the rest.')})),
    'backlog_show': ('One backlog record (backlog.py show).', _obj({'id': _d('The record id.')}, ['id'])),
    'backlog_find': ('Backlog records whose id, summary or body holds the text, any case (backlog.py find).',
                     _obj({'text': _d('The text to look for.')}, ['text'])),
    'backlog_list': ('Backlog records by filter (backlog.py list).',
                     _obj({'orphans': _BOOL, 'blocked': _BOOL, 'on': _STR, 'needs_priority': _BOOL,
                           'status': {'type': 'string', 'enum': list(rmod.STATES)}, 'area': _STR})),
    'preflight': ('A session\'s first look at its checkout (preflight.py), never fetching: the short report, '
                  'or every check with full.',
                  _obj({'base': _d('The base revision (default: the configured or guessed base branch).'),
                        'full': dict(_BOOL, description='Every check.')})),
    'landed': ('Has this branch (or commit) landed (landed.py)?', _obj({'ref': _d('The branch or commit.')}, ['ref'])),
    'review_pack': ('Everything a reviewer or lander needs about a branch (review_pack.py).',
                    _obj({'ref': _d('The branch to review.'),
                          'base': _d('The base branch (default: docs/gate-run.md "Default base").'),
                          'diff': _d('Only this file\'s merge-base diff.')}, ['ref'])),
    'branch_overlap': ('The files each unmerged branch changed that are in a set (branch_overlap.py): the set is '
                       'files, or the files ref changed since its merge base.',
                       _obj({'files': dict(_STRS, description='Repo-relative paths; a trailing /** is a prefix.'),
                             'ref': _d('A branch: its changed files are the set.'),
                             'base': _d('The base rev (default: the configured main branch).')})),
    'worktree_paths': ('Whether this linked worktree may write each path, and its resolved form '
                       '(worktree_paths.py); a refused path is a REFUSED line and code 2.',
                       _obj({'paths': dict(_STRS, description='Paths, relative ones joined to the checkout.')},
                            ['paths'])),
    'land_queue': ('The landing lock\'s holder and the landings in the machine lock\'s queue (land.py --queue).',
                   _obj({})),
}


def _lines():
    lines = []
    return lines, lines.append


def _strings(args, field):
    v = args.get(field)
    if v is not None and not all(isinstance(x, str) for x in v):
        raise ToolError('invalid', '%s must be an array of strings' % field, field)
    return v


def _rev(args, field, required=False):
    """args[field], refused as a usage error when it is empty or starts with `-`."""
    from kitlib.git import refs
    v = args.get(field)
    if v is None and not required:
        return None
    why = refs.bad_rev(v.strip() if isinstance(v, str) else v)
    if why:
        raise ToolError('usage', '%s: %s' % (field, why), field)
    return v.strip()


# ------------------------------------------------------------------ docs and code
def _doc(args, **mode):
    from kitlib.docs import index
    top = checkout(args)
    lines, out = _lines()
    return result(index.run(top, out, **mode), lines)


def t_doc_find(args, caller):
    if not args['words'].strip():
        raise ToolError('usage', 'words needs a topic', 'words')
    return _doc(args, find=args['words'])


def t_doc_section(args, caller):
    return _doc(args, section=args['heading'], doc=args.get('doc'))


def t_doc_tools(args, caller):
    return _doc(args, tools=True)


def t_codemap(args, caller):
    from kitlib.docs import codemap
    if args.get('path') and not args.get('symbol'):
        raise ToolError('usage', 'a path needs symbol', 'path')
    top = checkout(args)
    lines, out = _lines()
    return result(codemap.run(top, out, dir=args.get('dir'), find=args.get('find'), file=args.get('file'),
                              symbol=args.get('symbol'), path=args.get('path')), lines)


def t_module_map_scope(args, caller):
    from kitlib.config import load as load_config
    from kitlib.modulemap import check
    base = _rev(args, 'base')
    top = checkout(args)
    got = check.run(top, load_config(top), 'scope', base_rev=base)
    return result(got.code, got.lines)


# ------------------------------------------------------------------ ledger
def _ledger(args):
    from kitlib.ledger import views
    found, _ = views.ledger_files(checkout(args))
    return views, found


def t_ledger_rules(args, caller):
    views, found = _ledger(args)
    lines, warnings, code = views.rules_lines(found, repo=args.get('repo'), every=bool(args.get('all')),
                                              sources=bool(args.get('sources')), topic=args.get('topic'))
    return result(code, lines, warnings=list(warnings))


def t_ledger_list(args, caller):
    views, found = _ledger(args)
    return result(0, views.list_lines(found, repo=args.get('repo'), prov=args['prov'], since=args['since']))


def t_ledger_show(args, caller):
    views, found = _ledger(args)
    return result(0, views.show_block(found, args['id']).splitlines())


# ------------------------------------------------------------------ backlog
def _backlog(args, session, verb, show):
    """Open the store as tools/backlog.py does for a read verb, with the server's session, no `--as`
    (the checkout's own branch), no fetch and the worktree probes; `show(views, ctx, snap, out)`.
    Ended (a record a commit ended) is an ok result whose last line says so, as the CLI prints it."""
    from kitlib.backlog import opener, views
    from kitlib.backlog.errors import Ended
    from kitlib.worktree import quiet as wquiet
    top = checkout(args)
    lines, out = _lines()
    ctx = opener.open_for(top, fetch=False, session=session, branch=None, probes=wquiet.PROBES)
    snap, note = opener.load_for_read(ctx, verb)
    if note:
        out('NOTE: %s' % note)
    try:
        show(views, ctx, snap, out)
    except Ended as e:
        out('%s: %s' % (e.label, e))
    return result(0, lines)


def t_backlog_next(args, caller):
    seeds = _strings(args, 'with') or []
    return _backlog(args, caller.session, 'next', lambda v, ctx, snap, out: v.next_lines(
        ctx, snap, out, show_all=bool(args.get('all')), cap=args.get('cap'), seeds=seeds))


def t_backlog_show(args, caller):
    return _backlog(args, caller.session, 'show',
                    lambda v, ctx, snap, out: v.show_lines(ctx, snap, out, args['id']))


def t_backlog_find(args, caller):
    return _backlog(args, caller.session, 'find',
                    lambda v, ctx, snap, out: v.find_lines(ctx, snap, out, args['text']))


def t_backlog_list(args, caller):
    return _backlog(args, caller.session, 'list', lambda v, ctx, snap, out: v.list_lines(
        ctx, snap, out, orphans=bool(args.get('orphans')), blocked=bool(args.get('blocked')),
        on=args.get('on'), needs_priority=bool(args.get('needs_priority')), status=args.get('status'),
        area=args.get('area')))


# ------------------------------------------------------------------ branches and checkouts
def t_preflight(args, caller):
    from kitlib import kitroot
    from kitlib.config import load as load_config
    from kitlib.preflight import paths, report
    base = _rev(args, 'base')
    top = checkout(args)
    kit = kitroot.root()
    lines = report.report(top, load_config(top), kit, base=base, fetch=False, python=kitroot.python())
    shown = lines if args.get('full') else report.brief(lines, kit)
    return result(0, [paths.forward(line, top) for line in shown])


def t_landed(args, caller):
    import kitlib.landed as landed
    ref = _rev(args, 'ref', required=True)
    got = landed.look(checkout(args), ref)
    return result(got.code, got.lines)


def t_review_pack(args, caller):
    from kitlib import reviewpack
    ref = _rev(args, 'ref', required=True)
    base = _rev(args, 'base')
    got = reviewpack.pack(checkout(args), ref, base, args.get('diff'))
    return result(got.code, got.lines)


def t_branch_overlap(args, caller):
    from kitlib.worktree import overlap
    files = _strings(args, 'files')
    ref = _rev(args, 'ref')
    base = _rev(args, 'base')
    top, fail, why = overlap.work_tree(checkout(args))
    if fail == 'usage':
        raise ToolError('usage', why, 'checkout')
    if fail:
        return result(overlap.CANNOT, ['CANNOT ANSWER: %s' % why])
    try:
        got = overlap.look(top, files=files, branch=ref, base=base)
    except overlap.Usage as e:
        raise ToolError('usage', str(e))
    return result(got.code, got.lines)


def t_worktree_paths(args, caller):
    from kitlib.git import repo
    paths = _strings(args, 'paths')
    if not paths:
        raise ToolError('usage', 'paths needs at least one path', 'paths')    # the CLI's nargs='+'
    top = checkout(args)
    lines, code = [], 0
    for path in paths:
        try:
            lines.append(repo.check_write(path, top))
        except repo.WriteRefused as e:
            lines.append('REFUSED: %s. Nothing was written.' % e)
            code = 2
    return result(code, lines)


def t_land_queue(args, caller):
    """A REFUSED Outcome (the config, the lock's place or the queue unread) refuses the whole call."""
    from kitlib import gate
    from kitlib.landing import lander
    from kitlib.lock.store import Store
    top = checkout(args)
    lines, out = _lines()
    got = lander.queue(top, Store(say=out))
    if got.code == gate.REFUSED:
        text = '\n'.join(got.lines)
        raise tool_error('refused', text[len('REFUSED: '):] if text.startswith('REFUSED: ') else text)
    return result(got.code, lines + list(got.lines))
