import tempfile
import unittest
from pathlib import Path
from graper_discord.core import Config, ScopeError, AdapterError
from graper_discord.store import Store
from graper_discord.inbox import TaskInbox
from graper_runtime.receiver import PollReceiver, GUILD, BOT

class Guard:
    def check(self, op):
        pass

class Source:
    config = Config(GUILD, frozenset({'2'}), '3', BOT)
    def __init__(self):
        self.rows = [self.row('11'), self.row('12', bot=True)]
        self.complete = True
        self.fail = False
    def row(self, mid, bot=False):
        return dict(id=mid, channel_id='2', content='Inspect evidence', author=dict(id='3', bot=bot))
    def history(self, channel, **kw):
        return dict(messages=self.rows, complete=self.complete)
    def message(self, channel, mid):
        if self.fail:
            raise AdapterError('Mock read failure')
        return next(r for r in self.rows if r['id'] == mid)

class ReceiverTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(str(Path(self.tmp.name)/'inbox.sqlite3'))
        self.source = Source()
        self.inbox = TaskInbox(self.store, self.source)
        self.path = Path(self.tmp.name)/'poll.receiver.sqlite3'
        self.receiver = PollReceiver(self.inbox, self.path, Guard())
        self.receiver.seed('2', '10')
    def tearDown(self):
        self.receiver.close()
        self.store.close()
        self.tmp.cleanup()
    def test_persisted_restart_and_no_execution(self):
        first = self.receiver.poll_once('2')
        self.assertEqual(first['checkpoint'], '12')
        self.assertEqual(first['dispatches'], 0)
        self.assertEqual(self.inbox.list()[0]['state'], 'pending_owner_review')
        self.receiver.close()
        self.receiver = PollReceiver(self.inbox, self.path, Guard())
        self.assertEqual(self.receiver.poll_once('2')['accepted_or_deduplicated'], 0)
        self.assertEqual(len(self.inbox.list()), 1)
    def test_failure_repeats_without_duplicate_inbox(self):
        self.source.rows = [self.source.row('11'), self.source.row('12')]
        original = self.source.message
        def fail_second(channel, mid):
            if mid == '12': raise AdapterError('Mock crash')
            return original(channel, mid)
        self.source.message = fail_second
        with self.assertRaises(AdapterError): self.receiver.poll_once('2')
        self.assertEqual(self.receiver.db.execute('SELECT last_id FROM receiver_cursor').fetchone()[0], '10')
        self.source.message = original
        self.receiver.poll_once('2')
        self.assertEqual(len(self.inbox.list()), 2)
    def test_backlog_does_not_advance(self):
        self.source.complete = False
        with self.assertRaises(AdapterError): self.receiver.poll_once('2')
        self.assertEqual(self.inbox.list(), [])
    def test_scope_content_and_quota_fail_closed(self):
        with self.assertRaises(ScopeError): self.receiver.poll_once('9')
        self.source.rows[0]['content'] = ''
        with self.assertRaises(AdapterError): self.receiver.poll_once('2')
        def stopped(op): raise AdapterError('Quota unavailable')
        self.receiver.guard.check = stopped
        with self.assertRaises(AdapterError): self.receiver.poll_once('2')
        self.assertEqual(self.inbox.list(), [])
    def test_wrong_bot_and_unseeded_channel(self):
        self.source.config = Config(GUILD, frozenset({'2'}), '3', '4')
        with self.assertRaises(ScopeError): PollReceiver(self.inbox, self.path, Guard())
    def test_never_opens_inbox_as_checkpoint(self):
        with self.assertRaises(ValueError): PollReceiver(self.inbox, Path(self.tmp.name)/'inbox.sqlite3', Guard())

if __name__ == '__main__': unittest.main()

