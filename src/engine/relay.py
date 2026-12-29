"""Offline, versioned benchmark protocol. No conversation, memory or tool calls."""
import hashlib,json,math,re,time
from decimal import Decimal
from pathlib import Path
from statistics import median
from transit import validate

FULL="3730d312f6e3440559ace48831e51066acaca737f6eabec99bccb9e4b3c39d14"
SAMPLE="ecb81bb3d03ea2e589faf4ea0e0d99cd47b7a9ad321b74351105f36351c63a91"
IDS=(1111,805,555,310,602,291,1148,964,8,567)
CASES=(
 ("stride","Python 3: evaluate list(range(1, 19, 3))[1::2].",[4,10,16]),
 ("alias","Python 3: a=[2,3]; b=a[:]; a[0]=6; b+=a; what is b?",[2,3,6,3]),
 ("edit","\n".join(f"def price_{i}(v): return v + {13*i}" for i in range(72))+
  "\nReplace price_47 with def price_47(v): return 5*v. Give [price_47(6),price_61(2)].",[30,795]),
 ("lookup","For the JSON object "+json.dumps({f"n{i}":i*7-10 for i in range(96)})+
  ", return an array with the values for n5, n71 and n84.",[25,487,578]))
def edit_cases():
    result=[]
    for key,edits in [('copy',{}),('middle',{24:900}),('three',{5:901,19:902,37:903})]:
        data=[(41*i+17)%997 for i in range(48)]
        instructions='Copy this JSON array exactly.'
        if edits:
            instructions='Change only these zero-based indices: '+', '.join(f'{i} to {v}' for i,v in edits.items())+'.'
        text=instructions+' Return just the JSON array, with no other text.\n'+json.dumps(data)
        for i,v in edits.items():data[i]=v
        result.append((key,text,data))
    return result
class Invalid(ValueError):pass
class Cancelled(Exception):pass
def digest(data):
    return hashlib.sha256(json.dumps(data,ensure_ascii=True,sort_keys=True,allow_nan=False,separators=(',',':')).encode()).hexdigest()

def cases(suite,folder,full_path=None):
    if suite in ('arc','recall'):
        from bench_sets import arc,recall
        if suite=='arc':
            try:return arc(full_path)
            except ValueError as e:raise Invalid(str(e))from e
        rows=recall()
        return rows,digest(rows)
    if suite=='edits':
        rows=edit_cases()
        return rows,digest(rows)
    if suite=='code':
        return [(name,q+'\nReturn just the JSON array, with no other text.',a) for name,q,a in CASES],digest(CASES)
    if suite not in ('gsm10','gsmfull'):raise Invalid('Unknown benchmark.')
    if suite=='gsm10':
        file=folder/'gsm10.jsonl'
        expected,ids=SAMPLE,IDS
    else:
        file=Path(full_path or '')
        if not file.is_absolute() or str(file).startswith('\\\\') or file.suffix.lower()!='.jsonl':
            raise Invalid('Choose the unmodified local GSM8K test.jsonl.')
        expected,ids=FULL,range(1319)
    if not file.is_file() or file.stat().st_size>1000000:raise Invalid('Invalid benchmark data file.')
    with file.open('rb') as src:raw=src.read(1000001).replace(b'\r\n',b'\n')
    if hashlib.sha256(raw).hexdigest()!=expected:raise Invalid('Dataset fingerprint mismatch. Use the original test file.')
    result=[]
    for index,line in zip(ids,raw.splitlines(),strict=True):
        row=json.loads(line)
        result.append((str(index),row['question']+'\nSolve the problem. End your response with a separate line containing #### followed by the numeric answer.',row['answer'].rsplit('#### ',1)[1]))
    return result,expected

def grade(suite,output,expected):
    try:
        if suite=='arc':return output.strip()==expected[1]
        if suite in ('code','edits','recall'):return digest(json.loads(output))==digest(expected)
        answer=re.search(r'(?m)^####[ \t]+(-?(?:\d+|\d{1,3}(?:,\d{3})+)(?:\.\d+)?)[ \t]*\Z',output.strip())
        return bool(answer and len(answer[1])<=64 and Decimal(answer[1].replace(',',''))==Decimal(expected.replace(',','')))
    except (ValueError,RecursionError,ArithmeticError):return False

