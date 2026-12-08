"""One backlog write, as both writers run it: tools/backlog.py and the kit-records MCP server
(kitlib.kitmcp.records; docs/mcp-port.md "Grants and the shared operation"). Each maps its own
input to a policy.Request, calls `inputs` before it opens the store (opener.open_for, which
fetches), then `run` on the opened Context, and shows Outcome.lines its own way.

  inputs(req)                 Usage for a request no plan should see: a required word of the
                              verb (policy.VERB_FIELDS) missing or blank, a word it does not
                              take, `block --on deliberate` with no reason
  run(ctx, req, *, via, environ, tree) -> Outcome(lines, change, tip, rows, said)
                              the role check (policy.check), for `via` MCP a refusal of every
                              row only the owner may take (the owner's own call included), the
                              plan (opener.planner), the store write, and the audit line (`via`
                              written into it). `lines`: what the CLI prints on standard output;
                              `said`: the audit step's (label, text), or None
  catch_up(ctx, req, *, environ, tree) -> (tip, stale)
                              `catch-up --apply`: its role check, then the commit
                              (store_folder.catch_up); `stale` the IndexStale it met, or None

`environ` and `tree` stand in for this process's own (os.environ, its ancestors) in the role
check. Errors are Usage, Refusal, NotFound and Failure (kitlib.backlog.errors), each as the plan
raises it. The audit module is imported only after a published write.
"""
import collections

from . import opener, policy
from . import record as rmod
from .errors import IndexStale, Refusal, Usage

CLI, MCP = 'cli', 'mcp'             # `via`: the writer (kitlib.backlog.audit writes it)

Outcome = collections.namedtuple('Outcome', 'lines change tip rows said')


def inputs(req):
    """Usage for a Request no plan should see (see the module doc), else None."""
    names = policy.verb_words(req.verb)
    odd = sorted(set(req.words) - set(names))
    if odd:
        raise Usage('`%s` takes no `%s`; its words are %s'
                    % (req.verb, '`, `'.join(odd), ', '.join(names) or 'none'))
    if req.verb not in policy.NO_ID and not _given(req.id):
        raise Usage('`%s` needs the record id' % req.verb)
    for name in policy.VERB_FIELDS[req.verb][0]:
        if not _given(req.words.get(name)):
            raise Usage('`%s` needs `%s`, and it may not be blank' % (req.verb, name))
    if req.verb == 'block':
        err = rmod.block_citation_error(req.words['on'] or (), req.words['reason'],
                                        req.words['owner_ask'])
        if err:
            raise Usage(err)


def _given(value):
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, (list, tuple)):
        return bool(value) and all(_given(v) for v in value)
    return value is not None and value is not False


def run(ctx, req, *, via, environ=None, tree=None):
    """The write `req` on the store `ctx` opened (see the module doc)."""
    store = ctx.store
    made, rows = [], []

    def plan(snap):                              # the change, kept for an IndexStale report
        rows[:] = policy.check(req, ctx, snap, environ, tree)   # the role may take it (roles.py)
        if via == MCP:
            refuse_top_over_mcp(req.verb, rows)
        made[:] = [opener.planner(req, ctx, environ, tree)(snap)]
        return made[0]
    stale = None
    try:
        change, tip = store.write(plan)
    except IndexStale as exc:                    # committed: report it as written
        stale, change, tip = exc, made[0], exc.commit
    lines = list(change.lines)
    if not change.writes:
        lines.append('nothing changed; nothing was written')
        return Outcome(lines, change, tip, rows, None)
    if stale is not None and not tip:
        lines.append('WROTE %s -> HEAD already held it' % store.backend.describe())
    else:
        lines.append('WROTE %s -> %s' % (store.backend.describe(), tip[:10] if tip else 'the worktree'))
    lines.append('  %s' % change.subject)
    if stale is not None:
        lines.append(index_stale_line(stale))
    # the row a plan found (a collision with a live pull, plan_narrow._collision_change) is audited too
    rows.extend(r for r in getattr(change, 'rows', ()) if r not in rows)
    said = _audit(req.verb, req.id, rows, tip, store.session, via, environ)
    return Outcome(lines, change, tip, rows, said)


def refuse_top_over_mcp(verb, rows):
    """Refusal when `rows` (the write's sorted rows) hold one only the owner may take: no tool
    call takes one, the owner's own included (docs/mcp-port.md "Grants and the shared
    operation"); the owner runs it with backlog.py."""
    top = policy.top_only(rows)
    if top:
        raise Refusal('%s; a kit-records tool call never takes it, the owner\'s own included: '
                      'the owner runs `backlog.py %s` in their own shell'
                      % ('; '.join(policy.row_text(name) for name in top), verb))


def index_stale_line(exc):
    """The WARNING line for a write committed with the worktree's index left stale
    (errors.IndexStale): the write stands, so it is reported as written."""
    return 'WARNING: %s' % ' '.join(str(exc).split())


def _audit(verb, rid, rows, tip, session, via, environ):
    """The audit step after a published write: (label, text) to show, or None. Never a refusal:
    the write stands, so any failure here, one after_write does not catch too, is a WARNING."""
    try:
        from . import audit                     # a write's; the read verbs never load it
        return audit.after_write(verb, rid, rows, tip, session, environ, via=via)
    except Exception as exc:                    # noqa: BLE001 - the write is published; say, never fail it
        return ('WARNING', 'the write stands, but its audit line was not written: %s: %s'
                % (type(exc).__name__, ' '.join(str(exc).split())))


def catch_up(ctx, req, *, environ=None, tree=None):
    """`catch-up --apply`: the role check (the `catch-up` row, roles.py), then the commit of the
    named record paths. `(tip, stale)`: the commit (None: nothing to commit), and the IndexStale
    met after it committed, or None."""
    from . import store_folder
    policy.check(req, ctx, None, environ, tree)
    store = ctx.store
    try:
        return store_folder.catch_up(store.backend, req.words['apply'], store.session), None
    except IndexStale as exc:                    # committed: report it as caught up
        return exc.commit, exc
