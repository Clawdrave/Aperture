"""Read-only summaries of local histories. No model calls or tool execution."""
import hashlib
import json
import math

def prompt_digest(payload):
    # Model, sampler and performance settings are comparison dimensions.
    obj={k:payload.get(k) for k in ('messages','tools','tool_choice')}
    return hashlib.sha256(json.dumps(obj,sort_keys=True,ensure_ascii=False,separators=(',',':')).encode()).hexdigest()

def trace_signals(rows,span=8):
    """Exact repeated runs within a channel. Store positions, never duplicate text."""
    if not 2<=span<=64:raise ValueError('Invalid repetition length')
    seen={}
    window=[]
    previous=None
    runs=[]
    gaps=[]
    for i,r in enumerate(rows):
        channel=r.get('channel')
        time=r.get('received_ms')
        if type(time) in (int,float) and math.isfinite(time) and time>=0:
            if previous is not None and time>previous:gaps.append((time-previous,i))
            previous=time
        else:previous=None
        token=r.get('id')
        raw=r.get('bytes')
        if type(token)!=int or token<0:
            token=tuple(raw) if isinstance(raw,list) and raw and all(type(b)==int and 0<=b<=255 for b in raw) else None
        if channel not in ('reasoning','content') or token is None:
            window.clear()
            continue
        if window and window[-1][0]!=channel:window.clear()
        window.append((channel,token))
        if len(window)<span:continue
        key=tuple(window)
        window.pop(0)
        here=i-span+1
        first=seen.setdefault(key,here)
        if first+span>here:continue
        if runs and runs[-1]['end']==i and runs[-1]['start']-runs[-1]['first']==here-first:
            runs[-1]['end']=i+1
        elif not runs or runs[-1]['end']<=here:
            runs.append(dict(first=first,start=here,end=i+1))
    return dict(span=span,repeats=runs,slowest=max(gaps)[1] if gaps else None)

def catalog(store):
    with store.lock:
        rows=store.conn.execute("""SELECT m.id,m.session_id,m.content,m.meta,s.title,
                    EXISTS(SELECT 1 FROM token_traces t WHERE t.message_id=m.id) AS recorded
                    FROM messages m JOIN sessions s ON m.session_id=s.id
                    WHERE s.archived=0 AND m.role='assistant' AND m.content!=''
                    ORDER BY m.id DESC LIMIT 120""").fetchall()
    index={r['id']:r['session_id'] for r in rows}
    out=[]
    for r in rows:
        meta=json.loads(r['meta'] or '{}')
        stats=meta.get('stats') or {}
        fork=meta.get('fork') or {}
        parent=fork.get('mid')
        verified=type(parent)==int and parent<r['id'] and index.get(parent)==fork.get('sid') and parent in index
        out.append(dict(mid=r['id'],sid=r['session_id'],title=r['title'][:72],preview=r['content'][:68],
            profile=stats.get('profile') or stats.get('model') or 'Local',recorded=bool(r['recorded']),
            parent=parent if verified else None,step=fork.get('step')))
    return out

