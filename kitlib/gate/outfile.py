"""A branch gate's claim on its output file (docs/gate-records.md "Whose run a log is").

Two gate calls whose stdout is the same file (two shells' `gate.py ... > gate-full.log` in one
shared scratch folder) each write at their own file position: the later call's shell truncates
the file and its header lands at the start, so the earlier run's log begins with the other run's
`gate <branch> at <tip>` and budget lines. So a branch gate whose stdout is a disk file takes the
platform's exclusive file lock (kitlib.platform.lock_fd: one byte far past any log's end on
Windows, a flock on Linux) before it says anything; a second gate on the same file finds it held
and is REFUSED before its header. The lock is taken on the gate's own descriptor of that file,
opened non-inheritable, never on stdout itself: on Linux a lock on stdout would be shared by every
child that inherits it and outlive the gate. So the claim ends with the gate's process (or
Claim.release) on both systems, and nothing is left to go stale. It covers no byte anyone reads
or writes. A stdout that is not a disk file (a console, a pipe, NUL; PowerShell 5.1's `>` writes
the file itself, through a pipe) claims nothing.
"""
import os
import stat

import kitlib.platform

# The claimed byte on Windows, (0x7FFFFFF0 << 32): past any log's end, and the byte gates of
# earlier kits claim, so they and this one still exclude each other.
CLAIM_AT = 0x7FFFFFF0 << 32
FLAGS = (os.O_RDONLY | getattr(os, 'O_BINARY', 0) | getattr(os, 'O_NOINHERIT', 0)
         | getattr(os, 'O_CLOEXEC', 0))


class Claim:
    """The claim one gate holds on its output file, through its own descriptor `fd`, until
    release() or the process ends."""

    def __init__(self, fd):
        self.fd = fd

    def release(self):
        fd, self.fd = self.fd, None
        if fd is None:
            return
        try:
            kitlib.platform.unlock_fd(fd, CLAIM_AT)
        except OSError:
            pass                 # the close below drops it too
        finally:
            os.close(fd)


def refusal(path):
    where = path or 'its stdout file'
    return ['REFUSED: this gate\'s output file %s is the output of another gate run that is still '
            'running; a second gate writing into it would put its lines among that run\'s; '
            'nothing ran' % where,
            'Instead: give each gate run its own log file, named after the branch and tip '
            '(gate-<branch slug>-<tip>.log), or wait for that run to end; every other line in '
            'that file is the other run\'s']


def _warning(why):
    return ('WARNING: the gate could not claim its output file (%s): a second gate writing into '
            'it is not refused' % why)


def claim(stream):
    """(Claim or None, refused, warning) for the gate whose stdout is `stream`: a disk file
    another gate holds is (None, the REFUSED lines, None); a disk file is (Claim, None, None); no
    file descriptor, one os.fstat cannot read, or not a disk file, is (None, None, None); a file
    whose path is unknown, or a lock the OS refuses for another reason, is (None, None, a WARNING
    line), and the gate runs (fail open)."""
    try:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            return None, None, None
        path = kitlib.platform.fd_path(stream.fileno())
    except (AttributeError, OSError, ValueError):
        return None, None, None
    if not path:
        return None, None, _warning('its path is not known')
    try:
        fd = os.open(path, FLAGS)
    except OSError as e:
        return None, None, _warning(e)
    try:
        kitlib.platform.lock_fd(fd, CLAIM_AT)
    except BlockingIOError:
        os.close(fd)
        return None, refusal(path), None
    except OSError as e:
        os.close(fd)
        return None, None, _warning(e)
    except BaseException:        # anything else (a backend that cannot load) leaks nothing
        os.close(fd)
        raise
    return Claim(fd), None, None
