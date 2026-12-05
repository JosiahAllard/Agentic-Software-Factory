"""A stand-in for tools/machine_lock.py, given to comfy_gen.py as KIT_MACHINE_LOCK. Each call is
appended to STUB_LOCK_LOG as a JSON line {"argv": [...]}. STUB_LOCK_MODE says what it does:
  run          runs the command after `--` with MACHINE_LOCK_RUN set, and exits with its code
  refuse       prints the lock's refusal token and exits 6 (busy)
  refuse-down  prints the refusal token and GENERATOR UNAVAILABLE, and exits 2
  exit:N       prints nothing and exits N
  hang         starts a sleeping child (the stand-in for a ComfyUI the run started), writes
               {"comfy_gen": parent pid, "lock": own pid, "comfyui": child pid} to STUB_LOCK_PIDS,
               and sleeps
"""
import json
import os
import subprocess
import sys
import time


def main():
    argv = sys.argv[1:]
    with open(os.environ['STUB_LOCK_LOG'], 'a', encoding='utf-8') as f:
        f.write(json.dumps({'argv': argv}) + '\n')
    mode = os.environ.get('STUB_LOCK_MODE', 'run')
    if mode == 'run':
        cmd = argv[argv.index('--') + 1:]
        return subprocess.call(cmd, env=dict(os.environ, MACHINE_LOCK_RUN='stub-run-1'))
    if mode == 'refuse':
        print('[machine-lock] refused: busy (stand-in)', file=sys.stderr)
        return 6
    if mode == 'refuse-down':
        print('[machine-lock] refused: stand-in', file=sys.stderr)
        print('GENERATOR UNAVAILABLE: stand-in', file=sys.stderr)
        return 2
    if mode.startswith('exit:'):
        return int(mode.split(':', 1)[1])
    if mode == 'hang':
        child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(600)'],
                                 stdin=subprocess.DEVNULL)
        tmp = os.environ['STUB_LOCK_PIDS'] + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump({'comfy_gen': os.getppid(), 'lock': os.getpid(), 'comfyui': child.pid}, f)
        os.replace(tmp, os.environ['STUB_LOCK_PIDS'])
        time.sleep(600)
        return 0
    raise SystemExit('unknown STUB_LOCK_MODE %r' % mode)


if __name__ == '__main__':
    sys.exit(main())
