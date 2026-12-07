"""The rulings ledger's path checks, run before every read or write of it (docs/ledger.md "Path
checks"). Defence in depth beside the guard, which refuses only a direct edit of the ledger file.

`refusal(path)` is None when the path may be used, else one sentence saying why not and the fix.
The checks and the open that follows are separate calls (no lock), so a swap in between is not
caught. Three checks:

- reparse: the file and every existing folder above it, except the drive root, must not be a
  reparse point (a junction, a symlink or any other tag), read with os.lstat's
  st_file_attributes. Off Windows, which has no reparse points, a symlink (S_ISLNK of st_mode)
  is refused the same way. A swapped-in junction or link would point the ledger somewhere else.
- hard links: the file must have one link (st_nlink); another name would be an unguarded path.
- owner: the file and its own folder, where they exist, must be owned by this process's user,
  Administrators or SYSTEM (GetNamedSecurityInfoW). Off Windows the owner is os.lstat's st_uid,
  which must be this process's os.getuid() or 0 (root). An owner that cannot be read is a refusal.

A part that does not exist yet is skipped: the writer creates the file, and its folder. Nothing
here prints or exits.
"""
import os
import stat

from kitlib import platform

REPARSE_POINT = getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0x400)
ADMINISTRATORS = 'S-1-5-32-544'
SYSTEM = 'S-1-5-18'

_MISSING = (FileNotFoundError, NotADirectoryError)


REPARSE_FIX = ('point ledger_path at the real target, or move the ledger off OneDrive (a cloud '
               'placeholder)')
OWNER_FIX = 'check the owner (takeown, or icacls /setowner)'
OWNER_FIX_POSIX = 'check the owner (chown)'
LINK_FIX = 'remove the other links (fsutil hardlink list), or copy the file to a new one'


def refusal(path):
    """None when `path` may be read or written as the rulings ledger; else why not, with the fix."""
    full = os.path.abspath(path)
    head = 'the rulings ledger path %s is refused: ' % full
    p = full
    while os.path.dirname(p) != p:              # the drive root is not checked
        try:
            st = os.lstat(p)
        except _MISSING:
            st = None
        except OSError as exc:
            return head + 'cannot check %s (%s): check that this user may read it' % (p, exc)
        if st is not None and (getattr(st, 'st_file_attributes', 0) & REPARSE_POINT
                               or (platform.NAME != 'windows' and stat.S_ISLNK(st.st_mode))):
            return head + ('%s is a reparse point (a junction, symlink or other tag); the ledger '
                           'file and every folder above it must be plain: %s' % (p, REPARSE_FIX))
        if st is not None and p == full and stat.S_ISREG(st.st_mode) and st.st_nlink > 1:
            return head + ('the file has %d hard links, so an edit through another name reaches '
                           'it: %s' % (st.st_nlink, LINK_FIX))
        p = os.path.dirname(p)
    for p in (full, os.path.dirname(full)):
        if not os.path.lexists(p):
            continue
        if platform.NAME != 'windows':
            why = _posix_owner_refusal(p)
            if why:
                return head + why
            continue
        sid, why = owner_sid(p)
        if sid is None:
            return head + 'cannot read the owner of %s (%s): %s' % (p, why, OWNER_FIX)
        me, why = user_sid()
        if me is None:
            return head + 'cannot read this process\'s user (%s)' % why
        if sid not in (me, ADMINISTRATORS, SYSTEM):
            return head + ('%s is owned by %s, not by this user (%s), Administrators or SYSTEM: '
                           '%s' % (p, sid, me, OWNER_FIX))
    return None


# ------------------------------------------------------------------ POSIX owner

def owner_uid(path):
    """`(owner uid, None)` or `(None, why)` for a file or folder, off Windows. The tests' seam."""
    try:
        return os.lstat(path).st_uid, None
    except OSError as exc:
        return None, str(exc)


def _posix_owner_refusal(p):
    """None when `p` is owned by this process's uid or root; else why not, with the fix."""
    uid, why = owner_uid(p)
    if uid is None:
        return 'cannot read the owner of %s (%s): %s' % (p, why, OWNER_FIX_POSIX)
    me = os.getuid()
    if uid not in (me, 0):
        return ('%s is owned by uid %d, not by this user (uid %d) or root: %s'
                % (p, uid, me, OWNER_FIX_POSIX))
    return None


# ------------------------------------------------------------------ Windows security (ctypes)

_ME = []


def owner_sid(path):
    """`(owner SID text, None)` or `(None, why)` for a file or folder. The tests' seam."""
    if platform.NAME != 'windows':
        return None, 'the owner check is Windows only'
    from kitlib.platform.windows import pipe
    try:
        return pipe.path_owner_sid(path), None
    except platform.ProcError as exc:
        return None, exc.code


def user_sid():
    """`(this process's user SID text, None)` or `(None, why)`; cached once read."""
    if _ME:
        return _ME[0], None
    if platform.NAME != 'windows':
        return None, 'the owner check is Windows only'
    from kitlib.platform.windows import pipe
    try:
        _ME.append(pipe.process_sids(os.getpid())[0])
    except platform.ProcError as exc:
        return None, exc.code
    return _ME[0], None
