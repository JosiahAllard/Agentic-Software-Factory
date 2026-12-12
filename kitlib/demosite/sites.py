"""kitlib.demosite.sites: unpacking a demo site's zip into a fresh folder, refusing any zip that
could write outside it, link out of it, or grow past a byte cap.

  unpack(zip_path, dest, max_bytes)   the bytes unpacked into the new folder `dest`;
                                      SiteRefused when the zip is refused
  SiteRefused(message)                why the zip is refused
  MAX_FILES, MAX_CD_BYTES             members a zip may hold (folder entries counted), and the
                                      central directory's size cap (1 KiB a member)

Every check runs before anything is written, in this order:

- The central directory's size, read from the end record (zipfile._EndRecData, which reads the
  zip64 end record when there is one: its index zipfile._ECD_SIZE), is at most MAX_CD_BYTES,
  before zipfile.ZipFile reads that many bytes into memory and parses every entry. A file with
  no end record is refused.
- At most MAX_FILES members.
- Each member's name (one trailing `/` dropped for a folder entry) is a kitlib.fs.names plain
  path, exactly as written in the zip (so no `..`, absolute path, drive, backslash, NUL, device
  name, or case-blind Windows alias). A member stored or deflated (METHODS) is the only kind
  taken: zipfile decompresses bzip2, LZMA and zstd with no output bound and cuts to the
  declared size only afterwards, so one small read of such a member could fill memory before
  any byte is counted. An encrypted member (flag bit 0) is refused. The unix mode
  bits are read only from a member made on unix (create_system 3): a link, or any type but a
  regular file or folder, is refused.
- The members' declared sizes sum to at most `max_bytes`.
- No two paths are one path case-blind: one map, keyed by the lower-cased path, holds every
  file, folder entry and parent folder, so a second spelling of one path, a file where a folder
  is (or the reverse), and a file named twice are refused. A folder named both by an entry and
  as a parent is one folder.

Then the folders are made and each file is written with exclusive create, copied in chunks
with its real bytes counted against `max_bytes` (a header that lies about its size cannot
grow past it; zipfile also stops at the declared size and fails the CRC), and synced to disk.

Errors reading the zip (BadZipFile, a bad CRC among them; ValueError, a bad UTF-8 name among
them; zlib.error, EOFError, NotImplementedError for a zip version or flag zipfile cannot read,
struct.error, and an OSError while reading a member) are SiteRefused. An OSError writing `dest` stays an OSError: the store's
fault, not the zip's. On any failure `dest` is removed. Nothing here prints or exits.
"""
import os
import stat
import struct
import zipfile
import zlib

from kitlib.fs import names, rmtree

MAX_FILES = 10000
MAX_CD_BYTES = MAX_FILES * 1024
CHUNK = 64 << 10
METHODS = (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)     # the compressions read with a bound
READ_ERRORS = (zipfile.BadZipFile, ValueError, zlib.error, EOFError, NotImplementedError,
               struct.error, OSError)
_ENCRYPTED = 0x1
_UNIX = 3


class SiteRefused(Exception):
    """The zip is refused; the message says why."""


def _cd_size(fp):
    """The central directory's size from the zip's end record (zip64 when present)."""
    endrec = zipfile._EndRecData(fp)
    if not endrec:
        raise SiteRefused('the file is not a zip: it has no end record')
    return endrec[zipfile._ECD_SIZE]


def _member(info):
    """(path, is_folder) of one checked member; SiteRefused when it is refused."""
    name = info.orig_filename
    folder = name.endswith('/')
    path = name[:-1] if folder else name
    if name != info.filename or not names.plain_path(path):
        raise SiteRefused('the member %r is not a relative /-path of plain names' % name)
    if info.compress_type not in METHODS:
        raise SiteRefused('the member %s is compressed with method %d; only stored (0) and '
                          'deflated (8) are taken' % (path, info.compress_type))
    if info.flag_bits & _ENCRYPTED:
        raise SiteRefused('the member %s is encrypted' % path)
    if info.create_system == _UNIX:
        kind = stat.S_IFMT(info.external_attr >> 16)
        if kind not in (0, stat.S_IFREG, stat.S_IFDIR):
            raise SiteRefused('the member %s is a %s, not a file or folder'
                              % (path, 'link' if kind == stat.S_IFLNK else 'special file'))
    return path, folder


