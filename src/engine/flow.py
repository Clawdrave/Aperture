"""Live single-token expert policies and bounded dispatch accounting."""

def select(request,profile,gpu):
    policy=request.get('flow','off')
    if policy=='off':return policy
    if policy not in ('direct','window','decay','hybrid'):
        raise ValueError('Unknown expert cache policy.')
    if not gpu or profile not in ('Sprint','Echo') or request.get('mode')!='Replay':
        raise ValueError('Expert cache experiments require GPU Replay on Sprint or Echo.')
    return policy

def traffic(dispatch):
    """No extrapolation from the 1,024 most recent dispatches per answer."""
    try:
        total=dispatch['total']
        rows=dispatch['events']
        if type(total)!=int or total<1 or len(rows)!=min(total,1024):return None
        summary=dict(total=total,calls=0,hits=0,fills=0,cpu=0,bytes=0)
        for event in rows:
            if type(event['batch'])!=int or event['batch']<1:return None
            if event['batch']!=1:continue
            summary['calls']+=1
            for field in ('hits','fills','cpu','bytes'):
                n=event[field]
                if type(n)!=int or n<0 or n>2**53:return None
                summary[field]+=n
        return summary if summary['calls'] else None
    except (KeyError,TypeError):return None