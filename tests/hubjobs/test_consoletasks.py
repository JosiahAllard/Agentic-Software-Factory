"""kitlib.hubjobs._consoletasks: the hub machine-check job's warning for a kit scheduled task whose
program is a console program (python.exe, powershell.exe, ...) rather than pythonw.exe with the
carrier tools/no_window.py (docs/daily-full.md "The schedule"). Fake task definitions only; reading
the task scheduler is tests/schedtask/test_read.py's. Moved from tests/pmstart/test_console_tasks.py;
the job's wiring is tests/hubjobs/test_machine_check.py ConsoleTasksTest."""
import json
import os
import tempfile
import unittest
from unittest import mock

from kitlib.hubjobs import _consoletasks as ct
from kitlib.pluginsource import layout as plugin_layout
from kitlib.schedtask import read as taskread
from tests.platforms import windows_only

KIT = r"Q:\kit"
PYW = r"C:\Py\pythonw.exe"
CARRIED = '"Q:\\kit\\tools\\no_window.py" python "Q:\\kit\\tools\\daily_full.py" -C "Q:\\repo"'


def task(path, exe, args=""):
    return {"path": path, "actions": [{"exe": exe, "args": args}]}


def judge(tasks):
    return ct.judge(tasks, roots={KIT})


class Judge(unittest.TestCase):
    def test_a_kit_task_run_by_python_exe_is_flagged(self):
        lines = judge([task(r"\kit-daily-full", r"C:\Py\python.exe",
                            r'"Q:\kit\tools\daily_full.py" -C "Q:\repo"')])
        self.assertEqual(len(lines), 1)
        self.assertIn(r"scheduled task \kit-daily-full starts python.exe, a console program", lines[0])
        self.assertIn("pythonw.exe with the carrier tools\\no_window.py", lines[0])
        self.assertIn('docs/daily-full.md "The schedule"', lines[0])

    def test_a_kit_task_run_by_powershell_is_flagged(self):
        lines = judge([task(r"\agent-temp-sweep", "powershell.exe", "-File x.ps1"),
                       task(r"\a-worktree-sweep", "powershell", "-Command x")])
        self.assertEqual(len(lines), 2, lines)
        self.assertIn(r"\a-worktree-sweep starts powershell.exe", lines[0])
        self.assertIn(r"\agent-temp-sweep starts powershell.exe", lines[1])

    def test_every_console_program_is_flagged(self):
        for exe in ("python", "PYTHON.EXE", "py.exe", "pwsh.exe", r"C:\Windows\System32\cmd.exe",
                    '"C:\\Program Files\\Git\\bin\\bash.exe"', "C:/Py/python.exe"):
            with self.subTest(exe=exe):
                self.assertEqual(len(judge([task(r"\kit-daily-full", exe, "x")])), 1)

    def test_pythonw_with_the_carrier_is_not_flagged(self):
        self.assertEqual(judge([task(r"\kit-daily-full", PYW, CARRIED),
                                task(r"\Claude coordinators after reboot", PYW,
                                     r'"Q:\kit\tools\no_window.py" python "Q:\kit\tools\launch.py"')]), [])

    def test_a_task_that_is_not_the_kits_is_not_flagged(self):
        self.assertEqual(judge([task(r"\SomeoneElsesTask", "powershell.exe", r"-File C:\x\brain.ps1"),
                                task(r"\Microsoft\Windows\X", r"C:\Py\python.exe", r"C:\other\run.py")]), [])

    @windows_only('the Task Scheduler form is Windows only')
    def test_a_task_naming_a_path_in_the_kit_folder_is_the_kits_and_a_tool_name_elsewhere_is_not(self):
        rows = ((r'"q:/KIT/tools/whatever.py"', True),             # case and slashes do not matter
                (r"Q:\kit\tools\daily_full.py -C x", True),          # unquoted
                (r'-X "Q:\kit"', True),                              # the folder itself
                (r"""-Command "& 'Q:\kit\tools\x.ps1'" """, True),   # PowerShell's call operator
                (r"-NoProfile -Command & 'Q:\kit\tools\x.ps1' -y", True),
                (r"--flag=Q:\kit\x", True),                          # an option's value
                (r'-File:"Q:\kit\tools\x.ps1"', True),
                (r"""-Command "& 'C:\proj\tools\gate.ps1'" """, False),
                (r"--flag=C:\proj\tools\gate.py", False),
                (r'"C:\copy\tools\worktree_remove.py" -C x', False),  # a kit tool's name in a copy
                (r"C:\proj\tools\gate.py --full", False),            # another repository's gate
                (r'"Q:\kit2\tools\gate.py"', False),                 # a folder that only starts like it
                (r"tools\gate.py", False))                           # relative: no folder to be in
        for args, mine in rows:
            with self.subTest(args=args):
                self.assertEqual(len(judge([task(r"\anything", r"C:\Py\python.exe", args)])), int(mine))

    def test_a_program_inside_the_kit_folder_is_the_kits(self):
        self.assertEqual(len(judge([task(r"\x", r"Q:\kit\.venv\Scripts\python.exe", "-V")])), 1)

    def test_a_kit_folder_with_a_non_ascii_character_is_matched(self):
        root = "Q:\\K\u00eft"
        args = '"%s\\tools\\daily_full.py" -C "Q:\\repo"' % root
        self.assertEqual(len(ct.judge([task(r"\kit-daily-full", "python.exe", args)], roots={root})), 1)

    def test_every_console_action_of_a_task_is_one_line(self):
        t = {"path": r"\kit-daily-full", "actions": [{"exe": "python.exe", "args": "a"},
                                                     {"exe": PYW, "args": CARRIED},
                                                     {"exe": "cmd.exe", "args": "/c b"}]}
        self.assertEqual(len(judge([t])), 2)

    def test_the_names_the_kit_registers(self):
        from kitlib.launcher import reboot
        from kitlib.machinesetup import agenttemp
        from kitlib.worktree import task as wtask
        for name in (reboot.REBOOT_TASK, agenttemp.TASK, wtask.task_name("r")):
            with self.subTest(name=name):
                self.assertTrue(ct.is_kit(task("\\" + name, "python.exe"), roots=set()))

    @windows_only('the Task Scheduler form is Windows only')
    def test_the_default_kit_is_this_checkout(self):
        self.assertTrue(os.path.isfile(os.path.join(ct.KIT, "tools", "no_window.py")))
        self.assertIn(os.path.normcase(os.path.normpath(ct.KIT)), ct.kit_roots(environ={}))


