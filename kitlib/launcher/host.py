"""What the launcher touches outside its own files, in one object so tests can fake it: the home
folder, the environment (process first, then the user's registry values), the process list, the
clock, opening a window, git check-ignore, a folder's git place, the home worktree (home.py),
stopping a process by pid and creation time, and recording a new session's pipe (pipes.py).
"""
import datetime
import os
import subprocess
import time

from kitlib import platform
from kitlib.config import user as kuser
from kitlib.launcher import lookup, window


class Host(object):
    def __init__(self, home=None, environ=None):
        self.home = home or kuser.home_dir()
        self.environ = os.environ if environ is None else environ
        self.session_spec = None        # kitlib.launcher.sessionsettings.Spec; tools/launch.py sets it
        self.root_cli = None            # host name -> that host's root command builder; tools/launch.py sets it

    def env(self, name):
        """The process value, then the user's registry value: a process started before the owner
        set a user variable still holds the old environment."""
        return self.environ.get(name) or kuser.user_env(name)

    def processes(self):
        return lookup.list_processes()

    def now(self):
        return datetime.datetime.now().astimezone()

    def open_window(self, text, **kw):
        """window.open_window: on Linux `kw` carries the session name and launcher.terminal
        (window.open_args); another host's window, its cli_host."""
        window.open_window(text, **kw)

    def git_ignored(self, repo, path):
        """True (ignored), False (not), or None (git could not say). Run console-less (a scheduled
        task), git gets no console window (kitlib.proc.job.no_window_flags)."""
        from kitlib.proc import job
        try:
            r = subprocess.run(['git', '-C', repo, 'check-ignore', '-q', path],
                               capture_output=True, text=True, timeout=30,
                               creationflags=job.no_window_flags(0))
        except (OSError, subprocess.SubprocessError):
            return None
        return {0: True, 1: False}.get(r.returncode)

    def place(self, folder):
        """kitlib.git.repo.classify(folder): MAIN, LINKED, NONE or UNKNOWN, and the work tree's top."""
        from kitlib.git import repo
        return repo.classify(folder)

    def home_worktree(self, main, path, whatif=False):
        """kitlib.launcher.home.ensure: the lines it says, or a LaunchError."""
        from kitlib.launcher import home
        return home.ensure(main, path, whatif)

    def own_pid(self):
        return os.getpid()

    def ctime(self, pid):
        from kitlib.proc import process
        return process.proc_ctime(pid)

    def command_line(self, pid, ctime):
        """The command line of the process (pid, ctime), or None when it is gone or reused."""
        from kitlib.proc import process
        return process.command_line(pid, ctime)

    def terminate(self, pid, ctime):
        """'killed', 'gone', 'reused' or 'denied' (kitlib.proc.process.terminate_verified)."""
        from kitlib.proc import process
        return process.terminate_verified(pid, ctime)

    def uptime_minutes(self):
        """Minutes since boot; inf when that cannot be read (or off Windows and Linux)."""
        try:
            return platform.uptime_minutes()
        except platform.PlatformUnsupported:
            return float('inf')

    def sleep(self, seconds):
        time.sleep(seconds)

    def record_pipe(self, settings, name, after_ms):
        """kitlib.launcher.pipes.record for a session just started: polls the peer registry for
        up to about 20 s; None when recorded, else the line to say."""
        from kitlib.launcher import pipes
        from kitlib.proc import process
        return pipes.record(settings, name, after_ms, process.proc_ctime, time.sleep, self.now)
