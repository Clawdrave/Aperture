"""Local diagnostics, isolated from chats, tools, and private data."""
import string,hashlib,json
from pathlib import Path
ARC_HASH='91aa28fefd4fe2b79e32593c4954f87728ee3bb40f5c5341686c8e526ee295da'
def arc(file):
    path=Path(file or '')
    if not path.is_file() or path.stat().st_size>2_000_000:raise ValueError('Choose a prepared ARC-Challenge test file.')
    with path.open('rb') as stream:raw=stream.read(2_000_001)
    if hashlib.sha256(raw).hexdigest()!=ARC_HASH:raise ValueError('ARC file differs from the pinned test set. Use Prepare-ARC again.')
    return arc_questions(json.loads(raw)),ARC_HASH
def arc_questions(data):
    tasks=[]
    for uid,question,choices,key in data:
        letters=string.ascii_uppercase[:len(choices['text'])]
        prompt='Choose the best answer to this science question. Reply with only the letter of the correct choice.\n\n'+question.strip()+'\n'+'\n'.join(f'{a}. {text}' for a,text in zip(letters,choices['text'],strict=True))+'\nAnswer:'
        tasks.append((uid,prompt,(letters,letters[choices['label'].index(key)])))
    return tasks
def recall():
    # Fixed unrelated ledger rows. Token counts depend on model and chat template.
    tasks=[]
    for size in (32,128,384):
        for percent in (10,50,90):
            def code(i):
                b=hashlib.sha256(f'aperture-lookup-1:{size}:{percent}:{i}'.encode()).digest()
                return 100000+int.from_bytes(b[:8],'big')%900000
            values=[code(i) for i in range(size)]
            pos=round((size-1)*percent/100)
            assert values.count(values[pos])==1
            def label(i):return ''.join(string.ascii_uppercase[k] for k in (i//26,i%26))
            text='Each row maps one tag to one numeric value.\n'
            text+='\n'.join(f'{label(i)} = {value}'for i,value in enumerate(values))
            text+=f'\nRetrieve the value for tag {label(pos)}. Reply with only a JSON array containing that single number.'
            tasks.append((f'{size}/{percent}',text,[values[pos]]))
    return tasks
