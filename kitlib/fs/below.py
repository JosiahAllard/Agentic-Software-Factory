"""kitlib.fs.below: the regular file a plain path names below a folder, links seen through.

  file_below(root, path)   the real full path of that file, or None

`path` must be a kitlib.fs.names plain path (a `/`-path of plain names). The folder and the file
are both resolved (os.path.realpath), so a link or junction on the way is followed; the file
counts only when its real path is inside the folder's real path (case-blind where the system
is), is not the folder itself, and is a regular file. So a link that leaves the folder names
nothing, and one that comes back inside it is the folder. Nothing here writes.
"""
import os

from . import names


def file_below(root, path):
    """The real full path of the regular file that the plain path `path` names below the folder
    `root`, or None: no root, a path that is not plain, a file outside the folder's real path,
    the folder itself, or anything but a regular file."""
    if not root or not isinstance(root, str) or not names.plain_path(path):
        return None
    try:
        real_root = os.path.realpath(root)
        full = os.path.realpath(os.path.join(real_root, *path.split('/')))
        inside = (os.path.normcase(os.path.commonpath([real_root, full]))
                  == os.path.normcase(real_root))
    except (OSError, ValueError):
        return None
    if not inside or os.path.normcase(full) == os.path.normcase(real_root) \
            or not os.path.isfile(full):
        return None
    return full
