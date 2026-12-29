"""Aperture Prism. In-process replay of the latest locally captured turn only."""
import json

class Replay:
    def __init__(self):
        self.ids=[]
        self.seed=None
        self.valid=True
        self.key=None

    def ingest(self,row):
        a=row.get('attention') or {}
        seed=a.pop("seed_ids",None)
        prior=a.pop("prior",[])
        if not self.valid:return
        if seed:
            if self.seed is None:self.seed=list(seed)
            elif seed!=self.seed:self.valid=False
        step=a.get('step',-1)
        if (not self.seed or not 0<=step<4096 or len(self.seed)+step!=a.get('position',-2)+1
                or type(row.get("id"))!=int or step<len(self.ids) or step-len(prior)>len(self.ids)):
            self.valid=False
            return
        for i,tok in enumerate(prior,step-len(prior)):
            if i<0 or (i<len(self.ids) and self.ids[i]!=tok):
                self.valid=False
                return
            if i==len(self.ids):self.ids.append(tok)
        self.ids.append(row['id'])

    def bind(self,sid,mid,decoder,rows,answer):
        if self.valid and self.seed and self.ids:
            self.key=(sid,mid,decoder.count_identity,decoder.profile)
            self.rows=rows
            self.answer=answer

    def matches(self,sid,mid,decoder):
        return bool(self.key and self.key==(sid,mid,decoder.count_identity,decoder.profile))

    def plan(self,sid,mid,decoder,idx,pick):
        if not self.matches(sid,mid,decoder) or not 0<=idx<len(self.rows):
            raise ValueError("This reply no longer has its private token prefix.")
        row=self.rows[idx]
        if row['channel']!='content' or pick < -1 or pick>=len(row['top']):
            raise ValueError("Branch from a recorded answer token.")
        candidate=row if pick==-1 else row['top'][pick]
        step=row["attention"]["step"]
        if self.ids[step]!=row['id'] or type(candidate.get('id'))!=int or candidate['id']<0:
            raise ValueError("Incomplete token identity.")
        # Restrict display to the verified, uninterrupted visible answer segment.
        prior=[]
        start=idx
        while start>0 and self.rows[start-1]['channel']=='content':
            start-=1
        for j,r in enumerate(self.rows[start:idx],start):
            if r['attention']['step']!=step-(idx-j) or not r.get('bytes'):
                raise ValueError("Incomplete answer boundary. Try an earlier token.")
            prior.extend(r['bytes'])
        try:
            before=bytes(prior).decode('utf8')
            replacement=bytes(candidate.get('bytes') or []).decode('utf8')
            old=bytes(row.get('bytes') or []).decode('utf8')
        except (ValueError,TypeError):
            raise ValueError("Choose a complete UTF-8 token.") from None
        if (not replacement or not old or any(s in replacement for s in ('<|','<think','</think','<tool'))
                or not self.answer.startswith(before+old)):
            raise ValueError("The visible answer boundary could not be verified.")
        return self.seed+self.ids[:step]+[candidate['id']],before+replacement

def continue_reply(replay,decoder,store,req,engine,settings,emit):
    sid,mid=req['sid'],req['mid']
    ids,answer=replay.plan(sid,mid,decoder,req['index'],req['pick'])
    chat=store.get(sid)
    m=next((m for m in chat['messages'] if m['id']==mid and m['role']=='assistant'),None)
    if not m or m['content']!=replay.answer or m.get('tool_calls'):
        raise ValueError("The original reply is unavailable.")
    if len(ids)>=4095:raise ValueError("The analysis context is full.")
    opts=settings.get()
    payload=dict(prompt=ids, max_tokens=min(4096-len(ids),opts['max_tokens']),
                 temperature=opts['temperature'],cache_prompt=False, stop=["<|","<tool_call>","<think>","</think>"])
    finish=None
    for ev in decoder.stream(payload):
        if engine.stop_requested.is_set():return None
        if ev["type"]=="content":
            answer+=ev["text"]
            emit(dict(type="branch_text",text=ev["text"]))
        if ev["type"]=="done":finish=ev.get("finish_reason")
    if engine.stop_requested.is_set():return None
    if finish not in ('stop','length'):raise ValueError("Decoder interrupted. Original chat preserved.")
    prefix=[x for x in chat['messages'] if x['seq']<m['seq']]
    prefix.append(dict(role='assistant',content=answer,meta={'fork':{'step':req['index']+1,'sid':sid,'mid':mid},
        'stats':{'finish_reason':finish}}))
    # SessionStore's atomic import starts a fresh summary. Never copy later context.
    branch=store.import_json(dict(format='aperture.session.v1',session=dict(
        title=chat['title'],notes_snapshot=chat.get('notes_snapshot',''),messages=prefix)))
    store.rename(branch['id'],'Branch · '+chat['title'][:96])
    return branch['id']
