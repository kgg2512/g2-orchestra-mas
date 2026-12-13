"""Live adapter for text-only peer discussion; the owner task inbox is not used."""
import re
import time
from discord_io import legacy
from peer_discussion import (
    GUILD, PROJECTS, BASE_PEERS, DM_NAMES, MID, Chain, channel_scope, decision,
    peer_input, model_prompt, normalized, BETA, HEALTH,
)
from project_sources import SECRET
from team import Ledger, digest

def _access(row,self_id,member,roles,peers):
    if member.get('user',{}).get('id')!=self_id:
        return None
    base=legacy.role_permissions(roles,member)
    if base is None or base & 8:
        return None
    rules=row.get('permission_overwrites',[])
    role_scope=dict(row,permission_overwrites=[o for o in rules if int(o['type'])==0])
    perms=legacy.effective_permissions(base,member,role_scope)
    direct=next((o for o in rules if int(o['type'])==1 and o['id']==self_id),None)
    if perms is not None and direct:
        perms=perms & ~int(direct['deny']) | int(direct['allow'])
    return channel_scope(row,self_id,peers,perms)

def list_routes(io, request, self_id, member, roles, peers):
    routes={}
    rows=request(io,'GET',f'/guilds/{GUILD}/channels')
    if not isinstance(rows,list):
        return {}
    for row in rows:
        cid=row.get('id','')
        if not isinstance(cid,str) or not MID.fullmatch(cid) or row.get('type')!=0:
            continue
        allowed=_access(dict(row,guild_id=row.get('guild_id',GUILD)),self_id,member,roles,peers)
        if allowed and self_id in allowed:
            routes[cid]=(row['name'],allowed)
    return routes

def current_route(io,request,self_id,cid,member,roles,peers):
    row=request(io,'GET',f'/channels/{cid}')
    if row.get('id')!=cid:return None
    return _access(row,self_id,member,roles,peers)

def approved_report(path):
    """Load a recent local release snapshot, never a path supplied over Discord."""
    try:
        if path.is_symlink() or not path.is_file():return None
        st=path.stat()
        if st.st_size>7000 or not 0<=time.time()-st.st_mtime<=86400:return None
        text=path.read_text(encoding='utf-8').strip()
    except (OSError, UnicodeError):
        return None
    return text if text and len(text)<=1450 and not SECRET.search(text) else None

def _charlie_report_request(self_id,cid,sid,m,prompt):
    return (self_id==BASE_PEERS['Charlie'] and cid==HEALTH and sid==BETA
            and {x.get('id') for x in m.get('mentions',[])}=={self_id}
            and decision(prompt)[0]!='CONTINUE'
            and bool(re.search(r'논문|[1１]\s*[~～–—-]\s*[5５]\s*장|장별',prompt))
            and bool(re.search(r'요약|보고|진행률|진행\s*상황',prompt)))

