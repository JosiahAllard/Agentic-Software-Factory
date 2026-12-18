# Linux support: what is still open

Linux support is built through slice 14 of the original plan: the platform seam
(docs/modules/base-design.md "Contract"), the Linux backends under `kitlib/platform/linux/`, the
guard's Linux path rules, machine setup (docs/machine-setup.md "Linux"), scheduled jobs, session
windows (docs/launcher.md "The window") and per-platform hook manifests. The code and its docstrings
carry what was built. This file keeps only the open slices and the live proofs that need a Linux
machine. Status read from the code at the base of the work that cut it down.

Goal (the owner's): the whole kit runs on Linux out of the box, on any distribution, at parity with
Windows; macOS is out. Peer messaging comes after parity. The bridge stays Windows only. CI for Linux
and Windows is a later phase. Windows behaviour does not change: each slice keeps the Windows path as
it was and is proved with the existing Windows suite.

## Open slices

15. **Peer messaging.** Peer messaging is built: `hosts/claude/adapter/peer.py` writes to Claude
    Code's Linux Unix socket through `kitlib/platform/linux/unixsock.py`. The bridge (`optional/bridge/`)
    stays Windows only, by the owner's decision: the hub reaches Linux agents through peer
    messaging. The first live proof on Linux failed on the reply address: the session's
    reply to the push's `from` failed with ENOENT. Its re-run with no reply address passed (run
    r-20261209T211557Z-9756c7). Still open:
    `kitlib/machinesetup/procwatch.py`. Risk High (networking).
16. **Docs, the rest.** The owner setup docs' Linux blocks, and sorting the docs that mention
    PowerShell: most are Windows-internal and should say so.
17. **CI legs.** There is no `.github`. `.github/workflows/` legs on the owner's self-hosted Linux
    runner (any Linux build, a VM included; real hardware and GPUs) and a Windows leg, Python at the
    version the kit runs on, git configured with a throwaway identity. The Linux leg starts as the
    ratchet (tools/ci_ratchet.py; docs/test-tools.md "Platform markers and the ratchet"), moves to
    `tools/kit_tests.py`, then to `gate.py --full` with a CI lock profile. CI adds only strictness:
    nothing in the landing path reads it until the owner says so. Proof: the Linux leg is green on
    the baseline and a planted failure fails it.

## Other open work

- Build-daemon sparing on Linux: `kitlib/proc/tcp.py` reads the listeners and the established
  connections from /proc/net/tcp and tcp6, a connection's owners from the socket inodes in
  /proc/<pid>/fd (`kitlib/platform/linux/tcp.py`), so `kitlib/proc/daemons.py` judges a daemon
  there as on Windows. Left to check: the end-of-run check (`daemons.find` in
  `kitlib/lock/run_end.py` and `run_held.py`) on a Linux run. In no slice.
- The allowlist in `tests/platform/test_no_os_checks.py` of files that still read `os.name` or
  `sys.platform` themselves only shrinks.
- The end-to-end landing tests skip on Linux (some carry `windows_only`), so a landing has not run
  end to end there.
- The delegation runner (`kitlib/delegations/place.py`, `run.py`) is Windows only by design (drive
  paths, `.exe`, winreg); its tests that hand it a drive path or need a junction or the real
  registry carry `windows_only`.
- ssh-agent, gpg-agent and a desktop's gcr agent stay unread processes in the worktree holders
  search, so a removal while one runs still falls to the owner (docs/worktree-remove.md "Classify").
- Pid namespaces: queue entries and background runs carry no `pidns` and no `jobns`; `giveback.py`
  and the lock status read a record's pid as this namespace's; the holders search does not look
  inside a W1 job. Each is safe today; a later record.
- macOS: out of scope. On darwin the seam picks no backend (`kitlib.platform.NAME` is
  'unsupported') and `tools/kit.py` refuses it. WSL is refused until after native parity (a kit in
  WSL beside the Windows kit would keep a second lock store for the same CPUs and memory).

## Live proofs still open

Each is a manual run on a Linux machine (the reference VM below) until CI exists:

- A landing end to end on a throwaway repository.
- The VM's live /sys run (`tests/lock/test_layout_linux.py` `LiveSys`).
- A timer fires once on the VM, and a cron entry on a box without user systemd.
- The posix-only run of the hook lines (`tests/hookrun/test_hook_linux.py`).
- Machine setup on a fresh Ubuntu 24.04 VM with the delegation drop-in ends with no problems and the
  lock status shows S1; machine setup in a default Docker container probes to its lower tier and the
  lock status shows it as such. No proof claims strong containment in a container.

Before each backend slice lands, a manual run of `tools/ci_ratchet.py` at the branch tip on the
reference VM (Ubuntu 24.04, systemd, the delegation drop-in) and on one weak-mode box or container.
A VM on the owner's machine is outside the lock's view, so the VM run books the machine lock from the
host as heavy.

