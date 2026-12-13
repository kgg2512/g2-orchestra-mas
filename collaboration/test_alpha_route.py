import tempfile
import unittest
from pathlib import Path
from graper_discord.core import ScopeError, AdapterError
from graper_runtime.alpha_route import AlphaCaptureAdapter, GUILD, OWNER, PLUGIN

class Guard:
    def check(self, operation): pass

class RouteTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.calls = []
        self.request = dict(guild_id=GUILD, channel_id='100000000000000018', message_id='100000000000000020', owner_verified=1, requester_id=OWNER)
        self.path = Path(self.tmp.name)/'route.dispatch.sqlite3'
        def call(plugin, tool, args):
            self.calls.append((plugin, tool, args))
            return dict(event_id='discord-message:'+args['message_id'], queued=1, remote_callback_sent=False)
        self.adapter = AlphaCaptureAdapter(self.path, channel_projects={self.request['channel_id']:'project:codex:instagram'}, quota_guard=Guard(), tool_call=call, trusted_authorize=lambda plan,req: True)
    def tearDown(self):
        self.adapter.close()
        self.tmp.cleanup()
    def test_supported_tool_queue_is_not_completed_task(self):
        result = self.adapter.capture_once(self.request, 'project:codex:instagram')
        self.assertFalse(result['task_completed'])
        self.assertFalse(result['Alpha_response_verified'])
        self.assertEqual(self.calls[0][0], PLUGIN)
        self.assertEqual(self.calls[0][1], 'capture_discord_owner_event')
        self.assertEqual(set(self.calls[0][2]), {'project_id','channel_id','message_id'})
    def test_restart_replays_receipt_without_tool_call(self):
        first = self.adapter.capture_once(self.request, 'project:codex:instagram')
        self.adapter.close()
        self.adapter = AlphaCaptureAdapter(self.path, channel_projects={self.request['channel_id']:'project:codex:instagram'}, quota_guard=Guard())
        self.assertEqual(self.adapter.capture_once(self.request,'project:codex:instagram'),first)
        self.assertEqual(len(self.calls),1)
    def test_unknown_outcome_never_retries(self):
        def failed(*args): self.calls.append(args); raise TimeoutError()
        self.adapter.call = failed
        for _ in range(2):
            with self.assertRaises(AdapterError): self.adapter.capture_once(self.request,'project:codex:instagram')
        self.assertEqual(len(self.calls),1)
    def test_false_truthy_authorizer_and_foreign_owner_denied(self):
        self.adapter.authorize = lambda *args: 'approved'
        with self.assertRaises(ScopeError): self.adapter.capture_once(self.request,'project:codex:instagram')
        self.request['requester_id'] = '1'
        with self.assertRaises(ScopeError): self.adapter.prepare(self.request,'project:codex:instagram')
        self.assertEqual(self.calls,[])
    def test_receipt_mismatch_is_not_completion(self):
        self.adapter.call = lambda *args: dict(event_id='foreign',queued=1,remote_callback_sent=False)
        with self.assertRaises(AdapterError): self.adapter.capture_once(self.request,'project:codex:instagram')
        with self.assertRaises(AdapterError): self.adapter.capture_once(self.request,'project:codex:instagram')
    def test_quota_stops_before_tool_or_claim(self):
        def stop(*args): raise AdapterError('Quota stopped')
        self.adapter.guard.check = stop
        with self.assertRaises(AdapterError): self.adapter.capture_once(self.request,'project:codex:instagram')
        self.assertEqual(self.calls,[])
        self.assertEqual(self.adapter.db.execute('SELECT count(*) FROM alpha_capture').fetchone()[0],0)
    def test_changed_project_cannot_reuse_receipt(self):
        self.adapter.capture_once(self.request,'project:codex:instagram')
        with self.assertRaises(ScopeError): self.adapter.capture_once(self.request,'another-project')

if __name__ == '__main__': unittest.main()
