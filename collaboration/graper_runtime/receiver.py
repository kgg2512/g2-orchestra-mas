"""Finite read-only poll-to-inbox prototype. No daemon, models or Discord writes.

Host injects an authenticated scoped DiscordClient, TaskInbox and QuotaGuard.
Every channel needs an owner-reviewed starting message ID. Historical requests
are never silently replayed. A full bounded history window is required before
the checkpoint advances; failures repeat inbox insertions idempotently.
"""
import sqlite3
from pathlib import Path
from graper_discord.core import AdapterError, ScopeError, snowflake

GUILD = '100000000000000006'
BOT = '100000000000000009'


class PollReceiver:
    def __init__(self, inbox, checkpoint, guard):
        config = inbox.discord.config
        if config.guild_id != GUILD or config.bot_user_id != BOT:
            raise ScopeError('Exact Graper Alpha scope required')
        if guard is None:
            raise ValueError('Quota guard required')
        path = Path(checkpoint)
        if path.suffixes[-2:] != ['.receiver', '.sqlite3']:
            raise ValueError('Separate .receiver.sqlite3 checkpoint required')
        self.db = sqlite3.connect(path, isolation_level=None, timeout=2)
        existing = {r[0] for r in self.db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if existing - {'receiver_cursor'}:
            self.db.close()
            raise ValueError('Operational database refused')
        self.db.execute('CREATE TABLE IF NOT EXISTS receiver_cursor(channel TEXT PRIMARY KEY, last_id TEXT NOT NULL)')
        self.inbox, self.guard = inbox, guard

    def close(self):
        self.db.close()

    def seed(self, channel, last_seen_message_id):
        """Host-only reviewed boundary, never exposed as a tool or JSON endpoint."""
        if channel not in self.inbox.discord.config.allowed_channel_ids:
            raise ScopeError('Exact configured channel required')
        snowflake(last_seen_message_id)
        self.db.execute('INSERT INTO receiver_cursor VALUES(?,?)', (channel, last_seen_message_id))

    def poll_once(self, channel):
        if channel not in self.inbox.discord.config.allowed_channel_ids:
            raise ScopeError('Exact configured channel required')
        self.guard.check('receive_history')
        self.db.execute('BEGIN IMMEDIATE')
        try:
            row = self.db.execute('SELECT last_id FROM receiver_cursor WHERE channel=?', (channel,)).fetchone()
            if not row:
                raise AdapterError('Reviewed starting checkpoint required')
            last = int(row[0])
            history = self.inbox.discord.history(channel, pages=10, page_size=100)
            messages = history['messages']
            for message in messages:
                snowflake(message['id'])
                if message.get('channel_id') != channel:
                    raise ScopeError('History origin mismatch')
            if not history['complete'] and not any(int(m['id']) <= last for m in messages):
                raise AdapterError('Backlog exceeds bounded window; reviewed backfill required')
            pending = sorted({m['id']: m for m in messages if int(m['id']) > last}.values(), key=lambda m: int(m['id']))
            accepted = ignored = 0
            for message in pending:
                # TaskInbox independently refetches author and message identity.
                if message.get('author', {}).get('bot') or message.get('webhook_id'):
                    ignored += 1
                    continue
                if not isinstance(message.get('content'), str) or not message['content'].strip():
                    raise AdapterError('Message content unavailable; review content access or attachments')
                self.guard.check('receive_message')
                self.inbox.accept_message(channel, message['id'])
                accepted += 1
            newest = max([last] + [int(m['id']) for m in pending])
            self.db.execute('UPDATE receiver_cursor SET last_id=? WHERE channel=?', (str(newest), channel))
            self.db.execute('COMMIT')
            return {'accepted_or_deduplicated': accepted, 'ignored_bot_events': ignored,
                    'checkpoint': str(newest), 'dispatches': 0, 'reply_sent': False}
        except BaseException:
            self.db.execute('ROLLBACK')
            raise
