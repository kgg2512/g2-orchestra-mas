"""Durable at-least-once webhook event delivery; callbacks are never task results."""
import base64
import hashlib
import hmac
import json
import math
import sqlite3
import time
import secrets
from datetime import datetime
from pathlib import Path
from graper_discord.core import AdapterError, canonical
from .alpha_route import GUILD, OWNER, EVENT

def verify_callback(url,subscription_id,secret,transport,*,clock=time.time):
    challenge=secrets.token_urlsafe(32)
    body=canonical({'type':'verification','challenge':challenge}).encode()
    identity='verification:'+secrets.token_hex(16);stamp=int(clock())
    headers={'Content-Type':'application/json','webhook-id':identity,'webhook-timestamp':str(stamp),
             'webhook-signature':sign(secret,identity,stamp,body),'X-MCP-Subscription-Id':subscription_id}
    response=transport(url,headers,body)
    status=response.get('status');data=response.get('data')
    if (type(status) is not int or not 200<=status<300 or not isinstance(data,dict)
            or not isinstance(data.get('challenge'),str) or not hmac.compare_digest(data['challenge'],challenge)):
        raise AdapterError('Callback verification failed')
    return {'verified':True,'Alpha_response_verified':False}

def sign(secret,event_id,stamp,body):
    try:
        if not secret.startswith('whsec_'): raise ValueError()
        key=base64.b64decode(secret[6:],validate=True)
        if not 24<=len(key)<=64: raise ValueError()
    except Exception: raise ValueError('Valid in-memory signing secret required') from None
    signature=hmac.new(key,event_id.encode()+b'.'+str(stamp).encode()+b'.'+body,hashlib.sha256).digest()
    return 'v1,'+base64.b64encode(signature).decode()

class EventDelivery:
    def __init__(self,path,*,transport,quota_guard,clock=time.time):
        if Path(path).suffixes[-2:]!=['.events','.sqlite3']: raise ValueError('Separate event ledger required')
        if not callable(transport) or quota_guard is None: raise ValueError('Trusted transport and quota required')
        self.transport,self.guard,self.clock=transport,quota_guard,clock
        self.db=sqlite3.connect(path,isolation_level=None,timeout=2)
        tables={r[0] for r in self.db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if tables-{'event_outbox'}: self.db.close(); raise ValueError('Operational database refused')
        self.db.execute('CREATE TABLE IF NOT EXISTS event_outbox(id TEXT PRIMARY KEY, subscription TEXT, payload TEXT, state TEXT, attempts INTEGER, retry_at REAL, lease_until REAL)')
    def close(self): self.db.close()
    def queue(self,subscription_id,event):
        if (not isinstance(subscription_id,str) or not subscription_id or set(event)!= {'eventId','name','timestamp','data','cursor'}
                or not isinstance(event['eventId'],str) or not event['eventId'] or event['cursor'] is not None):
            raise ValueError('Exact non-replay event envelope required')
        payload=canonical(event)
        data=event['data']
        try:
            at=datetime.fromisoformat(event['timestamp'].replace('Z','+00:00'))
            if (event['name']!=EVENT or at.tzinfo is None or not isinstance(data,dict)
                    or set(data)!={'guild_id','channel_id','message_id','author_id','text','url'}
                    or data['guild_id']!=GUILD or data['author_id']!=OWNER
                    or event['eventId']!='discord-message:'+data['message_id']): raise ValueError()
        except Exception: raise ValueError('Verified owner event schema required') from None
        if len(payload.encode())>1024*1024: raise ValueError('Event too large')
        identity=hashlib.sha256((subscription_id+'\0'+event['eventId']).encode()).hexdigest()
        self.db.execute('BEGIN IMMEDIATE')
        try:
            prior=self.db.execute('SELECT payload FROM event_outbox WHERE id=?',(identity,)).fetchone()
            if prior and prior[0]!=payload: raise AdapterError('Event payload changed; reconcile')
            self.db.execute("INSERT OR IGNORE INTO event_outbox VALUES(?,?,?,'pending',0,0,0)",(identity,subscription_id,payload))
            self.db.execute('COMMIT')
        except BaseException:
            self.db.execute('ROLLBACK')
            raise
        return identity
    def deliver_once(self,identity,*,subscription,secret):
        # Subscription state is host-authenticated; secrets remain memory-only.
        now=self.clock()
        if (subscription.get('verified') is not True or subscription.get('active') is not True
                or not isinstance(subscription.get('expires_at'),(int,float))
                or not math.isfinite(subscription['expires_at']) or subscription['expires_at']<=now):
            raise AdapterError('Verified active unexpired subscription required')
        row=self.db.execute('SELECT subscription,payload,state,attempts,retry_at,lease_until FROM event_outbox WHERE id=?',(identity,)).fetchone()
        if not row or subscription.get('id')!=row[0]: raise AdapterError('Exact subscription required')
        if subscription.get('channel_id')!=json.loads(row[1])['data']['channel_id']:
            raise AdapterError('Subscription filter mismatch')
        if row[2] in ('accepted','stopped','failed'): return {'state':row[2],'Alpha_response_verified':False}
        if row[4]>now or row[5]>now: return {'state':'waiting','Alpha_response_verified':False}
        if row[3]>=4:
            self.db.execute("UPDATE event_outbox SET state='failed' WHERE id=?",(identity,))
            return {'state':'failed','Alpha_response_verified':False}
        self.guard.check('webhook_event_delivery')
        event=json.loads(row[1]);body=row[1].encode();stamp=int(now)
        headers={'Content-Type':'application/json','webhook-id':event['eventId'],'webhook-timestamp':str(stamp),
                 'webhook-signature':sign(secret,event['eventId'],stamp,body),'X-MCP-Subscription-Id':row[0]}
        changed=self.db.execute("UPDATE event_outbox SET state='delivering',attempts=attempts+1,lease_until=? WHERE id=? AND attempts=? AND lease_until<=? AND state NOT IN ('accepted','stopped','failed')",(now+30,identity,row[3],now)).rowcount
        if not changed: return {'state':'waiting','Alpha_response_verified':False}
        try: response=self.transport(subscription['url'],headers,body)
        except Exception: response=None
        status=response.get('status') if isinstance(response,dict) else None
        state='accepted' if type(status) is int and 200<=status<300 else 'retry' if (status is None or status==429 or type(status) is int and status>=500) and row[3]<3 else 'stopped' if status in (403,410,413) else 'failed'
        self.db.execute('UPDATE event_outbox SET state=?,retry_at=?,lease_until=0 WHERE id=?',(state,now+2**(row[3]+1) if state=='retry' else 0,identity))
        return {'state':state,'event_id':event['eventId'],'attempt':row[3]+1,'Alpha_response_verified':False}
