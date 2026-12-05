"""The machine facts of the contract's system area on Linux (kitlib.platform.api "System"):
whether this process is elevated (root), and the minutes since boot (/proc/uptime)."""
import os

UPTIME = '/proc/uptime'         # seconds since boot, first field


def is_admin():
    return os.geteuid() == 0


def uptime_minutes():
    try:
        with open(UPTIME, encoding='ascii') as f:
            return float(f.read().split()[0]) / 60.0
    except (OSError, ValueError, IndexError):
        return float('inf')