def request(decoder,model,suite,task,limit,scores,cancel):
    key,text,answer=task
    body=dict(model=model,messages=[dict(role='user',content=text)],temperature=0,seed=42,
              max_tokens=limit,cache_prompt=False,stream_options={'include_usage':True})
    if suite in ('arc','recall'):
        body['chat_template_kwargs']={'enable_thinking':False}
    if suite=='arc':
        body['grammar']='root ::= '+' | '.join(json.dumps(letter)for letter in answer[0])
    if scores:body.update(logprobs=True,top_logprobs=5)
    if cancel.is_set():raise Cancelled
    begin=time.perf_counter()
    first=done=None
    parts={'content':[],'reasoning':[]}
    recorded=[]
    for event in decoder.stream(body):
        if cancel.is_set():raise Cancelled
        kind=event['type']
        if kind in parts:
            if first is None and event['text']:first=time.perf_counter()
            parts[kind].append(event['text'])
        elif kind=='score':
            r=event['record']
            items=[r]+r.get('top',[])
            if len(items)!=6 or any(i.get('logprob') is None for i in items):
                raise Invalid('Incomplete token score data.')
            recorded.append([[i.get('id'),i.get('bytes'),i.get('token'),i['logprob']] for i in items])
        elif kind=='done':done=event
    wall=time.perf_counter()-begin
    if cancel.is_set():raise Cancelled
    if not done or done.get('finish_reason') not in ('stop','length') or done.get('tool_calls') or first is None:
        raise Invalid('No complete decoder response.')
    tm=done['timings']
    n=tm.get('predicted_n')
    ms=tm.get('predicted_ms')
    if type(n)!=int or n<1 or not isinstance(ms,(int,float)) or not math.isfinite(ms) or ms<=0 or tm.get('cache_n')!=0:
        raise Invalid('Expected uncached decoder timings.')
    if scores and not recorded:raise Invalid('Missing recorded probabilities.')
    content=''.join(parts['content'])
    reasoning=''.join(parts['reasoning'])
    finish=done['finish_reason']
    snap=done.get('snapshot') or {}
    lanes=[]
    if decoder.deferred:
        pieces=snap.get('pieces') or []
        timing=validate(snap.get('dispatch') or {},len(pieces))
        if not pieces or not timing.get('steps'):raise Invalid('Incomplete Replay timing. Try Ambient.')
        lanes=sorted({s['lane'] for s in timing['steps'] if s['lane']})
    from flow import traffic
    observed=traffic(timing) if decoder.deferred else None
    drafts=tm.get('draft_n',0)
    accepted=tm.get('draft_n_accepted',0)
    if type(drafts)!=int or type(accepted)!=int or not 0<=accepted<=drafts:
        raise Invalid('Bad draft counts.')
    return dict(task=key,correct=finish=='stop' and grade(suite,content,answer),finish=finish,
      traffic=observed,proposed=drafts,accepted=accepted,
      input_hash=digest(text),output_hash=digest([content,reasoning]),score_hash=digest(recorded) if scores else None,
      score_rows=len(recorded),lanes=lanes,prompt_tokens=tm['prompt_n'],cached=tm['cache_n'],
      tokens=n,decode_ms=ms,tps=round((n-1)*1000/ms,3),first_ms=round((first-begin)*1000,2),wall=round(wall,4))

def aggregate(rows):
    if not rows:return {}
    lat=sorted(r['first_ms'] for r in rows)
    return dict(graded=len(rows),correct=sum(r['correct'] for r in rows),tokens=sum(r['tokens'] for r in rows),
        tps=round(sum(r['tokens']-1 for r in rows)*1000/sum(r['decode_ms'] for r in rows),3),
        first_ms=round(median(lat),2),p95_ms=lat[math.ceil(.95*len(lat))-1],wall=round(sum(r['wall'] for r in rows),4),
        limited=sum(r['finish']=='length' for r in rows))

def run(decoder,model,folder,options,meta,cancel,progress):
    suite=options.get('suite','code')
    tasks,fingerprint=cases(suite,folder,options.get('file'))
    scores=options.get('scores') is True
    limit={'code':768,'edits':768,'arc':4,'recall':128}.get(suite,1536)
    receipt=dict(protocol={'arc':'arc-direct-1','recall':'recall-1'}.get(suite,'relay-1'),suite=suite,dataset=fingerprint,model=model,**meta,limit=limit,
        temperature=0,seed=42,recorded=scores,requested=len(tasks),rows=[],complete=False)
    def tick(state,problem=''):
        receipt.update(state=state,problem=problem,summary=aggregate(receipt['rows']))
        progress(receipt)
    try:
        tick('warming')
        request(decoder,model,'code',('warmup','Reply with just the JSON array [1, 2, 3].',[1,2,3]),512,scores,cancel)
        tick('running')
        for task in tasks:
            row=request(decoder,model,suite,task,limit,scores,cancel)
            receipt['rows'].append(row)
            if len(receipt['rows'])<len(tasks):tick('running')
        receipt['complete']=True
        tick('complete')
    except Cancelled:tick('cancelled')
    except Exception as e:
        if cancel.is_set():tick('cancelled')
        else:tick('failed',str(e) if isinstance(e,Invalid) else 'Decoder failed during this sample.')
    return receipt
