"""rules.py_program: how python reads its program. Code on the line (-c) and a program read from
standard input count as a write of the directory python runs in, whatever the code is; the guard
does not read it (docs/guard-jail-roles.md "Shell writes"). rules.ps_native_unsure: the PowerShell words
that make any python run such a write."""
import unittest

from kitlib.guard import backlogrole
from kitlib.guard import commands as cm
from kitlib.guard import commands_nested as cn
from kitlib.guard import rolepolicy
from kitlib.guard import rules
from kitlib.guard import shell as sh


def words(*texts, dyn=()):
    return [sh.Word(t, i in dyn, 0, 0) for i, t in enumerate(texts)]


class PyProgram(unittest.TestCase):
    def test_kinds(self):
        cases = [
            (('-I', '-c', 'print(1)'), 'code', 'print(1)'),
            (('-Ic', 'print(1)'), 'code', 'print(1)'),
            (('-Icprint(1)',), 'code', 'print(1)'),
            (('-cprint(1)',), 'code', 'print(1)'),
            (('-X', 'dev', '-c', 'x'), 'code', 'x'),
            (('-Xdev', '-c', 'x'), 'code', 'x'),
            (('--check-hash-based-pycs', 'always', '-c', 'x'), 'code', 'x'),
            (('-m', 'json.tool'), 'module', 'json.tool'),
            (('-um', 'json.tool'), 'module', 'json.tool'),
            (('-',), 'stdin', None),
            (('-I', '-'), 'stdin', None),
            (('script.py', '-c'), 'script', None),
            (('--', '-c'), 'script', None),
            ((), 'none', None),
            (('-c',), 'code', None),
        ]
        for args, kind, value in cases:
            with self.subTest(args):
                got = rules.py_program('python', words(*args))
                self.assertEqual((got[0], got[1].text if got[1] is not None else None), (kind, value))

    def test_py_launcher_version(self):
        self.assertEqual(rules.py_program('py', words('-3.12', '-I', '-c', 'x'))[0], 'code')
        self.assertEqual(rules.py_program('py', words('-3', 'x.py'))[0], 'script')
        self.assertEqual(rules.py_program('python', words('-3', '-c', 'x'))[0], 'code')

    def test_end_and_opts(self):
        """end indexes the word after the program; opts are python's no-value options in order."""
        args = words('-Bi', '--isolate', 'x.py', 'a')
        kind, _, end, opts = rules.py_program('python', args)
        self.assertEqual((kind, end, opts, args[end - 1].text), ('script', 3, ['-B', '-i', '--isolate'], 'x.py'))
        args = words('-X', 'dev', '-c', 'x', 'a')
        kind, value, end, opts = rules.py_program('python', args)
        self.assertEqual((kind, end, opts), ('code', 4, []))
        self.assertIs(value, args[end - 1])
        args = words('-Icprint(1)', 'a')
        kind, value, end, opts = rules.py_program('python', args)
        self.assertEqual((kind, value.text, end, opts), ('code', 'print(1)', 1, ['-I']))
        self.assertIsNot(value, args[end - 1])  # cut from the option word, not a word of its own
        self.assertEqual(rules.py_program('python', words('--', '-', 'a'))[:3], ('stdin', None, 2))

    def test_computed_option_word(self):
        """rules.computed_script: a computed word python would read as options is the script; -X's value is not."""
        for line, want in (('python -X "-$V" "$K/tools/backlog.py" b', 'backlog.py'),
                           ('python "-$V" "$K/tools/backlog.py" b', None)):
            with self.subTest(line):
                inv = cm.invocation(cn.read(line, sh.BASH, '.').commands[0])
                got = rules.computed_script(inv)
                self.assertEqual(got and (got[0], [w.text for w in got[1]]), want and (want, ['b']))

    def test_info_option_beats_interactive(self):
        """rolepolicy.shell_gap: python prints and ends on an info option wherever it stands, -i or not."""
        for line in ('python -iV', 'python -i -V', 'python -i --help-env', 'python -Vi'):
            with self.subTest(line):
                self.assertIsNone(rolepolicy.shell_gap(cn.read(line, sh.BASH, '.')))
        for line in ('python -i', 'python -Bi x.py'):
            with self.subTest(line):
                self.assertEqual(rolepolicy.shell_gap(cn.read(line, sh.BASH, '.'))[1],
                                 'starts an interactive interpreter')


