"""The user's profile folder as Windows reports it (SHGetKnownFolderPath, FOLDERID_Profile); the
Windows twin of kitlib.platform.linux.paths.profile. Off Windows dll.windll raises
PlatformUnsupported."""


def profile():
    """The profile folder; OSError when Windows does not give one. ctypes loads here, not at
    import: kitlib.config.user imports this module, and a guard hook must not load ctypes."""
    import ctypes
    from ctypes import wintypes
    from kitlib.platform import dll

    class GUID(ctypes.Structure):
        _fields_ = [('d1', wintypes.DWORD), ('d2', wintypes.WORD), ('d3', wintypes.WORD),
                    ('d4', ctypes.c_ubyte * 8)]
    folder = GUID(0x5E6C858F, 0x0E22, 0x4760,
                  (ctypes.c_ubyte * 8)(0x9A, 0xFE, 0xEA, 0x33, 0x17, 0xB6, 0x71, 0x73))
    get = dll.windll('shell32').SHGetKnownFolderPath
    get.argtypes = [ctypes.POINTER(GUID), wintypes.DWORD, wintypes.HANDLE,
                    ctypes.POINTER(ctypes.c_wchar_p)]
    get.restype = ctypes.c_long
    free = dll.windll('ole32').CoTaskMemFree
    free.argtypes = [ctypes.c_void_p]
    path = ctypes.c_wchar_p()
    hr = get(ctypes.byref(folder), 0, None, ctypes.byref(path))
    try:
        if hr != 0 or not path.value:
            raise OSError('SHGetKnownFolderPath(FOLDERID_Profile) failed: 0x%08X' % (hr & 0xFFFFFFFF))
        return path.value
    finally:
        free(path)
