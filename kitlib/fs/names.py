"""kitlib.fs.names: Windows device names, which no file or folder the kit makes or serves may take.

  DEVICES                  con, prn, aux, nul, com1-com9, lpt1-lpt9
  device_name(segment)     whether one path segment names a device on Windows

Windows opens the device for such a name with any extension (`con.txt` is the console), so the
test is the segment's stem before its first dot, lower-cased. Nothing here touches the disk.
"""

DEVICES = frozenset(['con', 'prn', 'aux', 'nul'] + ['com%d' % i for i in range(1, 10)]
                    + ['lpt%d' % i for i in range(1, 10)])


def device_name(segment):
    """True when the path segment `segment` (one name, no separator) is a Windows device name,
    with or without an extension."""
    return segment.split('.')[0].lower() in DEVICES
