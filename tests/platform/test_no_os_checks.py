"""Rule 1 of the seam (docs/modules/base-design.md "Contract"): code asks kitlib.platform which
operating
system it runs on, never os.name or sys.platform itself.

The scan reads every kit .py file outside tests/ and kitlib/platform/ (and outside dot-folders
and __pycache__) and finds each read of os.name or sys.platform, under any alias
(`import os as _os`, `from sys import platform`). The files still doing so are ALLOWED: none
in kitlib, only the entry scripts and optional tools outside it that run before or apart from the
kit. A file not on the list that starts asking is a failure, and so is a listed file that no
longer asks (take it off).

The same rule covers the Windows APIs: a winreg import and ctypes.windll or ctypes.WinDLL (under
any alias) belong in kitlib.platform (windows.registry, dll.windll, the system area). Nothing is
ALLOWED for them, optional/ included; WINDOWS_STANDALONE names the one file that stays standalone
(windows_calls)."""
import ast
import os
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

ALLOWED = frozenset({
    'optional/procwatch/procwatch.py',
    'optional/usage/_usage.py',
    'optional/usage/agent_costs.py',
    'tools/kit.py',
})

# The one file that calls a Windows API itself: winproc.py is a standard-library-only helper,
# imported by procwatch.py and comfy_gen.py, which load it without the kit on sys.path.
WINDOWS_STANDALONE = frozenset({'optional/procwatch/winproc.py'})

POSIX_ONLY = ('getuid', 'geteuid')       # hasattr(os, NAME) tells the OS apart
LOCK_MODULES = ('msvcrt', 'fcntl')       # a try-import of one tells the OS apart
WINDOWS_DLLS = ('windll', 'WinDLL')      # ctypes names that exist on Windows alone


def os_checks(tree):
    """The line numbers in `tree` that read os.name or sys.platform, test hasattr(os, 'getuid')
    or 'geteuid', or try to import msvcrt or fcntl and handle ImportError."""
    names = {'os': {'os'}, 'sys': {'sys'}}
    lines = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name in names:
                    names[alias.name].add(alias.asname or alias.name)
        elif isinstance(node, ast.ImportFrom) and node.module in names:
            lines.extend(node.lineno for alias in node.names
                         if (node.module, alias.name) in (('os', 'name'), ('sys', 'platform')))
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
            if ((node.value.id in names['os'] and node.attr == 'name')
                    or (node.value.id in names['sys'] and node.attr == 'platform')):
                lines.append(node.lineno)
    for node in ast.walk(tree):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                and node.func.id == 'hasattr' and len(node.args) == 2
                and isinstance(node.args[0], ast.Name) and node.args[0].id in names['os']
                and isinstance(node.args[1], ast.Constant)
                and node.args[1].value in POSIX_ONLY):
            lines.append(node.lineno)
        elif isinstance(node, ast.Try) and any(_missing_module(h) for h in node.handlers):
            if any(isinstance(n, (ast.Import, ast.ImportFrom))
                   and (n.module if isinstance(n, ast.ImportFrom) else n.names[0].name)
                   in LOCK_MODULES for stmt in node.body for n in ast.walk(stmt)):
                lines.append(node.lineno)
    return sorted(lines)


def windows_calls(tree):
    """The line numbers in `tree` that import winreg, or reach ctypes.windll or ctypes.WinDLL
    (through `ctypes.NAME`, or a name `from ctypes import` bound and then used)."""
    ctypes_names, bound, lines = {'ctypes'}, set(), []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == 'ctypes':
                    ctypes_names.add(alias.asname or alias.name)
                elif alias.name == 'winreg':
                    lines.append(node.lineno)
        elif isinstance(node, ast.ImportFrom):
            if node.module == 'winreg':
                lines.append(node.lineno)
            elif node.module == 'ctypes':
                for alias in node.names:
                    if alias.name in WINDOWS_DLLS:
                        bound.add(alias.asname or alias.name)
                        lines.append(node.lineno)
    for node in ast.walk(tree):
        if (isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name)
                and node.value.id in ctypes_names and node.attr in WINDOWS_DLLS):
            lines.append(node.lineno)
        elif isinstance(node, ast.Name) and node.id in bound and isinstance(node.ctx, ast.Load):
            lines.append(node.lineno)
    return sorted(lines)


def _missing_module(handler):
    """True for an `except ImportError` or `except ModuleNotFoundError` handler."""
    types = handler.type.elts if isinstance(handler.type, ast.Tuple) else [handler.type]
    return any(isinstance(t, ast.Name) and t.id in ('ImportError', 'ModuleNotFoundError')
               for t in types)


