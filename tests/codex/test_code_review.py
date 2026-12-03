"""Code-review evidence from an isolated native analyst rollout."""
import json
from pathlib import Path
import tempfile
import unittest

from hosts.codex.adapter.host import ADAPTER


CHILD = '00000000-0000-4000-8000-000000000001'
PARENT = '00000000-0000-4000-8000-000000000002'
TURN = '00000000-0000-4000-8000-000000000003'
MODEL = 'gpt-6.2-astra'


def records(child=CHILD, turn=TURN, model=MODEL, report='Verdict: LAND'):
    spawn = {'parent_thread_id': PARENT, 'agent_role': 'kit-analyst'}
    meta = {'id': child, 'parent_thread_id': PARENT, 'agent_role': 'kit-analyst',
            'source': {'subagent': {'thread_spawn': spawn}}, 'thread_source': 'subagent',
            'history_mode': 'paginated', 'cli_version': '0.173.0-alpha.4.1'}
    root = {'path': {'type': 'special', 'value': {'kind': 'root'}}, 'access': 'read'}
    context = {'turn_id': turn, 'model': model, 'effort': 'high', 'approval_policy': 'never',
               'sandbox_policy': {'type': 'read-only'},
               'permission_profile': {'type': 'managed', 'network': 'restricted',
                                      'file_system': {'type': 'restricted', 'entries': [root]}}}
    item = {'type': 'AgentMessage', 'phase': 'final_answer',
            'content': [{'type': 'Text', 'text': report}]}
    events = [('session_meta', meta), ('event_msg', {'type': 'task_started', 'turn_id': turn}),
              ('turn_context', context),
              ('event_msg', {'type': 'item_completed', 'thread_id': child, 'turn_id': turn, 'item': item}),
              ('event_msg', {'type': 'task_complete', 'turn_id': turn, 'last_agent_message': report})]
    return [{'timestamp': '2026-01-01T00:00:00Z', 'ordinal': i, 'type': kind, 'payload': payload}
            for i, (kind, payload) in enumerate(events)]


def plant(home, rows, child=CHILD):
    folder = Path(home, 'sessions', '2026', '01', '01')
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / ('rollout-example-%s.jsonl' % child)
    path.write_text(''.join(json.dumps(row) + '\n' for row in rows), encoding='utf-8')
    return path


class CodeReview(unittest.TestCase):
    def test_reports_the_owned_analyst_model(self):
        with tempfile.TemporaryDirectory() as home:
            plant(home, records())
            factory = getattr(ADAPTER, 'agent_models', None)
            observed = factory()(CHILD, environ={'CODEX_HOME': home}) if factory else None
            self.assertEqual(observed, ['gpt-6.2-astra'])
