"""What the targeted-rerun test modules share (test_targeted_rerun, test_rerun_flake, test_rerun_real,
test_unchanged_red): the flaky module the tests commit, the gate that runs it, and RerunCase."""
import os

from kitlib import gate as G
from kitlib.gate import rerun, runner
from tests.landing import test_land

BRANCH = test_land.BRANCH
ID = 'flaky_mod.Case.test_flaky'

# test_flaky fails when the file FLAKY_STATE names says `red`, or says `once` (it then says
# `done`, so the next run passes), or when the tree it runs in has no MARK (the base, in the
# test that commits flaky_mod.py on main). FLAKY_STATE saying `import` breaks the module's import.
# test_flaky hangs in the tree the file FLAKY_HANG names says: `tip` (MARK) or `base` (no MARK).
FLAKY = '''import os
import time
import unittest


def state():
    try:
        with open(os.environ['FLAKY_STATE'], encoding='utf-8') as f:
            return f.read().strip()
    except (KeyError, OSError):
        return ''


def hangs():
    try:
        with open(os.environ['FLAKY_HANG'], encoding='utf-8') as f:
            where = f.read().strip()
    except (KeyError, OSError):
        return False
    return where == ('tip' if os.path.exists('MARK') else 'base')


if state() == 'import':
    raise ImportError('flaky_mod is told not to import')


class Case(unittest.TestCase):
    def test_flaky(self):
        if hangs():
            time.sleep(120)
        now = state()
        if now == 'once':
            with open(os.environ['FLAKY_STATE'], 'w', encoding='utf-8') as f:
                f.write('done')
        self.assertIn(now, ('', 'done'))
        self.assertTrue(os.path.exists('MARK'), 'no MARK in this tree')

    def test_steady(self):
        pass
'''
# A step that prints ok and exits 1 when the file AFTER_STATE names exists.
AFTER = ['{python}', '-c', 'import os, sys; print("ok"); '
         'p = os.environ.get("AFTER_STATE"); sys.exit(1 if p and os.path.exists(p) else 0)']
GATE = {'steps': [
    {'name': 'unit', 'always': True, 'cmd': ['{python}', '-m', 'unittest', '-v', 'flaky_mod'],
     'pass': '^OK'},
    {'name': 'after', 'always': True, 'cmd': AFTER, 'pass': '^ok$'}]}


class RerunCase(test_land.LandCase):
    GATE = GATE
    GATE_TIPS = False       # every tip here is gated, or rerun, by the test itself

    def setUp(self):
        test_land.LandCase.setUp(self)
        self.state = os.path.join(self.tmp, 'flaky-state')
        self.after = os.path.join(self.tmp, 'after-red')
        self.env['FLAKY_STATE'] = self.state        # the slot's environment (book_kw env)
        self.env['AFTER_STATE'] = self.after

    def set_state(self, text):
        with open(self.state, 'w', encoding='utf-8') as f:
            f.write(text)

    def work(self, state):
        self.set_state(state)
        return self.branch('feature', {'flaky_mod.py': FLAKY, 'MARK': 'here\n'})

    def red(self, wt, again=False):
        """A red `--full` gate; `again` repeats one of the same tree (docs/gate-records.md "An unchanged
        red tree")."""
        out = runner.branch_gate(wt, full=True, book_kw=self.book_kw, again=again,
                                 log_dir=os.path.join(self.tmp, 'own'))
        self.assertEqual(out.code, G.FAILED, out.lines)
        return out

    def rerun(self, wt):
        lines = []
        out = rerun.rerun_gate(wt, log_dir=os.path.join(self.tmp, 'rerun'), say=lines.append,
                               book_kw=self.book_kw)
        out.said = lines
        return out

    def loaded(self, tip):
        return rerun.load(self.repo.root, tip)

    def hang(self, where):
        """From now on test_flaky hangs at the `tip` or at the `base`."""
        path = os.path.join(self.tmp, 'hang')
        self.env['FLAKY_HANG'] = path
        with open(path, 'w', encoding='utf-8') as f:
            f.write(where)