After each Claude Code update, re-run the tree-kill probe: the kit's detach and its lack of a pid shield on Linux rest on how Claude Code kills a call's tree (probe scripts on the reference VM, below).

Inferred from the Claude Code 2.1.323 bundle, not yet seen live (the live proof, slice 15):
its Linux messaging address, a Unix socket under a `cc-socks` folder (`peer.SOCK_DIRS`,
`SOCK_NAME`), and its `procStart`, a `ps -o lstart` text. Unknown, to probe: its
managed settings path (`/etc/claude-code`, machine setup step 5), and how the owner's self-hosted
runner delegates cgroups to the runner user (slice 17).

## Running tests on the reference VM

The reference VM is the Hyper-V guest `kit-linux-ref` on the owner's machine: Ubuntu, 4 vCPUs,
user `kitvm`, reached by ssh with the key `~/.ssh/kit-linux-ref_ed25519` and its host key pinned
under the alias `kit-linux-ref`. One command runs a test step on it, from the Windows host:

```
python <kit>/tools/linux_vm.py run -C <worktree> --repo <repo> --slug <slug> [--rev <rev>] -- python3 -m unittest -v <module>[.<Class>] ... > <scratch>\<log> 2>&1
```

What it does, in order (`kitlib/tooldeps/linuxvm.py`):

1. Books the host's machine lock: kind `test` (the VM's 4 vCPUs are two of the host's cpu slots;
   the VM is outside the lock's view) and the resource `vm:kit-linux-ref`, which keeps two VM runs
   apart. It waits up to 60 min for the slot.
2. Starts the VM if it is off (Start-VM), and records that the kit started it: the marker
   `vm/kit-linux-ref.json` in the lock store (docs/lock-api.md). A VM that is running is used as
   it is. Saved, Paused or any other state is refused: resume it or shut it down first. Then it
   waits up to 180 s for ssh to answer. The address changes at each boot, so it is read from the
   VM's adapter (its MAC address in the host's neighbor table); every address found is tried.
   ssh's BatchMode makes a missing key fail at once rather than prompt, and a refused key or host
   key fails the run at once.
3. Syncs a commit, never the working tree: `<rev>` (default HEAD) through
   `git archive | ssh tar -x` into `~/kit-runs/<slug>`, a folder of its own, then `git init` and
   one commit there, so the folder is a git work tree.
4. Runs the command there over ssh: the script goes to `bash -s` on ssh's stdin, so a command's
   length has no local ssh argument limit (Git's ssh cuts an argument at about 8k characters; the
   VM's kernel still caps one exec argument at 128 KiB). Each word after `--` is one word on the
   VM; put shell syntax in `bash -c '...'`. Then the containment tier the tests saw:
   `python3 -c "from kitlib.platform.linux import contain; print(contain.probe().text)"`.
   The output is the run's whole output; read the log when the run ends.
5. Collects: removes `~/kit-runs/<slug>`, then lists any `pmkit-*` user unit and any `kitvm`
   python3 process. Each one is a `LEFT BEHIND:` line: report it, never leave it running.
6. Ends the VM, whatever happened (pass, fail, ssh not ready, an error, Ctrl+C, a lock stop):
   only when the kit started it (the marker matches the VM's boot) and no other run holds or
   waits for `vm:kit-linux-ref`. The stop is a guest shutdown (Stop-VM) for up to 120 s, then
   a power cut (Stop-VM -TurnOff) with the line `the guest did not shut down within 120 s:
   turned off`. A VM the owner started by hand is left running. Then the slot is released.

Exit codes: the command's own (the last line is `linux_vm: the command exited N`); 1 when the
machine lock stopped the run; 2 usage; 3 when the VM could not be used and nothing ran (one
`REFUSED:` or `FAILED:` line: not on Windows, Hyper-V refused, for instance the user is not in
Hyper-V Administrators, Get-VM or Start-VM gave no answer in 30 s, a state other than Off or
Running, no ssh in 180 s or ssh refusing the key, the marker not written, the sync failed, the VM
lock not had in time); 4 for the machine lock's own 1 or 2; the lock's 6, 8 (`REFUSED: the machine
lock gave vm:kit-linux-ref no slot within 60 min ...`), 10, 11 and 12 as they are. An ssh that
drops mid-command exits 255, which reads as the command's code.

A run that died leaves the VM on: the next run's end stops it, or the hub's `linux-vm-sweep` job
(every 15 min, docs/hub-push.md "Timed jobs") runs `linux_vm.py sweep`, which stops it when the
kit started it and no run holds the resource. Every power change is made under the VM lock
`vm/kit-linux-ref.lock` in the lock store, so a sweep and a run never change the VM together.
