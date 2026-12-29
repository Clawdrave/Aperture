"""Volatile handle for one native snapshot. No prompt IDs cross the socket."""
import math
from collections import OrderedDict

def provenance(messages):
    """Unmodified text only. Unmatched template pieces stay unclassified."""
    spans=[]
    def add(kind,text):
        if text and len(text)<=32768:spans.append(dict(kind=kind,text=text))
    for message in messages:
        text=message.get('content')
        role=message.get('role')
        if not isinstance(text,str):continue
        if role=='user':
            if 'parts' in message:
                for category,segment in message['parts']:add(category,segment)
                continue
            if text.startswith('[Saved memories]\n') and '[/Saved memories]\n\n' in text:
                prefix,sep,text=text.partition('[/Saved memories]\n\n')
                add(4,prefix+sep)
            add(2,text)
        elif role in ('system','assistant','tool'):add({'system':1,'assistant':3,'tool':5}[role],text)
    return spans[:256]
import time

CONTROL='/v1/chat/completions/control'

class Snapshot:
    def __init__(self,sid,mid,decoder,packet,messages=()):
        self.spans=provenance(messages)
        self.dispatch=packet.get('dispatch') or {}
        self.windows=OrderedDict()
        self.sid=sid
        self.mid=mid
        self.owner=(decoder.profile,decoder.count_identity)
        self.serial=packet.get('serial')
        self.pieces=packet.get('pieces')
        self.boundary=packet.get('boundary')
        if (not isinstance(self.serial,str) or not self.serial.isdecimal()
            or type(self.boundary)!=int or self.boundary<1 or not isinstance(self.pieces,list)
            or not self.pieces or self.boundary+len(self.pieces)>4096
            or any(type(piece)!=str for piece in self.pieces)):
            raise ValueError("Invalid decoder snapshot.")
        from transit import validate
        self.dispatch=validate(self.dispatch,len(self.pieces))
    def describe(self):
        return dict(type="snapshot",sid=self.sid,mid=self.mid,pieces=self.pieces,boundary=self.boundary,dispatch=self.dispatch)
    def request(self,decoder,req,routes):
        if ((self.sid,self.mid)!= (req.get('sid'),req.get('mid')) or
            self.owner!=(decoder.profile,decoder.count_identity)):
            raise ValueError("This replay has expired.")
        start,count,layer,head=(req.get(k,v) for k,v in [('start',0),('count',1),('layer',-1),('head',0)])
        if (any(type(x)!=int for x in [start,count,layer,head]) or not 0<=start<len(self.pieces)
           or not 1<=count<=16 or not -1<=layer<128 or not 0<=head<128):
            raise ValueError("Invalid replay window.")
        atlas=req.get('atlas',False)
        omit=req.get('omit',-1)
        if type(omit)!=int or type(atlas)!=bool or (omit!=-1 and not 0<omit<self.boundary-1) or ((atlas or omit!=-1) and count!=1):
            raise ValueError('Select one step and a valid prompt key.')
        before=time.monotonic()
        key=(layer,head,bool(routes),atlas,omit,start)
        length=min(count,len(self.pieces)-start)
        # A contained subwindow uses the original measured rows. Never splice
        # partial windows with possibly different prefill batch boundaries.
        for k in reversed(self.windows):
            stored=self.windows[k]
            offset=start-k[-1]
            if k[:-1]==key[:-1] and offset>=0 and offset+length<=len(stored):
                self.windows.move_to_end(k)
                return dict(type='reconstruction',sid=self.sid,mid=self.mid,start=start,
                    cached=True,seconds=round(time.monotonic()-before,4),trace=dict(records=stored[offset:offset+length]))
        result=decoder._request('POST',CONTROL,dict(id=self.serial,action='aperture_after',
            start=start,count=count,layer=layer,head=head,routes=bool(routes),spans=self.spans,atlas=atlas,omit=omit),timeout=120)
        if not result.get('success'):
            raise ValueError(result.get('message') or 'Replay unavailable.')
        data=result['aperture']
        rows=data['records']
        if data.get('serial')!=self.serial or len(rows)!=min(count,len(self.pieces)-start):
            raise ValueError("Incomplete or stale attention replay.")
        for i,row in enumerate(rows,start):
            # A raw model sequence also includes controls and possibly reasoning.
            row['channel']='generated'
            sample=row['attention']
            pos=self.boundary+i-1
            if (sample.get('step')!=i or sample.get('position')!=pos or sample.get('prompt_n')!=self.boundary or
                sample.get('mode')!='Replay' or row.get('token')!=self.pieces[i] or
                layer>=0 and sample.get('layer')!=layer or not sample.get('heads') or len(sample['heads'])>4 or
                sample['heads'][0]['head']!=head or 'seed_ids' in sample or 'prior' in sample or
                type(row['same'])!=bool or row['same'] and (row['rank']!=1 or row['gap']!=0 or row['best']!=row['token']) or
                not math.isfinite(row['gap']) or row['gap']<0 or row['rank']<1):
                raise ValueError("Replay alignment failed.")
            for h in sample['heads']:
                if h.get('sources'):
                    weights=h['sources']
                    if len(weights)!=8 or any(not 0<=v<=1.005 for v in weights) or abs(sum(weights)-h['total'])>1e-5:
                        raise ValueError('Unreliable source weights.')
                keys=h['keys']
                indexes={k['i'] for k in keys}
                if (len(keys)!=len(indexes) or min(indexes)<0 or max(indexes)!=pos
                    or any(not 0<=k['weight']<=1.005 for k in keys)
                    or not abs(sum(k['weight'] for k in keys)+h['other']-h['total'])<1e-5
                    or not abs(h['generated']+h['prompt']-h['total'])<1e-5
                    or not abs(h['total']+h['sink']-1)<.005):
                    raise ValueError("Unreliable replay weights.")
        self.windows[key]=rows
        self.windows.move_to_end(key)
        while len(self.windows)>6:self.windows.popitem(last=False)
        return dict(type='reconstruction',sid=self.sid,mid=self.mid,start=start,
                    cached=False,seconds=round(time.monotonic()-before,3),trace=dict(records=rows))
    def forget(self,decoder):
        self.windows.clear()
        self.spans=[]
        decoder._request('POST',CONTROL,dict(id=self.serial,action='aperture_clear'),timeout=10)