def kit_sources(root=ROOT):
    """Every .py file the rule covers, as a repo path with forward slashes."""
    for folder, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if not d.startswith('.') and d != '__pycache__')
        rel = os.path.relpath(folder, root).replace(os.sep, '/')
        for name in sorted(files):
            path = name if rel == '.' else rel + '/' + name
            if name.endswith('.py') and not path.startswith(('tests/', 'kitlib/platform/')):
                yield path


def asking(root=ROOT):
    """{repo path: [line]} of every covered file that reads os.name or sys.platform, or calls a
    Windows API itself (the files in WINDOWS_STANDALONE excepted)."""
    out = {}
    for path in kit_sources(root):
        with open(os.path.join(root, path), 'rb') as f:
            tree = ast.parse(f.read(), path)
        lines = os_checks(tree)
        if path not in WINDOWS_STANDALONE:
            lines = sorted(lines + windows_calls(tree))
        if lines:
            out[path] = lines
    return out


class NoOsChecks(unittest.TestCase):
    def test_only_the_allowed_files_ask_the_os_themselves(self):
        found = asking()
        self.assertEqual(sorted(set(found) - ALLOWED), [],
                         'ask kitlib.platform instead of the OS itself: NAME for os.name or '
                         'sys.platform; windows.registry, dll.windll or the system area for '
                         'winreg, ctypes.windll or ctypes.WinDLL '
                         '(docs/modules/base-design.md "Contract"): %r' % found)
        self.assertEqual(sorted(ALLOWED - set(found)), [],
                         'these no longer ask the OS themselves: take them off ALLOWED')

    def test_the_standalone_windows_file_still_calls_a_windows_api(self):
        for path in sorted(WINDOWS_STANDALONE):
            self.assertIn(path, set(kit_sources()))
            with open(os.path.join(ROOT, path), 'rb') as f:
                self.assertTrue(windows_calls(ast.parse(f.read(), path)),
                                '%s no longer calls a Windows API: take it off WINDOWS_STANDALONE' % path)

    def test_the_scan_sees_each_spelling(self):
        for text in ('import os\nos.name', 'import sys\nif sys.platform == "x": pass',
                     'import os as _os\n_os.name', 'from sys import platform',
                     'from os import name as n', 'import sys as s\ns.platform.startswith("l")',
                     'import os\nhasattr(os, "getuid")', 'import os as _os\nhasattr(_os, "geteuid")',
                     'try:\n    import fcntl\nexcept ImportError:\n    pass',
                     'try:\n    import msvcrt\nexcept (ModuleNotFoundError, OSError):\n    pass'):
            with self.subTest(text=text):
                self.assertTrue(os_checks(ast.parse(text)))
        for text in ('import os\nos.path.basename("x")', 'name = 1\nname.name',
                     'import platform\nplatform.system()', 'x.platform', 'from os import path',
                     'import os\nhasattr(os, "path")', 'import msvcrt',
                     'try:\n    import json\nexcept ImportError:\n    pass',
                     'try:\n    import fcntl\nexcept OSError:\n    pass'):
            with self.subTest(text=text):
                self.assertEqual(os_checks(ast.parse(text)), [])

    def test_the_scan_sees_each_windows_api_and_not_the_seam(self):
        for text in ('import winreg', 'import winreg as w', 'from winreg import OpenKey',
                     'import ctypes\nctypes.windll.user32', 'import ctypes\nctypes.WinDLL("x")',
                     'import ctypes as C\nC.WinDLL("x")', 'from ctypes import windll',
                     'from ctypes import WinDLL as W\nW("x")'):
            with self.subTest(text=text):
                self.assertTrue(windows_calls(ast.parse(text)))
        self.assertEqual(len(windows_calls(ast.parse('from ctypes import windll\nwindll.k'))), 2)
        for text in ('import ctypes\nctypes.c_int',
                     'from kitlib.platform import dll\ndll.windll("x")',
                     'from kitlib.platform.dll import windll\nwindll("x")', 'x.windll', 'x.WinDLL',
                     'import platform', 'from ctypes import c_int'):
            with self.subTest(text=text):
                self.assertEqual(windows_calls(ast.parse(text)), [])


    def test_the_scan_covers_the_kit_and_skips_tests_and_the_seam(self):
        sources = set(kit_sources())
        self.assertIn('kitlib/proc/process.py', sources)
        self.assertIn('tools/gate.py', sources)
        self.assertIn('boot/hook.py', sources)
        self.assertFalse({p for p in sources if p.startswith(('tests/', 'kitlib/platform/'))})


if __name__ == '__main__':
    unittest.main()
