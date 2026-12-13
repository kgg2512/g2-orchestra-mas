import tempfile, unittest
from pathlib import Path
from unittest.mock import Mock
import peer_discussion as p
import peer_live
from team import Ledger

A,C,D,B=(p.BASE_PEERS[x] for x in ('Alpha','Charlie','Delta','Beta'))
CID='100000000000000002'
M='100000000000000014'
N='100000000000000015'
O='100000000000000016'
PEERS=frozenset(p.BASE_PEERS.values())

def message(text='Give a counterargument',sender=B,recipient=C,mid=M,parent=None):
    m=dict(author={'id':sender,'bot':True},channel_id=CID,guild_id=p.GUILD,type=19 if parent else 0,
           id=mid,content=f'<@{recipient}> {text}',mentions=[{'id':recipient}])
    if parent:m['message_reference']={'message_id':parent,'channel_id':CID}
    return m

class PeerTests(unittest.TestCase):
    def test_identity_metadata_sending_boundary(self):
        m=message()
        self.assertEqual(p.peer_input(m,C,CID,PEERS,0),(B,'Give a counterargument',None))
        for change in ({'author':{'id':B,'bot':False}}, {'author':{'id':'100000000000000017','bot':True}},
                       {'content':f'<@{C}> !thesis draft outside scope'}, {'webhook_id':B}, {'attachments':[{}]},
                       {'mention_everyone':True}, {'mention_roles':[B]}, {'edited_timestamp':'x'},
                       {'guild_id':CID}, {'channel_id':p.HEALTH}):
            self.assertIsNone(p.peer_input(dict(m,**change),C,CID,PEERS,0))
        self.assertIsNone(p.peer_input(m,C,CID,PEERS,int(M)))
        self.assertIsNotNone(p.peer_input(dict(m,mentions=[{'id':C},{'id':D}]),C,CID,PEERS,0))
        self.assertIsNone(p.peer_input(dict(m,author={'id':C,'bot':True}),C,CID,PEERS,0))

    def test_project_and_private_pair_routes(self):
        common=dict(id=CID,name='instagram',guild_id=p.GUILD,type=0,parent_id=p.PROJECTS)
        everyone=dict(id=p.GUILD,type=0,allow='0',deny=str(p.VIEW))
        good=dict(common,permission_overwrites=[everyone])
        self.assertEqual(p.channel_scope(good,C,p.BASE_PEERS,p.NEEDED),PEERS)
        self.assertEqual(p.channel_scope(dict(good,parent_id=None),C,p.BASE_PEERS,p.NEEDED),PEERS)
        self.assertEqual(p.channel_scope(dict(good,permission_overwrites=[]),C,p.BASE_PEERS,p.NEEDED),PEERS)
        self.assertIsNone(p.channel_scope(good,C,p.BASE_PEERS,p.NEEDED|8))
        def direct(id):return dict(id=id,type=1,allow=str(p.NEEDED),deny='0')
        dm=dict(good,name='dm-charlie',parent_id=None,permission_overwrites=[everyone,direct(C),direct(B)])
        self.assertEqual(p.channel_scope(dm,C,p.BASE_PEERS,p.NEEDED),frozenset((C,B)))
        self.assertIsNone(p.channel_scope(dm,D,p.BASE_PEERS,p.NEEDED))
        m=message()
        self.assertIsNotNone(p.peer_input(dict(m,content='plain pair discussion',mentions=[]),C,CID,frozenset((B,C)),0))
        self.assertIsNone(p.peer_input(dict(m,content='plain guild discussion',mentions=[]),C,CID,PEERS,0))
        self.assertIsNone(p.channel_scope(dict(dm,permission_overwrites=dm['permission_overwrites']+[direct(D)]),C,p.BASE_PEERS,p.NEEDED))

    def test_more_than_any_previous_fixed_limit_and_duplicate(self):
        with tempfile.TemporaryDirectory() as td:
            db=Path(td)/'disc.sqlite'
            h=p.Chain(db)
            root=h.root_for(CID,M,None)
            old=M
            for i in range(128):
                mid=str(int(N)+i)
                self.assertEqual(h.root_for(CID,mid,old),root)
                self.assertTrue(h.claim(CID,root,f'New source {i}'))
                old=mid
            self.assertFalse(p.Chain(db).claim(CID,root,' NEW SOURCE 127. '))
            self.assertTrue(h.claim(p.HEALTH,root,'New source 127'))

    def run_handle(self,suggested,msg=None,validate=None,**options):
        msg=msg or message()
        validate=validate or (lambda:True)
        cid=msg['channel_id']
        route=f'/channels/{cid}/messages'
        writes=[]
        def req(io,method,path,params=None,body=None):
            if method=='POST':
                writes.append(body)
                return {'id':N}
            if path.endswith('/'+M): return msg
            if path.endswith('/'+N):return dict(id=N,channel_id=cid,content=writes[0]['content'],
                                                 author={'id':C},message_reference={'message_id':M})
            raise AssertionError(path)
        worker=Mock(return_value=suggested)
        with tempfile.TemporaryDirectory() as td:
            state=Path(td)
            ledger=Ledger(state/'ledger.db')
            chain=p.Chain(state/'peer.db')
            self.assertTrue(peer_live.handle(None,req,'Charlie',C,cid,route,ledger,Mock(),msg,
                            PEERS,0,worker,lambda:False,Mock(),chain,validate,**options))
        return worker,writes

    def test_continue_mentions_only_verified_sender(self):
        model,writes=self.run_handle('CONTINUE\nA new argument <@1234> not a target')
        self.assertEqual(len(writes),1)
        self.assertEqual(writes[0]['allowed_mentions'],{'parse':[],'users':[B],'replied_user':False})
        self.assertTrue(writes[0]['content'].startswith(f'<@{B}> CONTINUE\n'))
        self.assertNotIn('<@1234>',writes[0]['content'])
        self.assertIn('Never act',model.call_args.args[0])

    def test_done_no_echo_and_no_evidence_silent(self):
        _,writes=self.run_handle('DONE\nConsensus: keep the current proposal.')
        self.assertEqual(writes[0]['allowed_mentions']['users'],[])
        self.assertEqual(writes[0]['content'],'DONE\nConsensus: keep the current proposal.')
        for raw,msg in [('NO_NEW_EVIDENCE',None),('CONTINUE\nGive a counterargument!',None),
                        ('not called',message('DONE\nStop here')),('not called',message('NO_NEW_EVIDENCE'))]:
            model,writes=self.run_handle(raw,msg)
            self.assertFalse(writes)
            if msg:model.assert_not_called()

    def test_route_revalidation_blocks_model_or_send(self):
        model,writes=self.run_handle('CONTINUE\nnew',validate=lambda:False)
        model.assert_not_called()
        self.assertFalse(writes)
        states=iter((True,False))
        model,writes=self.run_handle('CONTINUE\nnew',validate=lambda:next(states))
        model.assert_called_once()
        self.assertFalse(writes)


    def test_beta_charlie_thesis_status_is_not_a_peer_debate(self):
        msg=dict(message('논문 1~5장 장별 구조 요약을 올려 주세요.'),channel_id=p.HEALTH)
        model,writes=self.run_handle('NO_NEW_EVIDENCE',msg,report=lambda:'검수 초안 저장. 회귀 미완료.')
        model.assert_not_called()
        self.assertEqual(writes[0]['content'],'DONE\n검수 초안 저장. 회귀 미완료.')
        self.assertEqual(writes[0]['allowed_mentions']['users'],[])
        self.assertEqual(writes[0]['message_reference']['message_id'],M)
        model,writes=self.run_handle('NO_NEW_EVIDENCE',msg,report=lambda:None)
        model.assert_not_called()
        self.assertIn('확인된 새 보고서',writes[0]['content'])

    def test_thesis_status_does_not_expand_sender_or_channel_permissions(self):
        provider=Mock(return_value='snapshot')
        for msg in (message('논문 구조 요약을 올려 주세요.'),
                    dict(message('논문 구조 요약을 올려 주세요.',sender=A),channel_id=p.HEALTH),
                    dict(message('DONE: 논문 구조 요약'),channel_id=p.HEALTH),
                    dict(message('논문 구조 요약을 올려 주세요.'),channel_id=p.HEALTH,edited_timestamp='changed')):
            if msg.get('edited_timestamp'):
                self.assertIsNone(p.peer_input(msg,C,p.HEALTH,PEERS,0))
                continue
            _,writes=self.run_handle('NO_NEW_EVIDENCE',msg,report=provider)
            self.assertFalse(writes)
        provider.assert_not_called()

if __name__=='__main__':unittest.main()

