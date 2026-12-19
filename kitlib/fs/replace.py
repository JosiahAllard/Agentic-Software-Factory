"""kitlib.fs.replace: os.replace that waits out a reader holding the target open.

On Windows a rename over a file another process has open without delete sharing (an indexer, an
antivirus scan, a reader in another tool) fails with PermissionError for as long as that handle
stays open, usually a few milliseconds. replace() retries only that error, every PAUSE seconds for
at most WAIT seconds, then raises it. Any other OSError is raised at once. remove() is the same
for os.remove, and a file already gone is success. read_text() is the same for a reader's open of
a file being replaced. place_new() moves a file in only where the
target is absent. MISSING is the exceptions an open or stat raises for a path that is not there:
FileNotFoundError, and NotADirectoryError, which Linux raises for a path below a file (Windows
raises FileNotFoundError for both).
"""
import os
import time

from kitlib import platform

WAIT = 2.0      # seconds a refused replace is retried (kitlib.lock.store.write_json's bound)
PAUSE = 0.05    # seconds between its tries

MISSING = (FileNotFoundError, NotADirectoryError)   # a path that is not there, on either platform


def replace(src, dst, wait=None, pause=None):
    """os.replace(src, dst), retried on PermissionError for `wait` seconds (default WAIT)."""
    deadline = time.monotonic() + (WAIT if wait is None else wait)
    pause = PAUSE if pause is None else pause
    while True:
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if time.monotonic() >= deadline:
                raise
        time.sleep(pause)


def read_text(path, wait=None, pause=None):
    """The UTF-8 text of the file at `path`, its open retried on PermissionError for `wait`
    seconds (default WAIT), as a record being replaced refuses a reader for a moment. A directory
    (Windows refuses its open the same way), a missing file and any other OSError are raised at
    once; a refusal that outlasts the wait is raised."""
    deadline = time.monotonic() + (WAIT if wait is None else wait)
    pause = PAUSE if pause is None else pause
    while True:
        try:
            with open(path, encoding='utf-8') as f:
                return f.read()
        except PermissionError:
            if os.path.isdir(path) or time.monotonic() >= deadline:
                raise
        time.sleep(pause)


def remove(path, wait=None, pause=None):
    """os.remove(path), retried on PermissionError for `wait` seconds (default WAIT); a file
    that is already gone is not an error."""
    deadline = time.monotonic() + (WAIT if wait is None else wait)
    pause = PAUSE if pause is None else pause
    while True:
        try:
            os.remove(path)
            return
        except FileNotFoundError:
            return
        except PermissionError:
            if time.monotonic() >= deadline:
                raise
        time.sleep(pause)


def place_new(src, dst, wait=0, pause=None):
    """Move `src` to `dst` only when `dst` is absent; True when it was moved, False when `dst`
    was already there (`src` is then untouched). A POSIX rename would replace `dst`, so on Linux
    it is os.link of `src`, then `src` removed (a leftover `src` is not a failure: `dst` is
    written); elsewhere os.rename, which refuses an existing target on Windows, retried on
    PermissionError for `wait` seconds (default none). Any other OSError is raised, `src` kept."""
    if platform.NAME == 'linux':
        try:
            os.link(src, dst)
        except FileExistsError:
            return False
        try:
            os.remove(src)
        except OSError:
            pass
        return True
    deadline = time.monotonic() + wait
    pause = PAUSE if pause is None else pause
    while True:
        try:
            os.rename(src, dst)
            return True
        except FileExistsError:
            return False
        except PermissionError:
            if time.monotonic() >= deadline:
                raise
        time.sleep(pause)