class KitRoots(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.top = d.name
        self.export = os.path.join(self.top, "0.4.0-main.7")
        self.live = os.path.join(self.top, "live")
        os.makedirs(self.export)
        os.makedirs(self.live)

    def norm(self, p):
        return os.path.normcase(os.path.normpath(p))

    @windows_only('the Task Scheduler form is Windows only')
    def test_a_checkout_is_its_own_only_root(self):
        self.assertEqual(ct.kit_roots(self.live, environ={}), {self.norm(self.live)})

    @windows_only('the Task Scheduler form is Windows only')
    def test_an_export_adds_the_folder_of_every_export_and_its_live_checkout(self):
        open(os.path.join(self.export, plugin_layout.MARKER), "w").close()
        roots = ct.kit_roots(self.export, environ={plugin_layout.LIVE_ROOT_ENV: self.live})
        self.assertEqual(roots, {self.norm(self.export), self.norm(self.top), self.norm(self.live)})
        other = os.path.join(self.top, "0.4.0-main.9", "tools", "daily_full.py")
        self.assertEqual(len(ct.judge([task(r"\x", "python.exe", '"%s"' % other)], roots=roots)), 1)

    @windows_only('the Task Scheduler form is Windows only')
    def test_an_export_with_no_variable_adds_the_main_checkout_its_marker_records(self):
        """The session start run from the plugin export with no KIT_LIVE_ROOT: a task naming the
        main checkout the export's marker records is the kit's too."""
        main = os.path.join(self.top, "main")
        os.makedirs(os.path.join(main, ".git"))
        os.makedirs(os.path.join(main, "tools"))
        open(os.path.join(main, "kit.json"), "w").close()
        with open(os.path.join(self.export, plugin_layout.MARKER), "w", encoding="utf-8") as fh:
            json.dump({"checkout": main.replace("\\", "/")}, fh)
        roots = ct.kit_roots(self.export, environ={})
        self.assertEqual(roots, {self.norm(self.export), self.norm(self.top), self.norm(main)})
        line = '"%s"' % os.path.join(main, "tools", "daily_full.py")
        self.assertEqual(len(ct.judge([task(r"\x", "python.exe", line)], roots=roots)), 1)


XML = """
<Tasks>


<!-- \\kit-daily-full -->

<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo><URI>\\kit-daily-full</URI></RegistrationInfo>
  <Actions Context="Author">
    <Exec>
      <Command>C:\\Py\\python.exe</Command>
      <Arguments>"Q:\\kit\\tools\\daily_full.py" -C "Q:\\repo"</Arguments>
      <WorkingDirectory>Q:\\repo</WorkingDirectory>
    </Exec>
  </Actions>
</Task>


<!-- \\Folder\\no-uri -->

<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <Actions Context="Author">
    <ComHandler><ClassId>{0}</ClassId></ComHandler>
    <Exec><Command>notepad.exe</Command></Exec>
  </Actions>
</Task>

</Tasks>
"""


class Check(unittest.TestCase):
    def setUp(self):
        patch = mock.patch("kitlib.platform.NAME", "windows")
        patch.start()
        self.addCleanup(patch.stop)

    def test_a_flagged_task_is_a_line(self):
        def read():
            return taskread.parse(XML.replace("Q:\\kit", ct.KIT))
        lines = ct.check(read=read)
        self.assertEqual(len(lines), 1, lines)
        self.assertIn(r"scheduled task \kit-daily-full starts python.exe, a console program", lines[0])

    def test_no_line_when_every_kit_task_is_carried(self):
        self.assertEqual(ct.check(read=lambda: [task(r"\kit-daily-full", PYW, CARRIED)]), [])


class Linux(unittest.TestCase):
    """On Linux a job opens no console: check says nothing
    and never reads."""

    def setUp(self):
        patch = mock.patch("kitlib.platform.NAME", "linux")
        patch.start()
        self.addCleanup(patch.stop)

    def test_check_is_empty_without_reading(self):
        def read():
            raise AssertionError("read on Linux")
        self.assertEqual(ct.check(read=read), [])


if __name__ == "__main__":
    unittest.main()
