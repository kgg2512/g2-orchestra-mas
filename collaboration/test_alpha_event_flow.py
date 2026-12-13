import base64
import hashlib
import hmac
import json
import socket
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from graper_discord.core import Config, ScopeError, AdapterError
from graper_discord.inbox import TaskInbox
from graper_discord.store import Store
from graper_discord.bridge import ApprovedRequestBridge
from graper_runtime.receiver import PollReceiver, GUILD, BOT
from graper_runtime.alpha_route import AlphaCaptureAdapter, OWNER, EVENT
from graper_runtime.callback_transport import PinnedHTTPSCallback
from graper_runtime.event_delivery import EventDelivery, verify_callback

CHANNEL='100000000000000018'
KEY=b'fixture-only-never-real-secret!!!'
SECRET='whsec_'+base64.b64encode(KEY).decode()
class Guard:
    def check(self,op): pass
class Source:
    config=Config(GUILD,frozenset({CHANNEL}),OWNER,BOT)
    def __init__(self): self.row=dict(id='100000000000000019',channel_id=CHANNEL,content='Inspect stored evidence only',timestamp='2026-10-14T10:00:00Z',author=dict(id=OWNER,bot=False))
    def history(self,*args,**kw): return dict(messages=[self.row],complete=True)
    def message(self,*args): return self.row
def dns(address='93.184.216.34'):
    return [(socket.AF_INET,socket.SOCK_STREAM,6,'',(address,443))]

class EventFlowTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name);self.now=1000;self.calls=[]
        self.subscription=dict(id='fixture-subscription',active=True,verified=True,expires_at=2000,url='https://callback.example.test/receive',channel_id=CHANNEL)
        def connector(host,ip,path,headers,body):
            self.calls.append((host,ip,path,headers,body))
            expected='v1,'+base64.b64encode(hmac.new(KEY,headers['webhook-id'].encode()+b'.'+headers['webhook-timestamp'].encode()+b'.'+body,hashlib.sha256).digest()).decode()
            self.assertTrue(hmac.compare_digest(expected,headers['webhook-signature']))
            data=json.loads(body)
            return dict(status=200,data={'challenge':data['challenge']} if data.get('type')=='verification' else {})
        self.transport=PinnedHTTPSCallback(allowed_hosts={'callback.example.test'},resolver=lambda *a,**kw:dns(),connector=connector)
        self.outbox=EventDelivery(self.root/'flow.events.sqlite3',transport=self.transport,quota_guard=Guard(),clock=lambda:self.now)
        self.event=dict(eventId='discord-message:100000000000000019',name=EVENT,timestamp='2026-10-14T10:00:00Z',cursor=None,data=dict(guild_id=GUILD,channel_id=CHANNEL,message_id='100000000000000019',author_id=OWNER,text='Inspect stored evidence only',url=f'https://discord.com/channels/{GUILD}/{CHANNEL}/100000000000000019'))
    def tearDown(self): self.outbox.close();self.tmp.cleanup()
    def test_full_mock_flow_keeps_callback_acceptance_separate_from_work(self):
        store=Store(str(self.root/'inbox.sqlite3'));inbox=TaskInbox(store,Source())
        receiver=PollReceiver(inbox,self.root/'flow.receiver.sqlite3',Guard())
        capture=AlphaCaptureAdapter(self.root/'flow.dispatch.sqlite3',channel_projects={CHANNEL:'project:codex:instagram'},quota_guard=Guard(),trusted_authorize=lambda *args:True,tool_call=lambda plugin,tool,args:dict(event_id=self.event['eventId'],queued=1,remote_callback_sent=False))
        try:
            receiver.seed(CHANNEL,'100000000000000020');receiver.poll_once(CHANNEL)
            request=inbox.list()[0]
            queued=capture.capture_once(request,'project:codex:instagram');self.assertFalse(queued['task_completed'])
            self.assertTrue(verify_callback(self.subscription['url'],self.subscription['id'],SECRET,self.transport,clock=lambda:self.now)['verified'])
            identity=self.outbox.queue(self.subscription['id'],self.event)
            result=self.outbox.deliver_once(identity,subscription=self.subscription,secret=SECRET)
            self.assertEqual(result['state'],'accepted');self.assertFalse(result['Alpha_response_verified'])
            self.assertEqual(inbox.get(request['id'])['state'],'pending_owner_review')
            # Controlled host fixture, not a real human authorization or model run.
            inbox.mark_owner_approved(request['id'],trusted_authorize=lambda r:True,approval_evidence_id='fixture-only')
            bridge=ApprovedRequestBridge(inbox,route_id='fixture-local-review',trusted_route_authorize=lambda *args:True,dispatch=lambda envelope:{'summary':'Mock source reviewed; live runtime remains unverified'})
            draft=bridge.run_once(request['id']);self.assertFalse(draft['reply_sent'])
            self.assertEqual(draft['reply_plan']['channel_id'],CHANNEL)
            self.assertEqual(draft['reply_plan']['body']['message_reference']['message_id'],request['message_id'])
            self.assertEqual(self.outbox.queue(self.subscription['id'],self.event),identity)
            self.outbox.deliver_once(identity,subscription=self.subscription,secret=SECRET)
            self.assertEqual(len(self.calls),2) # one challenge, one event; no Discord send
            self.assertNotIn(SECRET,str(list(self.outbox.db.execute('SELECT * FROM event_outbox'))))
        finally: capture.close();receiver.close();store.close()
    def test_private_mixed_dns_and_rebinding_refused(self):
        headers={'Content-Type':'application/json','webhook-id':'x','webhook-timestamp':'1','webhook-signature':'v1,x','X-MCP-Subscription-Id':'s'}
        for address in ('127.0.0.1','10.0.0.1','169.254.169.254','::1','224.0.0.1','ff02::1'):
            self.transport.resolve=lambda *a,**kw:dns()+dns(address)
            with self.assertRaises(ScopeError): self.transport(self.subscription['url'],headers,b'{}')
        self.assertEqual(self.calls,[])
    def test_connection_gets_pinned_ip_and_original_tls_host(self):
        verify_callback(self.subscription['url'],'s',SECRET,self.transport,clock=lambda:self.now)
        self.assertEqual(self.calls[0][:3],('callback.example.test','93.184.216.34','/receive'))
        self.transport.resolve=lambda *a,**kw:dns('127.0.0.1')
        with self.assertRaises(ScopeError): verify_callback(self.subscription['url'],'s',SECRET,self.transport)
    def test_unknown_delivery_retry_preserves_event_id_after_restart(self):
        identity=self.outbox.queue(self.subscription['id'],self.event)
        self.outbox.transport=lambda *args: (_ for _ in ()).throw(TimeoutError())
        self.assertEqual(self.outbox.deliver_once(identity,subscription=self.subscription,secret=SECRET)['state'],'retry')
        self.outbox.close();self.now+=3
        self.outbox=EventDelivery(self.root/'flow.events.sqlite3',transport=self.transport,quota_guard=Guard(),clock=lambda:self.now)
        self.assertEqual(self.outbox.deliver_once(identity,subscription=self.subscription,secret=SECRET)['state'],'accepted')
        self.assertEqual(self.calls[0][3]['webhook-id'],self.event['eventId'])
    def test_403_and_quota_stop_without_repeat(self):
        identity=self.outbox.queue(self.subscription['id'],self.event)
        def stop(*args): raise AdapterError('quota paused')
        self.outbox.guard.check=stop
        with self.assertRaises(AdapterError):self.outbox.deliver_once(identity,subscription=self.subscription,secret=SECRET)
        self.assertEqual(self.calls,[])
        self.outbox.guard=Guard();self.outbox.transport=lambda *args:dict(status=403)
        self.assertEqual(self.outbox.deliver_once(identity,subscription=self.subscription,secret=SECRET)['state'],'stopped')
        self.outbox.transport=lambda *args: self.fail('Must not retry stopped event')
        self.outbox.deliver_once(identity,subscription=self.subscription,secret=SECRET)
    def test_failed_challenge_and_changed_event_rejected(self):
        with self.assertRaises(AdapterError):verify_callback(self.subscription['url'],'s',SECRET,lambda *args:dict(status=200,data={'challenge':'wrong'}))
        self.outbox.queue(self.subscription['id'],self.event)
        self.event['data']['text']='Changed source'
        with self.assertRaises(AdapterError):self.outbox.queue(self.subscription['id'],self.event)
    def test_expired_subscription_or_foreign_filter_denied(self):
        identity=self.outbox.queue(self.subscription['id'],self.event)
        self.subscription['expires_at']=999
        with self.assertRaises(AdapterError):self.outbox.deliver_once(identity,subscription=self.subscription,secret=SECRET)
        self.subscription.update(expires_at=2000,channel_id='1')
        with self.assertRaises(AdapterError):self.outbox.deliver_once(identity,subscription=self.subscription,secret=SECRET)
        self.assertEqual(self.calls,[])
    def test_expired_claim_recovers_with_same_event_and_bounded_attempts(self):
        identity=self.outbox.queue(self.subscription['id'],self.event)
        self.outbox.db.execute("UPDATE event_outbox SET state='delivering',attempts=1,lease_until=? WHERE id=?",(self.now+30,identity))
        self.assertEqual(self.outbox.deliver_once(identity,subscription=self.subscription,secret=SECRET)['state'],'waiting')
        self.now+=31
        self.outbox.transport=lambda *args:dict(status=429)
        for attempt in (2,3,4):
            result=self.outbox.deliver_once(identity,subscription=self.subscription,secret=SECRET)
            self.assertEqual(result['attempt'],attempt)
            self.now+=20
        self.assertEqual(result['state'],'failed')
        self.assertEqual(self.outbox.deliver_once(identity,subscription=self.subscription,secret=SECRET)['state'],'failed')
    def test_http_redirect_userinfo_and_foreign_host_do_not_connect(self):
        headers={'Content-Type':'application/json','webhook-id':'x','webhook-timestamp':'1','webhook-signature':'v1,x','X-MCP-Subscription-Id':'s'}
        for url in ('http://callback.example.test/','https://user:password@callback.example.test/','https://foreign.example.test/','https://callback.example.test:444/'):
            with self.assertRaises(ScopeError):self.transport(url,headers,b'{}')
        self.assertEqual(self.calls,[])
        identity=self.outbox.queue(self.subscription['id'],self.event)
        self.outbox.transport=lambda *args:dict(status=302,data=None)
        self.assertEqual(self.outbox.deliver_once(identity,subscription=self.subscription,secret=SECRET)['state'],'failed')
    def test_concurrent_changed_payload_only_one_is_queued(self):
        def queue(text):
            instance=EventDelivery(self.root/'flow.events.sqlite3',transport=self.transport,quota_guard=Guard())
            event=json.loads(json.dumps(self.event));event['data']['text']=text
            try:
                instance.queue(self.subscription['id'],event)
                return 'queued'
            except AdapterError:return 'conflict'
            finally:instance.close()
        with ThreadPoolExecutor(max_workers=2) as pool:
            results=list(pool.map(queue,['first','second']))
        self.assertCountEqual(results,['queued','conflict'])
        self.assertEqual(self.outbox.db.execute('SELECT count(*) FROM event_outbox').fetchone()[0],1)

if __name__=='__main__':unittest.main()