def comparison(store,a,b):
    def fetch(mid):
        if type(mid)!=int:raise ValueError('Choose two saved replies.')
        with store.lock:
            row=store.conn.execute("SELECT * FROM messages WHERE id=? AND role='assistant'",(mid,)).fetchone()
        if not row:raise ValueError('This reply was deleted.')
        m=store._message_dict(row)
        try:trace=store.token_trace(m['session_id'],mid)['records']
        except KeyError:trace=[]
        return m,trace
    ma,ta=fetch(a)
    mb,tb=fetch(b)
    def describe(m,t):
        st=m['meta'].get('stats') or {}
        return dict(mid=m['id'],sid=m['session_id'],answer=m['content'][:8000],truncated=len(m['content'])>8000,
                    reasoning_chars=len(m.get('reasoning') or ''),scores=len(t),
                    stats={k:st[k] for k in ('profile','model','tokens_per_second','seconds','first_token_seconds',
                        'completion_tokens','prompt_tokens_cached','finish_reason','temperature','draft_n','draft_n_accepted') if k in st})
    sa=ma['meta'].get('stats') or {}
    sb=mb['meta'].get('stats') or {}
    result=dict(type='compare_result',a=describe(ma,ta),b=describe(mb,tb),
        same_answer=ma['content']==mb['content'],same_reasoning=ma.get('reasoning')==mb.get('reasoning'),
        same_prompt=bool(sa.get('request_hash')) and sa['request_hash']==sb.get('request_hash'),
        same_model=bool(sa.get('tokenizer')) and sa['tokenizer']==sb.get('tokenizer'))
    if not ta or not tb or not result['same_model']:return result
    shared=0
    first_token=first_score=first_route=None
    routes=0
    maximum=None
    def identity(r):
        return (r.get('id'),r.get('bytes'),r.get('token'),r.get('channel'))
    for i,(x,y) in enumerate(zip(ta,tb)):
        if identity(x)!=identity(y):
            first_token=i
            break
        shared+=1
        if first_score is None and (x.get('top')!=y.get('top') or x.get('logprob')!=y.get('logprob')):first_score=i
        if all(type(r.get('logprob')) in (float,int) for r in (x,y)):
            delta=abs(x['logprob']-y['logprob'])
            if math.isfinite(delta):maximum=delta if maximum is None else max(delta,maximum)
        rx=x.get('attention',{}).get('routes')
        ry=y.get('attention',{}).get('routes')
        if rx and ry:
            routes+=1
            if rx!=ry and first_route is None:first_route=i
    if first_token is None and len(ta)!=len(tb):first_token=shared
    result.update(shared=shared,first_token=first_token,first_score=first_score,first_route=first_route,
        route_pairs=routes,maximum=maximum)
    marks=sorted({i for i in [first_token,first_score,first_route] if i is not None})
    def point(t,i):
        if i>=len(t):return dict(token='[end]')
        r=t[i]
        return {key:r.get(key) for key in ('token','id','channel','logprob')}
    result['differences']=[dict(index=i,a=point(ta,i),b=point(tb,i)) for i in marks]
    if first_token is not None:
        for key,trace in [('a',ta),('b',tb)]:
            result[key]['token']=trace[first_token].get('token') if first_token<len(trace) else '[end]'
    return result

from collections import Counter,deque,OrderedDict
def simulate(rows,capacity,policy,period=4,window=32):
    if policy not in ("first","cross","retry","window","strict","freeze") or period < 1 or capacity < 0 or window < 1:
        raise ValueError("Invalid cache configuration")
    ranked = policy in ("window","strict")
    cache=OrderedDict()
    history=deque()
    frequency=Counter()
    cold=Counter()
    n=hits=uploaded=0
    for step,batch in enumerate(rows):
        missing=[]
        n+=len(batch)
        for e in batch:
            if e in cache:
                hits+=1
                cache.move_to_end(e)
            else:
                missing.append(e)
                cold[e]=min(3,cold[e]+1)
        possible=[e for e in missing if cold[e]==2] if policy=='cross' else missing
        if policy=='retry':possible=[e for e in missing if cold[e]>=2]
        if ranked:
            possible=sorted((e for e in missing if frequency[e]),key=frequency.get,reverse=True)
        # One upload per period after filling the layer cache. No saved credit.
        if possible and (len(cache)<capacity or (policy!='freeze' and step%period==0)):
            victim=None
            if len(cache)>=capacity:
                candidates=[e for e in cache if e not in batch]
                if candidates:
                    victim=min(candidates,key=lambda e: frequency[e]) if ranked else candidates[0]
            if len(cache)<capacity or victim is not None:
                if victim is None or not ranked or frequency[possible[0]]>=frequency[victim]+int(policy=='strict'):
                    if victim is not None:del cache[victim]
                    cache[possible[0]]=True
                    uploaded+=1
        history.append(batch)
        frequency.update(batch)
        if len(history)>window:
            for e in history.popleft():
                frequency[e]-=1
                if not frequency[e]:del frequency[e]
        if len(cache)>capacity:raise RuntimeError('capacity violation')
    return n,hits,uploaded


def budget(dispatch):
    """Cold, equally partitioned cache. Count single-token dispatches only."""
    groups={}
    for e in dispatch.get('events',[]):
        route=tuple(x[0] for x in e['states'])
        if e['batch']==1 and route:
            if len(set(route))!=len(route) or not all(0<=x<e['width'] for x in route):
                raise ValueError('Invalid dispatch')
            groups.setdefault(e['layer'],[]).append(route)
    if not groups:return []
    rows=[]
    for cap in [4,8,16,32]:
        for policy in ['retry','strict']:
            n,hits,moves=map(sum,zip(*(simulate(routes,cap,policy) for routes in groups.values())))
            rows.append(dict(slots=cap,policy=policy,n=n,hits=hits,uploads=moves,host=n-hits-moves))
    return rows
