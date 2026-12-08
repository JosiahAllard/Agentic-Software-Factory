"""Hyper-V's PowerShell module, for the kit's reference VM (kitlib.tooldeps.linuxvm; docs/
linux-support-plan.md "Running tests on the reference VM").

  state(name, run, timeout)     {'state': 'Running'|'Off'|'Saved'|..., 'uptime_s': int} of VM
                                `name` (Get-VM)
  start(name, run, timeout)     Start-VM
  stop(name, run, timeout, turn_off=False)
                                Stop-VM -Force: a guest shutdown; turn_off: -TurnOff, power cut
  ipv4(name, run, timeout)      the IPv4 addresses the host's neighbor table gives the VM's
                                adapters' MAC addresses (Get-VMNetworkAdapter, Get-NetNeighbor),
                                in its order; [] when it has none

`run` has subprocess.run's signature and is handed in, as for process.process_rows (callers hand
kitlib.proc.spawn.run: no console window). Each call is one PowerShell child, killed by `run` at
`timeout` seconds: subprocess.TimeoutExpired passes through. A non-zero PowerShell exit (the user
not in Hyper-V Administrators, Hyper-V off, no VM of that name) raises HyperVError with
PowerShell's own message. Nothing Windows-only is imported, so the module imports on any platform;
off Windows `run` finds no powershell and raises its OSError.
"""
import json
import re

from . import console

_NAME = re.compile(r'^[A-Za-z0-9._-]+$')
_MESSAGE_CHARS = 400


class HyperVError(OSError):
    """PowerShell exited non-zero; str() is its message (`.code` its exit code)."""

    def __init__(self, message, code=None):
        OSError.__init__(self, message)
        self.code = code


def _quoted(name):
    if not _NAME.match(name or ''):
        raise ValueError('not a VM name the kit runs: %r' % (name,))
    return "'%s'" % name


def _ps(body, run, timeout):
    """PowerShell's stdout for script `body`; HyperVError on a non-zero exit."""
    script = ("$ErrorActionPreference = 'Stop'; $ProgressPreference = 'SilentlyContinue'; "
              + body)
    r = run(['powershell', '-NoProfile', '-NonInteractive', '-Command', script],
            capture_output=True, encoding=console.output_encoding(0), errors='replace',
            timeout=timeout)
    if r.returncode != 0:
        text = ' '.join(line.strip() for line in (r.stderr or r.stdout or '').splitlines()
                        if line.strip())
        raise HyperVError(text[:_MESSAGE_CHARS] or 'powershell exit %d' % r.returncode,
                          r.returncode)
    return r.stdout or ''


def _json(text, what):
    try:
        return json.loads(text.strip() or 'null')
    except ValueError:
        raise HyperVError('%s: PowerShell gave no JSON: %r' % (what, text.strip()[:200])) from None


def state(name, run, timeout):
    out = _ps("$v = Get-VM -Name %s; [pscustomobject]@{state = [string]$v.State; "
              "uptime_s = [int64]$v.Uptime.TotalSeconds} | ConvertTo-Json -Compress"
              % _quoted(name), run, timeout)
    data = _json(out, 'Get-VM %s' % name)
    if (not isinstance(data, dict) or not isinstance(data.get('state'), str)
            or type(data.get('uptime_s')) is not int):
        raise HyperVError('Get-VM %s: not a state and an uptime: %r' % (name, data))
    return {'state': data['state'], 'uptime_s': data['uptime_s']}


def start(name, run, timeout):
    _ps('Start-VM -Name %s' % _quoted(name), run, timeout)


def stop(name, run, timeout, turn_off=False):
    _ps('Stop-VM -Name %s -Force%s' % (_quoted(name), ' -TurnOff' if turn_off else ''),
        run, timeout)


def ipv4(name, run, timeout):
    out = _ps("$ips = @(); foreach ($a in @(Get-VMNetworkAdapter -VMName %s)) { "
              "$m = $a.MacAddress -replace '(..)(?!$)', '$1-'; "
              "$ips += @(Get-NetNeighbor -LinkLayerAddress $m -ErrorAction SilentlyContinue "
              "| Where-Object AddressFamily -eq IPv4 | ForEach-Object { [string]$_.IPAddress }) }; "
              "ConvertTo-Json -InputObject @($ips) -Compress" % _quoted(name), run, timeout)
    data = _json(out, 'the addresses of %s' % name)
    if isinstance(data, str):
        data = [data]
    if not isinstance(data, list):
        raise HyperVError('the addresses of %s: not a list: %r' % (name, data))
    seen = []
    for ip in data:
        if isinstance(ip, str) and ip and ip not in seen:
            seen.append(ip)
    return seen