def handle(io, request, name, self_id, cid, route, ledger, guard, m, allowed, cutover,
           model, cancel, checked_quota, chain, validate, *, report=None):
    incoming=peer_input(m,self_id,cid,allowed,cutover)
    if not incoming:return False
    sid,prompt,parent=incoming
    mid=m['id'];key='peer:'+cid+':'+mid
    if SECRET.search(prompt) or decision(prompt)[0]=='NO_NEW_EVIDENCE' or (
            prompt.split(None,1)[0].upper().rstrip(':')=='DONE'):
        return True
    if cancel():return True
    with ledger.db() as db:
        if db.execute('SELECT 1 FROM writes WHERE key=?',(key,)).fetchone():return True
    def current():
        if not validate():return False
        fresh=request(io,'GET',f'{route}/{mid}')
        return fresh.get('id')==mid and peer_input(fresh,self_id,cid,allowed,cutover)==incoming
    if not current():return True
    root=chain.root_for(cid,mid,parent)
    # Rootless repeated pings with identical text cool down for 60 seconds.
    marker=str(int(mid)//(60000*4194304)) if prompt.casefold()=='ping' else (mid if parent is None else root)
    report_request=_charlie_report_request(self_id,cid,sid,m,prompt)
    # Status requests are not a debate and never run the requested task here.
    if report_request:
        body_text=prompt
        answer=report() if report else None
        if not isinstance(answer,str) or not answer.strip() or len(answer)>1450 or SECRET.search(answer):
            answer='논문 보고 요청을 받았습니다. 확인된 새 보고서가 없어 진행률이나 완료를 추정하지 않겠습니다.'
        raw='DONE\n'+answer
    else:
        if chain.already_said(cid,marker,self_id+':'+sid+':input:'+prompt):return True
        checked_quota(guard,cancel)
        if not chain.claim(cid,marker,self_id+':'+sid+':input:'+prompt):return True
        before=decision(prompt)
        body_text=before[1] if before[0]=='CONTINUE' else prompt
        if not body_text or cancel():return True
        try:
            if body_text.casefold()=='ping':
                raw='DONE\n정상'
            else:
                # This is a short context window, not a conversation turn limit.
                history=[]
                prev=parent
                for _ in range(4):
                    if prev is None or cancel():break
                    try:
                        earlier=request(io,'GET',f'{route}/{prev}')
                    except Exception:
                        break
                    a=earlier.get('author') or {}
                    text=earlier.get('content') or ''
                    if (earlier.get('id')!=prev or earlier.get('channel_id')!=cid or
                            earlier.get('guild_id',GUILD)!=GUILD or a.get('bot') is not True or
                            a.get('id') not in allowed or not isinstance(text,str) or SECRET.search(text)
                            or any(earlier.get(k) for k in ('edited_timestamp','webhook_id','attachments','message_snapshots'))):
                        break
                    if text.startswith('<@') and '>' in text:text=text.split('>',1)[1].strip()
                    history.append(text[:850])
                    ref=earlier.get('message_reference') or {}
                    prev2=ref.get('message_id') if ref.get('channel_id',cid)==cid else None
                    prev=prev2 if isinstance(prev2,str) and MID.fullmatch(prev2) and int(prev2)<int(prev) else None
                raw=model(model_prompt(body_text,name,tuple(reversed(history))),cancel)
        except Exception:
            return True
    if not isinstance(raw,str) or not raw.strip() or SECRET.search(raw):return True
    result, answer=decision(raw)
    answer=answer.replace('<@','<\u200b@')[:(1450 if report_request else 950)].strip()
    if result=='NO_NEW_EVIDENCE' or not answer or normalized(answer)==normalized(body_text) or not current() or cancel():
        return True
    output_root=mid if report_request else root
    if chain.already_said(cid,output_root,answer):return True
    checked_quota(guard,cancel)
    if report_request and (cancel() or not current()):return True
    if not chain.claim(cid,output_root,answer):return True
    content=f'<@{sid}> CONTINUE\n{answer}' if result=='CONTINUE' else 'DONE\n'+answer
    if not ledger.write_begin(key,content):return True
    receipt=None
    try:
        sent=request(io,'POST',route,body={
            'content':content,'allowed_mentions':{'parse':[],'users':[sid] if result=='CONTINUE' else [],
                                                 'replied_user':False},
            'message_reference':{'message_id':mid,'fail_if_not_exists':True},
            'nonce':digest(name+':'+key)[:24],'enforce_nonce':True,'flags':4})
        receipt=sent.get('id')
        if not isinstance(receipt,str) or not MID.fullmatch(receipt):raise ValueError('peer_receipt_missing')
        v=request(io,'GET',f'{route}/{receipt}')
        if (v.get('id')!=receipt or v.get('channel_id')!=cid or v.get('content')!=content
            or v.get('author',{}).get('id')!=self_id or (v.get('message_reference') or {}).get('message_id')!=mid):
            raise ValueError('peer_receipt_unverified')
        chain.record(cid,receipt,root)
        ledger.write_end(key,'confirmed',receipt)
    except Exception:
        ledger.write_end(key,'write_unknown',receipt)
        raise
    return True

