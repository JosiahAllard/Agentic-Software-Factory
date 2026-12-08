"""Code-review evidence from an isolated native analyst rollout."""
from copy import deepcopy
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from hosts.codex.adapter import rollouts
from hosts.codex.adapter.host import ADAPTER


CHILD = '00000000-0000-4000-8000-000000000001'
PARENT = '00000000-0000-4000-8000-000000000002'
TURN = '00000000-0000-4000-8000-000000000003'
MODEL = 'gpt-6.2-astra'
NEXT = '00000000-0000-4000-8000-000000000004'
DELETE = object()      # a case value: remove the key instead of setting it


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

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = temp.name
        self.env = {'CODEX_HOME': self.home}

    def read(self, rows):
        for n, row in enumerate(rows):
            row['ordinal'] = n
        plant(self.home, rows)
        return ADAPTER.agent_code_review()(CHILD, environ=self.env)

    def test_projection_contract_for_invalid_missing_and_found_unverifiable(self):
        for rid, models, verdict in [('alias', None, None), (CHILD, [], (False, None, None))]:
            self.assertEqual(ADAPTER.agent_models()(rid, self.env), models)
            self.assertEqual(ADAPTER.agent_verdict()(rid, self.env), verdict)
        rows = records()
        rows[0]['payload']['id'] = PARENT
        bad = self.read(rows)
        self.assertEqual((bad.status, bad.model_result(), bad.verdict_result()),
                         ('unverifiable', [], (True, 'unread', None)))

    def test_witness_requires_native_identity_history_context_owner_and_turn(self):
        rows = records()
        cases = [
            (0, 'id', PARENT), (0, 'thread_source', 'root'), (0, 'agent_role', 'kit-worker'),
            (0, 'source.subagent.thread_spawn.agent_role', 'reviewer'),
            (0, 'source.subagent.thread_spawn.parent_thread_id', CHILD),
            (0, 'parent_thread_id', CHILD), (0, 'parent_thread_id', 'alias'),
            (0, 'history_mode', 'other'), (0, 'cli_version', DELETE), (0, 'cli_version', ''),
            (0, 'cli_version', 7), (0, 'forked_from_id', PARENT),
            (0, 'subagent_history_start_ordinal', 0), (0, 'projection_ordinal', None),
            (2, 'turn_id', NEXT), (2, 'model', ''), (2, 'effort', ''),
            (2, 'approval_policy', 'on-request'), (2, 'sandbox_policy.type', 'workspace-write'),
            (2, 'permission_profile.network', 'enabled'),
            (2, 'permission_profile.file_system.entries', [{'access': 'write'}]),
            (3, 'thread_id', PARENT), (3, 'turn_id', NEXT), (3, 'item.phase', 'commentary'),
            (3, 'item.content', []), (3, 'item.content', [{'type': 'Text', 'text': 'other'}]),
            (4, 'turn_id', NEXT), (4, 'last_agent_message', 'other'),
        ]
        for index, key, value in cases:
            with self.subTest(index=index, key=key, value=value):
                changed = deepcopy(rows)
                target = changed[index]['payload']
                keys = key.split('.')
                for part in keys[:-1]:
                    target = target[part]
                if value is DELETE:
                    del target[keys[-1]]
                else:
                    target[keys[-1]] = value
                self.assertEqual(self.read(changed).status, 'unverifiable')

    def test_a_later_cli_version_of_the_same_shape_verifies(self):
        rows = records()
        rows[0]['payload']['cli_version'] = '0.180.0'
        self.assertEqual(self.read(rows).status, 'verified')

    def test_lifecycle_evidence_is_unique_complete_and_top_level(self):
        rows = records()
        later = records(turn=NEXT)[1:]
        changed_context = deepcopy(rows[2])
        changed_context['payload']['model'] = 'different-model'
        writable = deepcopy(rows)
        writable[2]['payload']['sandbox_policy'] = {'type': 'workspace-write'}
        cases = {
            'missing context': rows[:2] + rows[3:],
            'final precedes context': rows[:2] + [rows[3], rows[2], rows[4]],
            'overlap': rows[:2] + later + rows[2:],
            'reopened same ID': rows + rows[1:],
            'additional header': rows[:1] + rows,
            'duplicate final': rows[:4] + rows[3:],
            'duplicate completion': rows + rows[4:],
            'conflicting context': rows[:3] + [changed_context] + rows[3:],
            'nested final': rows[:3] + [dict(rows[3], type='response_item')] + rows[4:],
            'nested completion': rows[:4] + [dict(rows[4], type='response_item')],
            'earlier writable turn': writable + later,
            'later unfinished turn': rows + later[:-1],
            'later abort': rows + later[:1] + [dict(rows[4], payload={'type': 'turn_aborted', 'turn_id': NEXT})],
            'reroute': rows[:3] + [dict(rows[3], payload={'type': 'model_reroute', 'turn_id': TURN})] + rows[3:],
        }
        for name, changed in cases.items():
            with self.subTest(name):
                self.assertEqual(self.read(deepcopy(changed)).status, 'unverifiable')

    def test_native_envelopes_require_valid_utc_times(self):
        for index in range(len(records())):
            for when in (None, '', 0, '2026-01-01', '2026-02-30T00:00:00Z'):
                with self.subTest(index=index, when=when):
                    rows = records()
                    if when is None:
                        del rows[index]['timestamp']
                    else:
                        rows[index]['timestamp'] = when
                    self.assertEqual(self.read(rows).status, 'unverifiable')
        rows = records()
        for row in rows:
            row['timestamp'] = '2026-01-01T00:00:00.123Z'
        self.assertEqual(self.read(rows).status, 'verified')

    def test_later_start_without_known_time_or_context_invalidates_the_snapshot(self):
        for when in (None, 'unknown'):
            with self.subTest(when=when):
                start = records(turn=NEXT)[1]
                if when is None:
                    del start['timestamp']
                else:
                    start['timestamp'] = when
                self.assertEqual(self.read(records() + [start]).status, 'unverifiable')

    def test_linked_rollouts_cannot_supply_an_active_review(self):
        with tempfile.TemporaryDirectory() as external:
            home = Path(self.home)
            path = plant(home, records())
            reader = ADAPTER.agent_code_review()
            self.assertEqual(reader(CHILD, self.env).status, 'verified')
            for target_dir in (home / 'archived_sessions', Path(external)):
                target_dir.mkdir(exist_ok=True)
                target = path.rename(target_dir / path.name)
                with self.subTest(target=target_dir.name, link='file'):
                    path.hardlink_to(target)
                    self.assertEqual(reader(CHILD, self.env).status, 'unverifiable')
                    path.unlink()
                with self.subTest(target=target_dir.name, link='directory'):
                    day = path.parent
                    day.rmdir()
                    if os.name == 'nt':
                        import _winapi
                        _winapi.CreateJunction(str(target_dir), str(day))
                    else:
                        day.symlink_to(target_dir, target_is_directory=True)
                    self.assertNotEqual(reader(CHILD, self.env).status, 'verified')
                    if os.name == 'nt':
                        day.rmdir()
                    else:
                        day.unlink()
                    day.mkdir()
                target.rename(path)

    def test_symbolic_file_link_is_unverifiable(self):
        with tempfile.TemporaryDirectory() as external:
            path = plant(self.home, records())
            for folder in (Path(self.home, 'archived_sessions'), Path(external)):
                folder.mkdir(exist_ok=True)
                target = path.rename(folder / path.name)
                try:
                    path.symlink_to(target)
                except OSError as exc:
                    if getattr(exc, 'winerror', None) == 1314:
                        self.skipTest('creating a file symlink requires Windows symlink privilege')
                    raise
                self.assertEqual(ADAPTER.agent_code_review()(CHILD, self.env).status, 'unverifiable')
                path.unlink()
                target.rename(path)

    def test_replaced_date_directory_with_the_same_rollout_is_unverifiable(self):
        path = plant(self.home, records())
        discover = rollouts._physical_rollouts

        def replace_after_discovery(*args, **kwargs):
            found = discover(*args, **kwargs)
            if not moved.exists():
                path.parent.rename(moved)
                path.parent.mkdir()
                (moved / path.name).rename(path)
            return found

        moved = path.parent.with_name('retired')
        with mock.patch.object(rollouts, '_physical_rollouts', side_effect=replace_after_discovery):
            self.assertEqual(ADAPTER.agent_code_review()(CHILD, self.env).status, 'unverifiable')

    def test_unrelated_rollout_created_during_read_preserves_the_review(self):
        plant(self.home, records())
        scan = rollouts._code_scan

        def read_with_sibling(stream, rid):
            plant(self.home, records(child=NEXT, report='Verdict: SEND BACK'), child=NEXT)
            return scan(stream, rid)

        with mock.patch.object(rollouts, '_code_scan', side_effect=read_with_sibling):
            review = ADAPTER.agent_code_review()(CHILD, self.env)
        self.assertEqual((review.status, review.report), ('verified', 'Verdict: LAND'))

    def test_newest_owned_final_survives_commentary_and_identical_context(self):
        rows = records()
        comment = deepcopy(rows[3])
        comment['payload']['item']['phase'] = 'commentary'
        latest = records(turn=NEXT, model='another-model', report='Verdict: SEND BACK')
        got = self.read(rows[:3] + [deepcopy(rows[2]), comment] + rows[3:] + latest[1:])
        self.assertEqual((got.turn, got.effort, got.models, got.verdict_result()),
                         (NEXT, 'high', ('another-model', MODEL), (True, 'SEND BACK', 'Verdict: SEND BACK')))

    def test_scan_requires_unique_stable_rollout_and_clean_eof(self):
        path = plant(self.home, records())
        valid = path.read_bytes()
        row = ('{"ordinal":%d,"timestamp":"2026-01-01T00:00:00Z","type":"world_state",%s"payload":{}}\n'
               % (valid.count(b'\n'), '%s')).encode()
        path.write_bytes(valid + row % b'')
        self.assertEqual(ADAPTER.agent_code_review()(CHILD, self.env).status, 'verified')
        for suffix in (b'{', b'not-json\n', b'\xff\n', row % b'"type":"world_state",'):
            with self.subTest(suffix=suffix):
                path.write_bytes(valid + suffix)
                self.assertEqual(ADAPTER.agent_code_review()(CHILD, self.env).status, 'unverifiable')
        path.write_bytes(valid)
        duplicate = path.with_name(path.name.replace('example', 'duplicate'))
        duplicate.write_bytes(valid)
        self.assertEqual(ADAPTER.agent_code_review()(CHILD, self.env).status, 'unverifiable')
        duplicate.unlink()
        scan = rollouts._code_scan

        def append_after_read(stream, rid):
            review = scan(stream, rid)
            with path.open('ab') as writer:
                writer.write(b'{}\n')
            return review

        with mock.patch.object(rollouts, '_code_scan', side_effect=append_after_read):
            self.assertEqual(ADAPTER.agent_code_review()(CHILD, self.env).status, 'unverifiable')

    def test_applied_settings_must_confirm_the_owned_context(self):
        rows = records()
        settings = {'model': MODEL, 'reasoning_effort': 'high', 'approval_policy': 'never',
                    'permission_profile': rows[2]['payload']['permission_profile'],
                    'collaboration_mode': {'settings': {'model': MODEL, 'reasoning_effort': 'high'}}}
        event = dict(rows[3], payload={'type': 'thread_settings_applied', 'thread_id': CHILD,
                                       'thread_settings': settings})
        for pos in (2, 3):
            self.assertEqual(self.read(rows[:pos] + [event] + rows[pos:]).status, 'verified')
        for key, wrong in [('model', 'other'), ('reasoning_effort', 'low'),
                           ('approval_policy', 'on-request'), ('permission_profile', {}),
                           ('collaboration_mode', {'settings': {'model': 'other', 'reasoning_effort': 'high'}})]:
            with self.subTest(key=key):
                changed = deepcopy(event)
                changed['payload']['thread_settings'][key] = wrong
                self.assertEqual(self.read(rows[:3] + [changed] + rows[3:]).status, 'unverifiable')

    def test_compressed_snapshot_and_truncated_frame(self):
        try:
            from compression import zstd
        except ImportError:
            self.skipTest('compression.zstd is Python 3.14+')
        path = plant(self.home, records())
        data = zstd.compress(path.read_bytes())
        path.unlink()
        compressed = path.with_suffix('.jsonl.zst')
        compressed.write_bytes(data)
        self.assertEqual(ADAPTER.agent_models()(CHILD, self.env), [MODEL])
        compressed.write_bytes(data[:-1])
        self.assertEqual(ADAPTER.agent_code_review()(CHILD, self.env).status, 'unverifiable')
