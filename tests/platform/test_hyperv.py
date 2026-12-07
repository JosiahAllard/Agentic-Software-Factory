"""kitlib.platform.windows.hyperv: the PowerShell each call runs, its JSON read back, and a
non-zero exit as HyperVError, on a fake run (no PowerShell starts)."""
import subprocess
import types
import unittest

from kitlib.platform.windows import hyperv


class FakeRun(object):
    """subprocess.run's stand-in: records each argv and keyword set; answers (code, out, err) or
    raises the exception it is given."""

    def __init__(self, code=0, out='', err='', raises=None):
        self.code, self.out, self.err, self.raises = code, out, err, raises
        self.calls = []

    def __call__(self, argv, **kw):
        self.calls.append((argv, kw))
        if self.raises is not None:
            raise self.raises
        return types.SimpleNamespace(returncode=self.code, stdout=self.out, stderr=self.err)

    def script(self):
        argv, _kw = self.calls[-1]
        return argv[-1]


class Calls(unittest.TestCase):
    def test_state_reads_get_vm_as_json_with_its_timeout(self):
        run = FakeRun(out='{"state":"Running","uptime_s":4521}\r\n')
        self.assertEqual(hyperv.state('kit-linux-ref', run, 30),
                         {'state': 'Running', 'uptime_s': 4521})
        argv, kw = run.calls[0]
        self.assertEqual(argv[:4], ['powershell', '-NoProfile', '-NonInteractive', '-Command'])
        self.assertIn("Get-VM -Name 'kit-linux-ref'", argv[4])
        self.assertIn("$ErrorActionPreference = 'Stop'", argv[4])
        self.assertEqual(kw['timeout'], 30)
        self.assertTrue(kw['capture_output'])
        self.assertTrue(kw['encoding'])

    def test_start_and_stop_ask_hyper_v_for_what_they_say(self):
        run = FakeRun()
        hyperv.start('kit-linux-ref', run, 30)
        self.assertIn("Start-VM -Name 'kit-linux-ref'", run.script())
        hyperv.stop('kit-linux-ref', run, 120)
        self.assertIn("Stop-VM -Name 'kit-linux-ref' -Force", run.script())
        self.assertNotIn('-TurnOff', run.script())
        hyperv.stop('kit-linux-ref', run, 60, turn_off=True)
        self.assertIn('-Force -TurnOff', run.script())
        self.assertEqual([kw['timeout'] for _argv, kw in run.calls], [30, 120, 60])

    def test_ipv4_reads_the_neighbor_table_by_the_adapters_mac(self):
        run = FakeRun(out='["172.20.1.5","172.20.1.5","fe80::1x",""]')
        self.assertEqual(hyperv.ipv4('kit-linux-ref', run, 30), ['172.20.1.5', 'fe80::1x'])
        self.assertIn("Get-VMNetworkAdapter -VMName 'kit-linux-ref'", run.script())
        self.assertIn('Get-NetNeighbor -LinkLayerAddress', run.script())
        self.assertIn('ConvertTo-Json -InputObject @($ips)', run.script())

    def test_ipv4_takes_one_bare_string_and_an_empty_list(self):
        self.assertEqual(hyperv.ipv4('kit-linux-ref', FakeRun(out='"10.0.0.7"'), 30), ['10.0.0.7'])
        self.assertEqual(hyperv.ipv4('kit-linux-ref', FakeRun(out='[]'), 30), [])


class Failures(unittest.TestCase):
    def test_a_non_zero_exit_is_hyperv_error_with_powershells_message(self):
        run = FakeRun(code=1, err="Get-VM : Hyper-V was unable to find a virtual machine with name\r\n"
                                   "\"kit-linux-ref\".\r\n")
        with self.assertRaises(hyperv.HyperVError) as cm:
            hyperv.state('kit-linux-ref', run, 30)
        self.assertIn('unable to find a virtual machine', str(cm.exception))
        self.assertEqual(cm.exception.code, 1)
        self.assertIsInstance(cm.exception, OSError)

    def test_a_timeout_passes_through(self):
        run = FakeRun(raises=subprocess.TimeoutExpired(['powershell'], 30))
        with self.assertRaises(subprocess.TimeoutExpired):
            hyperv.start('kit-linux-ref', run, 30)

    def test_output_that_is_not_a_state_is_hyperv_error(self):
        for out in ('', 'not json', '{"state":"Running"}', '{"state":"Off","uptime_s":true}', '[]'):
            with self.subTest(out=out):
                with self.assertRaises(hyperv.HyperVError):
                    hyperv.state('kit-linux-ref', FakeRun(out=out), 30)

    def test_a_name_that_would_need_quoting_is_refused_before_any_start(self):
        run = FakeRun()
        with self.assertRaises(ValueError):
            hyperv.start("x'; Stop-Computer; '", run, 30)
        self.assertEqual(run.calls, [])


if __name__ == '__main__':
    unittest.main()
