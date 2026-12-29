"""Validate the bounded primary pass log. Bad telemetry must not hide an answer."""
from math import ceil

def validate(dispatch, length):
    if not isinstance(dispatch,dict) or 'steps' not in dispatch:return dispatch
    try:
        rows=dispatch['steps']
        total=dispatch['total']
        passes=dispatch['passes']
        if not isinstance(rows,list) or type(total)!=int or type(passes)!=int or total<0 or passes<1 or len(rows)!=min(passes,1024):
            raise ValueError
        if len(dispatch['events'])!=min(total,1024):raise ValueError
        first=total-len(dispatch['events'])
        previous=None
        samples=[]
        for i,s in enumerate(rows):
            if not isinstance(s,dict) or not all(type(s[k])==int and 0<=s[k]<=2**53 for k in
                ('at','graph','sample','scores','from','until','token','count','batch','prompt','tested','accepted','checked','lane')):
                raise ValueError
            if any(type(s[k])!=bool for k in ('sync','restore','repeat')) or s['mismatch']!=-1:raise ValueError
            if not 0<s['batch'] or s['prompt']>s['batch'] or s['token']+s['count']>length or s['from']>s['until'] or s['lane']>4:raise ValueError
            if s['count'] and (s['restore'] or not s['sync']):raise ValueError
            if not i and (s['at'] or passes==len(rows) and (s['token'] or s['from'])):raise ValueError
            if previous and previous!=(s['token'],s['from']):raise ValueError
            if i and s['at']<end:raise ValueError
            elapsed=s['graph']+s['sample']+s['scores']
            end=s['at']+elapsed
            previous=(s['token']+s['count'],s['until'])
            if s['count'] and s['batch']==1 and not s['prompt']:samples.append(elapsed)
        if previous!=(length,total):raise ValueError
        samples.sort()
        quant=lambda p:samples[ceil(p*len(samples))-1] if samples else None
        return dict(dispatch,summary=dict(p50=quant(.5),p95=quant(.95),single=len(samples),
                    first_event=first,first_pass=passes-len(rows)))
    except (KeyError,ValueError,IndexError,TypeError):
        return {'issue':'Incomplete timing record. Step links are unavailable.'}