def inv_of(line):
    parsed = cn.read(line, sh.BASH, '.')
    return parsed, parsed.commands[0], cm.invocation(parsed.commands[0])


class OwnerToolRuns(unittest.TestCase):
    """The script and module readers skip a computed option word as one no-value option, and the py launcher's
    -V:<tag> as its own word: the owner's tools stay read behind them."""
    PRE = ('python "-$m"', 'python "-$X"', 'python "-$c"', 'py -V:3.12-arm64', 'pyw -V:3.12-arm64', 'py -3.12-arm64',
           'pyw -3.12-arm64')

    def test_hub_owner_verb(self):
        for pre in self.PRE:
            with self.subTest(pre):
                self.assertTrue(rules.hub_owner_run(inv_of(pre + ' tools/hub.py answer EX-1 --choice 1')[0]))

    def test_lock_and_backlog_tools(self):
        for pre in self.PRE:
            with self.subTest(pre):
                run = rules._tool_run(inv_of(pre + ' tools/machine_lock.py reserve')[2])
                self.assertEqual(run and (run[0], [w.text for w in run[1]]), ('machine_lock.py', ['reserve']))
                words_ = backlogrole.run_words(inv_of(pre + ' tools/backlog.py close X-1')[2])
                self.assertEqual(words_ and [w.text for w in words_], ['close', 'X-1'])
        self.assertEqual(cm.python_script(inv_of('python "-$m" tools/gate.py -C .')[2]), (1, 'gate.py'))

    def test_python_reads_its_own_words(self):
        """The readings that changed to python's own: -Rc is code, -X dev reads standard input, `--` ends the
        options, -mcode runs module "code"."""
        self.assertEqual(backlogrole.c_code(inv_of('python -Rc "print(1)"')[2]), 'print(1)')
        self.assertEqual(backlogrole.reads_stdin(inv_of('python -X dev')[2]), 'py')
        inv = inv_of('python -- -m x')[2]
        self.assertEqual((rules._tool_run(inv)[0], backlogrole.py_module(inv)), ('-m', None))
        _, cmd, inv = inv_of('python -mcode')
        self.assertEqual((rules.inline_code(cmd, inv), backlogrole.py_module(inv)), ([], 'code'))
        _, cmd, inv = inv_of('python "-$c" x.py')
        self.assertTrue(rules.python_unread(cmd, inv.name, inv.args))  # read by its text: code


class PsNativeUnsure(unittest.TestCase):
    def test_ps_native_unsure(self):
        """The words Windows PowerShell 5.1 may hand a program as other than one argument: one
        holding a double quote, an empty one, and one with a blank that ends in a backslash."""
        for text in ('a"b', '"', '', 'a b\\', ' \\'):
            with self.subTest(text=text):
                self.assertTrue(rules.ps_native_unsure(sh.Word(text, False, 0, 0)))
        for text in ('print(1)', 'a b', 'a\\b', 'ab\\', ' ', "it's"):
            with self.subTest(text=text):
                self.assertFalse(rules.ps_native_unsure(sh.Word(text, False, 0, 0)))


class NoProver(unittest.TestCase):
    def test_the_guard_proves_no_code_reads_only(self):
        """The read-only prover is gone (docs/guard-rules.md "Shell writes": code given on the line counts as a write)."""
        for name in ('py_reads_only', 'PY_READ_MODULES', 'PY_C_HINT', 'sleep_wait', 'py_only_sleeps'):
            with self.subTest(name):
                self.assertFalse(hasattr(rules, name))


if __name__ == '__main__':
    unittest.main()
