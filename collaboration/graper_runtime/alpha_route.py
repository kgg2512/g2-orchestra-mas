"""Adapter to the existing Site MCP capture tool, with no default transport.

Capture queues a subscribed MCP event; it never proves an Alpha response.
The Site's authenticated tool and subscription implementation owns webhook
verification/signing/delivery. This module never accepts or saves their secrets.
"""
import copy
import json
import sqlite3
from pathlib import Path
from graper_discord.core import AdapterError, ScopeError, snowflake, canonical
from .receiver import GUILD, BOT

PLUGIN = 'plugin_asdk_app_sites_82273d9dade08191b6644a98ad398550'
OWNER = '100000000000000010'
EVENT = 'discord.owner_message.created'


class AlphaCaptureAdapter:
    def __init__(self, path, *, channel_projects, quota_guard, tool_call=None, trusted_authorize=None):
        path = Path(path)
        if path.suffixes[-2:] != ['.dispatch', '.sqlite3']:
            raise ValueError('Separate .dispatch.sqlite3 ledger required')
        if not channel_projects or quota_guard is None:
            raise ValueError('Host scope and quota guard required')
        self.projects = {snowflake(c): p for c,p in channel_projects.items()}
        if any(not isinstance(p,str) or not p for p in self.projects.values()):
            raise ValueError('Verified channel/project mapping required')
        self.channels = frozenset(self.projects)
        self.guard, self.call, self.authorize = quota_guard, tool_call, trusted_authorize
        self.db = sqlite3.connect(path, isolation_level=None, timeout=2)
        tables = {r[0] for r in self.db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if tables - {'alpha_capture'}:
            self.db.close()
            raise ValueError('Operational database refused')
        self.db.execute('CREATE TABLE IF NOT EXISTS alpha_capture(event_id TEXT PRIMARY KEY, plan TEXT NOT NULL, state TEXT NOT NULL, receipt TEXT)')

    def close(self):
        self.db.close()

    def prepare(self, request, project_id):
        if (request.get('guild_id') != GUILD or request.get('channel_id') not in self.channels
                or type(request.get('owner_verified')) not in (int,bool)
                or request.get('owner_verified') != 1 or request.get('requester_id') != OWNER):
            raise ScopeError('Verified Graper owner and exact channel required')
        snowflake(request['message_id'])
        if project_id != self.projects[request['channel_id']]:
            raise ScopeError('Exact host-verified project binding required')
        return dict(plugin_id=PLUGIN, tool='capture_discord_owner_event',
                    arguments=dict(project_id=project_id, channel_id=request['channel_id'], message_id=request['message_id']),
                    event_id='discord-message:'+request['message_id'], event_name=EVENT,
                    task_execution_authorized=False, reply_sent=False)

    def capture_once(self, request, project_id):
        plan = self.prepare(request, project_id)
        serialized = canonical(plan)
        prior = self.db.execute('SELECT plan,state,receipt FROM alpha_capture WHERE event_id=?', (plan['event_id'],)).fetchone()
        if prior:
            if prior[0] != serialized:
                raise ScopeError('Existing event bound to different route; reconcile')
            if prior[1] != 'queued':
                raise AdapterError('Capture outcome unknown; reconcile before retry')
            return json.loads(prior[2])
        if not callable(self.call) or not callable(self.authorize):
            raise ScopeError('Authenticated installed plugin tool transport and host authorization required')
        if self.authorize(copy.deepcopy(plan), copy.deepcopy(request)) is not True:
            raise ScopeError('Exact event transfer permission required')
        self.guard.check('alpha_event_capture')
        # Claim before invoking a host tool, so timeouts cannot cause blind replay.
        try:
            self.db.execute('INSERT INTO alpha_capture VALUES(?,?,?,NULL)', (plan['event_id'], serialized, 'claimed'))
        except sqlite3.IntegrityError:
            raise AdapterError('Concurrent capture; inspect existing receipt') from None
        try:
            receipt = self.call(PLUGIN, plan['tool'], copy.deepcopy(plan['arguments']))
        except Exception:
            raise AdapterError('Capture outcome unknown; reconcile before retry') from None
        if (not isinstance(receipt, dict) or receipt.get('event_id') != plan['event_id']
                or type(receipt.get('queued')) is not int or receipt['queued'] < 0
                or receipt.get('remote_callback_sent') is not False):
            raise AdapterError('Capture receipt invalid or mixed with delivery; reconcile')
        result = dict(state='event_queued' if receipt['queued'] else 'no_new_delivery_queued',
                      event_id=plan['event_id'], queued=receipt['queued'],
                      Alpha_response_verified=False, task_completed=False, reply_sent=False)
        self.db.execute("UPDATE alpha_capture SET state='queued',receipt=? WHERE event_id=?", (canonical(result),plan['event_id']))
        return result
