"""ADAPTER.start_text and ADAPTER.start_parts on Claude Code: the text each start hook adds, by its
part (what boot/hook.py writes and tools/agent_view.py "At start" shows), and the parts a role runs:
the plugin's hooks.json (the header, the coordinator rules) for every session, whatever its role.
The PM checklist part ('pm') is gone: naming it is a ValueError."""
import os
import unittest
from unittest import mock

from kitlib import agentstart, coordinatorstart
from kitlib.hookrun import header

from hosts.claude.adapter import content
from hosts.claude.adapter.host import ADAPTER

KIT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
HEAD = header.text(KIT)


class Start(unittest.TestCase):
    def test_the_plain_hook_is_the_header_alone(self):
        for event in ADAPTER.CONTEXT_EVENTS:
            self.assertEqual(ADAPTER.start_text(event, KIT, {'cwd': KIT}, {'PM_KIT_ROLE': 'pm'}), HEAD)

    def test_the_payloads_cwd_reaches_the_header(self):
        # the group rules are the cwd's (kitlib.hookrun.header group_text)
        with mock.patch.object(header, 'group_text', return_value='GROUPS') as groups:
            for event in ADAPTER.CONTEXT_EVENTS:
                self.assertEqual(ADAPTER.start_text(event, KIT, {'cwd': 'C:/r'}, {}), HEAD + '\nGROUPS')
                self.assertEqual(groups.call_args.args[:2], (KIT, 'C:/r'))
            ADAPTER.start_text('SessionStart', KIT, {}, {})
            self.assertEqual(groups.call_args.args[:2], (KIT, None))

    def test_a_dispatched_kit_agent_gets_the_agent_start_block(self):
        payload = {'cwd': 'C:/r', 'agent_id': 'a1', 'agent_type': 'pm-kit:worker'}
        with mock.patch.object(agentstart, 'text', return_value='BLOCK') as block:
            got = ADAPTER.start_text('SubagentStart', KIT, payload, {'PM_KIT_ROLE': 'coordinator'})
        self.assertEqual(got, HEAD + '\nBLOCK')
        block.assert_called_once_with('C:/r', KIT, 'worker')

    def test_a_host_agent_or_a_session_role_gets_the_header_alone(self):
        payloads = ({'cwd': 'C:/r', 'agent_id': 'a1', 'agent_type': 'Explore'},
                    {'cwd': 'C:/r', 'agent_id': 'a1', 'agent_type': 'pm-kit:coordinator'},
                    {'cwd': 'C:/r', 'agent_id': 'a1'},
                    {'cwd': 'C:/r'})
        with mock.patch.object(agentstart, 'text', return_value='BLOCK') as block:
            for payload in payloads:
                self.assertEqual(ADAPTER.start_text('SubagentStart', KIT, payload, {'PM_KIT_ROLE': 'worker'}
                                                    if 'agent_id' in payload else {}), HEAD)
            # a session never gets it, whatever it is marked
            self.assertEqual(ADAPTER.start_text('SessionStart', KIT, {'cwd': 'C:/r'}, {'PM_KIT_ROLE': 'worker'}),
                             HEAD)
        block.assert_not_called()

    def test_with_no_subagent_identity_the_session_mark_names_the_role(self):
        # tools/agent_view.py asks for a dispatched role this way: the cwd, and the role as the mark
        with mock.patch.object(agentstart, 'text', return_value='BLOCK') as block:
            got = ADAPTER.start_text('SubagentStart', KIT, {'cwd': 'C:/r'}, {'PM_KIT_ROLE': 'analyst'})
        self.assertEqual(got, HEAD + '\nBLOCK')
        block.assert_called_once_with('C:/r', KIT, 'analyst')

    def test_a_block_that_fails_is_a_line_after_the_header(self):
        payload = {'cwd': 'C:/r', 'agent_id': 'a1', 'agent_type': 'worker'}
        with mock.patch.object(agentstart, 'text', side_effect=OSError('gone')):
            got = ADAPTER.start_text('SubagentStart', KIT, payload, {})
        self.assertEqual(got, HEAD + '\nAgent start: could not check: OSError: gone')

    def test_the_coordinator_part_is_the_rules_in_a_coordinator_session(self):
        env = {'PM_KIT_ROLE': 'coordinator'}
        with mock.patch.object(coordinatorstart, 'render', return_value='RULES') as render:
            self.assertEqual(ADAPTER.start_text('SessionStart', KIT, {'cwd': KIT}, env, 'coordinator'), 'RULES')
        render.assert_called_once_with(env=env, cwd=KIT)
        self.assertEqual(ADAPTER.start_text('SessionStart', KIT, {'cwd': KIT}, {}, 'coordinator'), '')

    def test_the_pm_part_is_gone(self):
        # a machine whose PM settings still run `SessionStart pm` gets boot/hook.py's soft failure
        with self.assertRaises(ValueError):
            ADAPTER.start_text('SessionStart', KIT, {}, {}, 'pm')

    def test_the_parts_a_role_runs(self):
        plugin = tuple(part for event, _, part in content.HOOKS if event == 'SessionStart')
        self.assertEqual(plugin, (None, 'coordinator'))
        self.assertEqual(ADAPTER.start_parts('SessionStart', 'pm'), plugin)
        self.assertEqual(ADAPTER.start_parts('SessionStart', 'coordinator'), plugin)
        self.assertEqual(ADAPTER.start_parts('SubagentStart', 'pm'), (None,))


if __name__ == '__main__':
    unittest.main()