def _claim(seen, path, kind):
    """Record `path` as `kind` ('file' or 'folder') in `seen`, keyed case-blind; SiteRefused on
    a second spelling, a file and a folder at one path, or a file named twice."""
    key = path.lower()
    had = seen.get(key)
    if had is None:
        seen[key] = (path, kind)
        return
    if had[0] != path:
        raise SiteRefused('%s and %s are one path case-blind' % (had[0], path))
    if had[1] != kind:
        raise SiteRefused('%s is both a file and a folder' % path)
    if kind == 'file':
        raise SiteRefused('the file %s is in the zip twice' % path)


def _plan(zf, max_bytes):
    """([folder path, ...] parents first, [(info, path), ...] files) of a checked zip."""
    infos = zf.infolist()
    if len(infos) > MAX_FILES:
        raise SiteRefused('the zip holds %d members, over the cap of %d' % (len(infos), MAX_FILES))
    seen, files, declared = {}, [], 0
    for info in infos:
        path, folder = _member(info)
        declared += info.file_size
        if declared > max_bytes:
            raise SiteRefused('the zip unpacks to more than the cap of %d bytes' % max_bytes)
        parts = path.split('/')
        for i in range(1, len(parts)):
            _claim(seen, '/'.join(parts[:i]), 'folder')
        _claim(seen, path, 'folder' if folder else 'file')
        if not folder:
            files.append((info, path))
    folders = sorted((p for p, kind in seen.values() if kind == 'folder'),
                     key=lambda p: (p.count('/'), p))
    return folders, files


def _copy(zf, info, out, written, max_bytes):
    """Copy one member into the open file `out`; the running byte count."""
    try:
        src = zf.open(info)
    except READ_ERRORS as e:
        raise SiteRefused('the member %s cannot be read: %s' % (info.filename, e))
    with src:
        while True:
            try:
                chunk = src.read(CHUNK)
            except READ_ERRORS as e:
                raise SiteRefused('the member %s cannot be read: %s' % (info.filename, e))
            if not chunk:
                return written
            written += len(chunk)
            if written > max_bytes:
                raise SiteRefused('the zip unpacks to more than the cap of %d bytes' % max_bytes)
            out.write(chunk)


def unpack(zip_path, dest, max_bytes):
    """Unpack the zip at `zip_path` into the folder `dest`, which must not exist yet; the bytes
    written (module docstring). SiteRefused when the zip is refused; OSError when `dest` cannot
    be written. `dest` is removed on any failure."""
    os.mkdir(dest)
    done = False
    try:
        with open(zip_path, 'rb') as fp:
            try:
                size = _cd_size(fp)
                if size > MAX_CD_BYTES:
                    raise SiteRefused('the zip\'s central directory is %d bytes, over the cap '
                                      'of %d' % (size, MAX_CD_BYTES))
                fp.seek(0)
                zf = zipfile.ZipFile(fp)
            except READ_ERRORS as e:
                raise SiteRefused('the file is not a zip that can be read: %s' % e)
            with zf:
                folders, files = _plan(zf, max_bytes)
                for path in folders:
                    os.mkdir(os.path.join(dest, *path.split('/')))
                written = 0
                for info, path in files:
                    with open(os.path.join(dest, *path.split('/')), 'xb') as out:
                        written = _copy(zf, info, out, written, max_bytes)
                        out.flush()
                        os.fsync(out.fileno())
        done = True
        return written
    finally:
        if not done:
            rmtree.rmtree_force(dest, ignore_errors=True)
