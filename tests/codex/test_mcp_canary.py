import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from hosts.codex.adapter.command_canary import sse_body, tool_routes
from hosts.codex.adapter.mcp_canary import (INCONCLUSIVE, SLOW_SECONDS, ProbeServer, facts, payload,
                                            resolve_tool)
from kitlib.backlog import policy
from kitlib.host import registry


def _record(pid=10, write='written', matched=None, ancestors=('codex.exe', 'python.exe')):
    return {'pid': pid, 'ppid': 1, 'write': write, 'ancestors': list(ancestors),
            'matched': matched if matched is not None else {'image': 'codex.exe', 'depth': 0},
            'cli_role': None, 'unowned': 'it runs under codex.exe',
            'env': {'PM_KIT_ROLE': None, 'PM_KIT_SESSION_NAME': None, 'PM_KIT_ROOT': 'K'}}


def _scenarios(**b):
    a = {'lock': _record(write='written'), 'fwd': dict(_record(), env={
             'PM_KIT_ROLE': 'worker', 'PM_KIT_SESSION_NAME': 'mcp-canary', 'PM_KIT_ROOT': 'K'}),
         'lock_env_vars': '["PM_KIT_ROOT"]', 'session_name_canary_added': True,
         'slow': {'seconds': 60.2, 'output': {'raw': 'timed out awaiting tools/call after 60s'}},
         'exit': 0, 'stderr_tail': ''}
    rec = {'threads': [_record(pid=10), _record(pid=11)], 'app_server_pid': 1, 'control': 'denied'}
    rec.update(b)
    return a, rec


class Server(unittest.TestCase):
    def call(self, name, args):
        return ProbeServer().call(name, args)

    def test_probe_reports_its_environment_write_and_owner_view(self):
        tree = mock.patch.object(registry, 'ancestor_images', return_value=['codex.exe', 'explorer.exe'])
        with tempfile.TemporaryDirectory() as folder, tree, \
                mock.patch.object(policy, '_REAL_TREE', []), \
                mock.patch.dict(os.environ, {'PM_KIT_ROLE': 'worker', 'PM_KIT_ROOT': 'K'}, clear=False):
            os.environ.pop('PM_KIT_SESSION_NAME', None)
            target = Path(folder) / 'outside.txt'
            result, is_error = self.call('probe', {'target': str(target)})
            self.assertFalse(is_error)
            self.assertEqual(result['write'], 'written')
            self.assertTrue(target.is_file())
            self.assertEqual(result['env'], {'PM_KIT_ROLE': 'worker', 'PM_KIT_SESSION_NAME': None,
                                             'PM_KIT_ROOT': 'K'})
            self.assertEqual(result['matched'], {'image': 'codex.exe', 'depth': 0})
            self.assertEqual(result['pid'], os.getpid())
            self.assertEqual(self.call('probe', {'target': str(target)})[0]['write'], 'exists')

    def test_probe_names_a_denied_write_and_an_unread_tree(self):
        with tempfile.TemporaryDirectory() as folder, \
                mock.patch.object(Path, 'write_text', side_effect=PermissionError), \
                mock.patch.object(registry, 'ancestor_images', side_effect=OSError), \
                mock.patch.object(policy, '_REAL_TREE', []):
            result, _ = self.call('probe', {'target': str(Path(folder) / 'x.txt')})
        self.assertEqual(result['write'], 'denied:PermissionError')
        self.assertEqual(result['matched'], 'unread:OSError')

    def test_slow_answers_after_its_seconds_and_bad_args_are_errors(self):
        self.assertEqual(self.call('slow', {'seconds': 0})[0]['slept'], 0)
        self.assertTrue(self.call('slow', {})[1])

    def test_wire_lists_both_tools(self):
        answer = ProbeServer().handle({'jsonrpc': '2.0', 'id': 1, 'method': 'tools/list'})
        self.assertEqual([tool['name'] for tool in answer['result']['tools']], ['probe', 'slow'])


