"""`gate.py external` (docs/gate-run.md "An external run"): take the gate-OK record a pipeline's
gate wrote for the reviewed tip into this checkout's record folder, so the tip lands as on a
local gate's record. The local side only: the pipeline is the adapter the caller passes
(kitlib.gate.ghactions.Actions), whose fetch gives an Answer (state pass, red, refused or none).

take(root, tip, wait_s, adapter) refuses (REFUSED) unless `tip` is HEAD of a clean checkout of a
branch, no local record of the tip already verifies (nothing is replaced), and the run's record
holds no `skip` or `reused` step (a step not run there gates here). It writes a `gate` result
record (kitlib.gate.result) while it waits and a final one whose `log` is the run's URL, so
`gate.py wait-result` and a coordinator's wait read it as a branch gate's. The record goes in
through kitlib.records.gate_ok.import_checked, any mode of a branch gate (full, select or docs),
every check of verify() against the gate config this kit reads at the tip. Exit codes: OK,
FAILED (the run's latest attempt did not pass), REFUSED, result.TIMEOUT (no finished run within
wait_s). A pass after one failed job is OK with a `FLAKE?` line and the backlog add line
(rerun.add_command). It books nothing: no machine lock slot, gate budget or session cap. Nothing
here prints; progress goes to `say`.
"""
import re

import kitlib.config as kconfig
from kitlib.config.types import ConfigError
from kitlib.gate import FAILED, OK, REFUSED, Outcome
from kitlib.gate import rerun
from kitlib.gate import result
from kitlib.git import refs
from kitlib.records import gate_ok, place

MODES = ('full', 'select', 'docs')
NOT_RUN = ('skip', 'reused')    # runner.RESULT words of a step that did not run on the runner


def _local(root):
    return 'gate this tip here: python <kit>/tools/gate.py -C %s' % root


def _refused(root, why, local=True):
    lines = ['REFUSED: external gate: %s; nothing imported' % why]
    if local:
        lines.append(_local(root))
    return Outcome(REFUSED, lines)


def _name(job):
    """`job` as a record name part: letters and digits, `-` between, upper case."""
    return re.sub(r'[^A-Za-z0-9]+', '-', str(job or 'gate')).strip('-').upper() or 'GATE'


def _unrun(rec):
    """The names of `rec`'s steps whose result is a NOT_RUN word."""
    steps = rec.get('steps') if isinstance(rec.get('steps'), list) else []
    return [str(s.get('name')) for s in steps if isinstance(s, dict) and s.get('result') in NOT_RUN]


def _checkout(root, tip):
    """`(branch, None)` when `tip` is HEAD of a clean checkout `root` on a branch, else
    `(None, why)`."""
    head, why = refs.head(root)
    if not head:
        return None, 'cannot read HEAD of %s: %s' % (root, why)
    if head != tip:
        return None, 'the tip %s is not HEAD (%s) of %s' % (tip[:10], head[:10], root)
    clean, why = refs.is_clean(root)
    if clean is not True:
        return None, ('%s is not clean' % root) if clean is False else why
    branch, why = refs.current_branch(root)
    if not branch:
        return None, 'HEAD of %s is on no branch%s' % (root, ': %s' % why if why else '')
    return branch, None


def take(root, tip, wait_s, adapter, say=None):
    """The Outcome of taking the pipeline's record of `tip` (module docstring). `adapter`: an
    object with fetch(root, tip, branch, remote, main, wait_s, say) giving an Answer."""
    try:
        cfg = kconfig.load(root)
    except ConfigError as e:
        return _refused(root, 'the config of %s cannot be read: %s' % (root, e), local=False)
    branch, why = _checkout(root, tip)
    if branch is None:
        return _refused(root, why, local=False)
    have, _why = gate_ok.verify_record(root, tip)
    if have is not None:
        return _refused(root, 'the tip %s already has a gate-OK record here' % tip[:10],
                        local=False)
    run = result.Run.maybe(root, 'gate', branch, tip)
    if run is not None:
        _path, line = run.start()
        if say:
            say(line)
    out = _take(root, cfg, branch, tip, wait_s, adapter, say)
    if run is not None:
        _path, line = run.finish(out, log=out.facts.get('url'))
        out.lines.append(line)
    return out


def _take(root, cfg, branch, tip, wait_s, adapter, say):
    got = adapter.fetch(root, tip, branch, cfg.remote, cfg.main_branch, wait_s, say)
    if got.state == 'none':
        return Outcome(result.TIMEOUT, ['NO RUN: external gate of %s at %s: no finished run '
                                        'within %s s: %s' % (branch, tip[:10], wait_s, got.why)],
                       url=got.url)
    if got.state == 'red':
        return Outcome(FAILED, [
            'FAILED: external gate of %s at %s: the run %s: %s; no record' % (
                branch, tip[:10], got.url, got.why),
            'Ways on: the owner reruns that run (the coordinator posts an owner to-do naming '
            '%s), or %s' % (got.url, _local(root))], url=got.url)
    if got.state != 'pass':
        out = _refused(root, got.why, local=got.local)
        out.facts['url'] = got.url
        return out
    rec = got.record
    unrun = _unrun(rec)
    if unrun:
        return _refused(root, 'the run %s did not run %s there (skip or reused)' % (
            got.url, ', '.join(unrun)))
    base = rec.get('base')
    if base is not None and not (refs.is_sha(base) and refs.resolve(base, root)[0] == base):
        return _refused(root, "the record's base %s is not a commit here: fetch first" % (
            str(base)[:12],), local=False)
    try:
        path, warnings = gate_ok.import_checked(root, rec, tip, got.ran_on,
                                                place.repo_name(cfg, root), modes=MODES)
    except gate_ok.RecordError as e:
        out = _refused(root, 'the record of the run %s: %s' % (got.url, e))
        out.facts['url'] = got.url
        return out
    lines = ['GATE OK (external: run %s, job %s): %s at %s' % (
                 got.url, got.ran_on['job'], branch, tip[:10]),
             'gate-OK record (imported from %s): %s' % (got.url, path)]
    lines += ['WARNING: %s' % w for w in warnings]
    for f in got.failed:
        lines.append('FLAKE? external gate of %s at %s: attempt %s of run %s failed (%s %s) '
                     'before this pass: %s' % (branch, tip[:10], f['attempt'], f['run'], f['job'],
                                               f['conclusion'], f['url']))
        lines.append(rerun.add_command(
            root, 'ACTIONS-%s' % _name(f['job']),
            'flaky: job %s in the external gate at %s' % (f['job'], tip[:10]), ['none'], branch,
            "a flake outside this branch's story; attempt %s of run %s failed and a later "
            'attempt passed: %s' % (f['attempt'], f['run'], f['url'])))
    return Outcome(OK, lines, url=got.url, record=path, failed=got.failed)
