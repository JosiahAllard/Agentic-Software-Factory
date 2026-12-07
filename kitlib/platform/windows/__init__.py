"""The Windows backend of the seam: the Win32 bindings (win32) and every Windows primitive (cpu,
process, filelock, system, job, console, tcp, pipe, shield, winwatch, registry). The contract's
names (kitlib.platform.api.NAMES) are cpu's, process's, filelock's and system's own functions,
unchanged (docs/modules/base-design.md "Contract"), asked for through kitlib.platform.backend().

A name is imported when first asked for, never on import: importing a submodule (console, which
`import kitlib` loads) imports this package, and that stays free of ctypes."""
import importlib

_FROM = {'cpu': ('threads', 'all_mask', 'l3_domains'),
         'process': ('alive', 'proc_ctime', 'own_ctime', 'ancestry', 'descendants', 'command_line',
                     'kill_tree', 'memory_mb', 'affinity_of', 'set_affinity',
                     'process_rows', 'private_bytes'),
         'filelock': ('lock_fd', 'unlock_fd', 'fd_path'),
         'system': ('is_admin', 'uptime_minutes')}

__all__ = ['alive', 'proc_ctime', 'own_ctime', 'ancestry', 'descendants', 'command_line',
           'kill_tree', 'process_rows', 'threads', 'all_mask', 'l3_domains', 'memory_mb', 'affinity_of',
           'set_affinity', 'lock_fd', 'unlock_fd', 'fd_path', 'is_admin', 'uptime_minutes', 'private_bytes']


def __getattr__(name):
    for module, names in _FROM.items():
        if name in names:
            return getattr(importlib.import_module(__name__ + '.' + module), name)
    raise AttributeError('module %r has no attribute %r' % (__name__, name))