class Facts(unittest.TestCase):
    def test_server_write_with_control_denied_is_outside_the_sandbox(self):
        self.assertEqual(facts(*_scenarios(), None)['1_sandbox']['observed'], 'outside the sandbox')
        denied = [_record(write='denied:PermissionError')] * 2
        self.assertEqual(facts(*_scenarios(threads=denied), None)['1_sandbox']['observed'], 'sandboxed')

    def test_control_mismatch_leaves_the_sandbox_inconclusive(self):
        found = facts(*_scenarios(control='error: native permission write probe differs'), None)
        self.assertEqual(found['1_sandbox']['observed'], INCONCLUSIVE)

    def test_environment_table_names_each_server(self):
        found = facts(*_scenarios(), None)['2_environment']['observed']
        self.assertIn('lock: PM_KIT_ROLE=unset, PM_KIT_SESSION_NAME=unset, PM_KIT_ROOT=set', found)
        self.assertIn('fwd: PM_KIT_ROLE=set, PM_KIT_SESSION_NAME=set, PM_KIT_ROOT=set', found)

    def test_equal_thread_pids_are_shared(self):
        self.assertEqual(facts(*_scenarios(), None)['3_process']['observed'], 'one per session')
        shared = [_record(pid=7), _record(pid=7)]
        self.assertEqual(facts(*_scenarios(threads=shared), None)['3_process']['observed'], 'shared')

    def test_timeout_cut_off_or_over_the_slow_call(self):
        a, b = _scenarios()
        self.assertEqual(facts(a, b, None)['4_timeout']['observed'], 'cut off after 60.2 s')
        a['slow'] = {'seconds': 90.1, 'output': {'slept': SLOW_SECONDS, 'pid': 3}}
        self.assertEqual(facts(a, b, None)['4_timeout']['observed'], 'over %d s' % SLOW_SECONDS)
        a['slow'] = {'seconds': 0.0, 'output': {'raw': 'MCP tool call requires approval'}}
        self.assertEqual(facts(a, b, None)['4_timeout']['observed'], INCONCLUSIVE)

    def test_unowned_found_only_in_the_servers_own_ancestors(self):
        found = facts(*_scenarios(), None)['5_unowned']['observed']
        self.assertIn('b_1: found codex.exe at depth 0', found)
        stray = [_record(ancestors=('python.exe',)), _record(matched='unread:OSError')]
        found = facts(*_scenarios(threads=stray), None)['5_unowned']['observed']
        self.assertIn('b_1: %s' % INCONCLUSIVE, found)
        self.assertIn('b_2: unread', found)

    def test_a_canary_already_unowned_cannot_observe_fact_five(self):
        found = facts(*_scenarios(), 'it runs under codex.exe')['5_unowned']['observed']
        self.assertEqual(found, INCONCLUSIVE)


class Provider(unittest.TestCase):
    def test_namespaced_mcp_tool_resolves_once(self):
        routes = tool_routes([{'type': 'namespace', 'name': 'mcp__pmkit_fwd__', 'tools': [
                                  {'type': 'function', 'name': 'probe'}, {'type': 'function', 'name': 'slow'}]},
                              {'type': 'namespace', 'name': 'mcp__machine_lock__', 'tools': [
                                  {'type': 'function', 'name': 'probe'}]},
                              {'type': 'function', 'name': 'mcp__hub__probe'}])
        self.assertEqual(resolve_tool(routes, 'pmkit_fwd', 'probe'), ('probe', 'mcp__pmkit_fwd__'))
        self.assertEqual(resolve_tool(routes, 'machine-lock', 'probe'), ('probe', 'mcp__machine_lock__'))
        self.assertEqual(resolve_tool(routes, 'hub', 'probe'), ('mcp__hub__probe', None))
        with self.assertRaises(ValueError):
            resolve_tool(routes, 'absent', 'probe')

    def test_sse_body_ends_with_the_completed_response(self):
        lines = [line for line in sse_body([{'type': 'message'}]).decode().split('\n') if line]
        self.assertEqual([json.loads(line[6:])['type'] for line in lines],
                         ['response.output_item.done', 'response.completed'])

    def test_payload_reads_text_items_and_call_results(self):
        inner = json.dumps({'pid': 4})
        self.assertEqual(payload([{'type': 'input_text', 'text': inner}]), {'pid': 4})
        self.assertEqual(payload(json.dumps({'content': [{'type': 'text', 'text': inner}]})), {'pid': 4})
        self.assertEqual(payload('Wall time: 0.08 seconds\nOutput:\n' + inner), {'pid': 4})
        self.assertEqual(payload('timed out'), {'raw': 'timed out'})
