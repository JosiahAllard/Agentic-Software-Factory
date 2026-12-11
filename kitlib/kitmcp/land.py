"""The `kit-land` server's landing tools (docs/mcp-port.md "Servers and tools", F4; design table in
docs/modules/kitmcp-design.md): each calls the one kitlib function its CLI calls and returns the
CLI's lines and exit code (server.result). Above the read server's ceiling: only the owner and a
role whose capabilities list mcp-kit-land (the coordinator and the lander) get them
(server.ceiling). Claude only (the Codex entry refuses it).

  verdict_add    kitlib.landing.queueing.queue, as tools/verdict.py add (the session the server's)
  verdict_carry  kitlib.landing.queueing.carry, as tools/verdict.py carry
  land_submit    kitlib.landing.submit.submit_landing, then kitlib.coordstate.log.note_submit, as
                 tools/land.py --submit (never --wait-result: land_result is the wait)
  land_result    kitlib.landing.submit.result_of: a submitted landing's answer by its run id
  gate_run       kitlib.gate.detached.start_gate: a branch gate started detached
  gate_result    kitlib.gate.detached.gate_result_of: a started gate's answer by its run id

verdict_add, verdict_carry and land_submit take the main checkout (server.main_checkout); gate_run
a linked worktree directly in this host's worktree folder (server.linked_worktree: the main
checkout gets the CLI's own refusal). The result tools take only `run_id`, which the shared
function checks (result.RUN_ID): a malformed, unknown or pruned id is its USAGE result. Each
result waits at most detached.RESULT_WAIT_S, then answers PENDING (code 7); code 4 is both a
SUPERSEDED gate and a refusal, told apart by the first word. The verdict tools check the roles.py
row VERDICT_ROW themselves (server.row_refusal: verdict.py checks no role) and need the server's
session (PM_KIT_SESSION_NAME), the session a queued verdict names; no tool takes a session. The
review host's readers are the Caller's (Caller.readers); a Server given none refuses verdict_add
(code 2). The tool files are kitroot.tool's, the
kit this kitlib is in. Every shared call gets the Server's environment (Caller.environ).
"""
from kitlib.mcpwire import ToolError

from .server import host_name, linked_worktree, main_checkout, result, row_refusal, tool_error

READ_ONLY = False
INSTRUCTIONS = ('The kit\'s landing tools (docs/mcp-port.md F4): queue and carry a verdict, submit a '
                'landing, start a branch gate, and read either result by its run id. The verdict and '
                'submit tools take the main checkout as `checkout`, gate_run a linked worktree. '
                'Coordinator and lander only.')

VERDICT_ROW = 'verdict-queue'
_MAIN = {'type': 'string', 'description': 'An absolute path to the repository\'s main checkout.'}
_LINKED = {'type': 'string', 'description': 'An absolute path to a linked worktree in this host\'s '
                                           'worktree folder.'}
_RESULT = (' Waits at most 10 s, then answers PENDING (code 7): call it again. A run id is readable '
           'for 14 days, then pruned. Code 4 is a SUPERSEDED run or a refusal: the first word says '
           'which.')


def _obj(props, required=(), checkout=None):
    props = dict({'checkout': checkout}, **props) if checkout else dict(props)
    required = (['checkout'] if checkout else []) + list(required)
    return {'type': 'object', 'properties': props, 'required': required, 'additionalProperties': False}


def _d(text):
    return {'type': 'string', 'description': text}


def _a(text):
    return {'type': 'array', 'items': {'type': 'string'}, 'description': text}


_ADD = {'branch': _d('The branch reviewed.'),
        'tip': _d('The full hash reviewed: the branch\'s head now.'),
        'verdict': _d('LAND or "LAND WITH FOLLOW-UP".'),
        'risk': _d('Low, Medium or High.'),
        'reviewer': _d('The reviewer\'s agent type.'),
        'reviewer_model': _d('The reviewer\'s model.'),
        'reviewer_id': _d('The reviewer\'s agent id.'),
        'author': _d('The commit author and agent type.'),
        'range': _d('The range reviewed, BASE..TIP.'),
        'records': _a('The backlog records the branch carries (--record).'),
        'follow_ups': _a('The open records for the unmet part of a LAND WITH FOLLOW-UP (--follow-up).')}
_RUN_ID = {'run_id': _d('The run id the start or submission named (16 hex digits).')}

# name -> (description, input schema)
TOOLS = {
    'verdict_add': ('Queue a reviewed branch at its tip (verdict.py add), with this server\'s session as '
                    'the coordinator session, after reading the review.',
                    _obj(_ADD, [k for k in _ADD if k not in ('records', 'follow_ups')], _MAIN)),
    'verdict_carry': ('Move a queued verdict to the branch\'s head after a main sync (verdict.py carry).',
                      _obj({'branch': _d('The queued branch.')}, ['branch'], _MAIN)),
    'land_submit': ('Submit the landing of a branch, or a batch, detached (land.py --submit): the '
                    'SUBMITTED line names its run id. It can take about 15 s (the claim wait) and '
                    'never waits for the landing: land_result does.',
                    _obj({'branches': _a('The branches to land, one or more (a batch).'),
                          'expect_tips': _a('The tip of each branch, in the same order (--expect-tip).'),
                          'reviewed_by': _a('The reviewer id of each branch\'s queued verdict, in the '
                                            'same order (--reviewed-by).'),
                          'expect_main': _d('The main the landing was planned on (--expect-main).'),
                          'summary': _d('The merge title after "Merge <branch>: " (--summary).'),
                          'wait': {'type': 'integer', 'description': 'Seconds, 0 or more, to wait for '
                                   'the turn and the lock (--wait; default "landing".wait_s).'},
                          'log_dir': _d('Where the merged gate\'s logs go (--log-dir).'),
                          'fresh': {'type': 'boolean', 'description': 'Reuse no step from the branch '
                                    'gate (--fresh).'},
                          'keep_branch': {'type': 'boolean', 'description': 'Keep the remote branch, '
                                          'the worktree and the local branch (--keep-branch).'}},
                         ['branches', 'expect_tips', 'reviewed_by'], _MAIN)),
    'land_result': ('A submitted landing\'s answer by its run id: the lines land.py --wait-result '
                    'gives, RESULT per branch, and its exit code.' + _RESULT, _obj(_RUN_ID, ['run_id'])),
    'gate_run': ('Start the branch gate of a linked worktree detached (gate.py -C <checkout>): the '
                 'STARTED line names its run id. The start itself can take a few seconds on Windows.',
                 _obj({}, (), _LINKED)),
    'gate_result': ('A started gate\'s answer by its run id: its RESULT lines and exit code.' + _RESULT,
                    _obj(_RUN_ID, ['run_id'])),
}


def _outcome(outcome):
    return result(outcome.code, outcome.lines)


def _strings(args, *fields):
    for k in fields:
        if not all(isinstance(v, str) for v in args.get(k) or ()):
            raise ToolError('invalid', '%s must be an array of strings' % k, k)


def _queue_place(args, caller):
    """(top, common_dir, why) for a verdict tool once its row and session hold (else a refusal):
    common_dir None, with git's why, when it has no repository."""
    from kitlib.git import repo
    why = row_refusal(VERDICT_ROW, caller.environ)
    if why:
        raise tool_error('refused', why)
    if not caller.session:
        raise tool_error('refused', 'this server has no session (PM_KIT_SESSION_NAME): a queued verdict '
                         'names the coordinator session that queued it; nothing was written')
    top = main_checkout(args)
    return (top,) + tuple(repo.common_dir(top))


def _no_repo(top, why):
    """verdict.py's NOT DONE for a checkout with no repository (exit 1)."""
    return result(1, ['NOT DONE: no git repository at %s: %s' % (top, why)])


def t_verdict_add(args, caller):
    from kitlib.landing import queueing
    _strings(args, 'records', 'follow_ups')
    top, common_dir, why = _queue_place(args, caller)
    if not common_dir:
        return _no_repo(top, why)
    if caller.readers is None:      # an entry that passed no load_adapter: no review evidence read
        return result(2, ['REFUSED: this server was built with no review host readers (its entry '
                          'passed no adapter loader), so the review cannot be checked; nothing was '
                          'queued'])
    entry = {k: args[k] for k in ('branch', 'tip', 'verdict', 'risk', 'reviewer', 'reviewer_model',
                                  'reviewer_id', 'author', 'range')}
    entry.update(session=caller.session, records=list(args.get('records') or []))
    return _outcome(queueing.queue(top, common_dir, entry, list(args.get('follow_ups') or []),
                                   caller.readers))


def t_verdict_carry(args, caller):
    from kitlib.landing import queueing
    top, common_dir, why = _queue_place(args, caller)
    if not common_dir:
        return _no_repo(top, why)
    return _outcome(queueing.carry(top, common_dir, args['branch']))


def t_land_submit(args, caller):
    from kitlib import kitroot
    from kitlib.coordstate import log as coordlog
    from kitlib.landing import submit
    _strings(args, 'branches', 'expect_tips', 'reviewed_by')
    top = main_checkout(args)
    branches, tips, reviewed_by = args['branches'], args['expect_tips'], args['reviewed_by']
    if not branches:                # land.py's own checks before it calls, in its order
        raise ToolError('usage', 'name the branch to land (or several: a batch)', 'branches')
    if not tips:
        raise ToolError('usage', 'one expect_tip per branch is required', 'expect_tips')
    if args.get('wait') is not None and args['wait'] < 0:
        raise ToolError('usage', 'wait is 0 or more seconds', 'wait')
    out = submit.submit_landing(top, kitroot.tool('land'), branches, tips, reviewed_by,
                                expect_main=args.get('expect_main'), summary=args.get('summary'),
                                fresh=bool(args.get('fresh')), keep_branch=bool(args.get('keep_branch')),
                                wait=args.get('wait'), log_dir=args.get('log_dir'), wait_result=False,
                                environ=caller.environ)
    coordlog.note_submit(out, branches, tips, reviewed_by, environ=caller.environ)  # docs/coord-state.md
    return _outcome(out)


def t_land_result(args, caller):
    from kitlib.landing import submit
    return _outcome(submit.result_of(args['run_id']))


def _gate_instead(target):
    return ''


def t_gate_run(args, caller):
    from kitlib import kitroot
    from kitlib.gate import detached
    top, _ = linked_worktree(args, host_name(caller), 'a branch gate', 'gate.py', _gate_instead)
    return _outcome(detached.start_gate(top, kitroot.tool('gate'), environ=caller.environ))


def t_gate_result(args, caller):
    from kitlib.gate import detached
    return _outcome(detached.gate_result_of(args['run_id']))
