"""Export local sessions as individual JSON backups. Never reconstruct paths from titles."""
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from zipfile import ZIP_DEFLATED,ZipFile

def write_library(store,target):
    path=Path(target)
    if not path.is_absolute() or str(path).startswith('\\\\') or path.suffix.lower()!='.zip':
        raise ValueError('Choose a local ZIP file.')
    if path.exists():raise FileExistsError('Choose a new file name to keep the existing backup.')
    temporary=None
    try:
        with NamedTemporaryFile(dir=path.parent,suffix='.partial',delete=False) as scratch:
            temporary=Path(scratch.name)
            with ZipFile(scratch,'w',compression=ZIP_DEFLATED,compresslevel=3) as archive,store.lock:
                ids=[r[0] for r in store.conn.execute("SELECT id FROM sessions ORDER BY created_utc,id")]
                if not ids:raise ValueError('There are no chats in this library.')
                entries=[]
                for index,sid in enumerate(ids,1):
                    doc=store.export_json(sid)
                    name=f'chats/{index:06d}.json'
                    archive.writestr(name,json.dumps(doc,ensure_ascii=False,allow_nan=False).encode('utf8'))
                    item=doc['session']
                    entries.append(dict(file=name,title=item['title'],archived=bool(item.get('archived')),
                                        messages=len(item['messages'])))
                archive.writestr('manifest.json',json.dumps(dict(format='aperture.library.v1',chats=entries),
                                                           ensure_ascii=False,indent=2).encode('utf8'))
            scratch.flush()
            os.fsync(scratch.fileno())
        with ZipFile(temporary) as archive:
            if archive.testzip() is not None:raise ValueError('Could not verify the ZIP file.')
        # Windows rename fails on an existing destination. Use an exclusive link on POSIX.
        if os.name=='nt':
            temporary.rename(path)
            temporary=None
        else:os.link(temporary,path)
        return len(entries)
    finally:
        if temporary is not None:temporary.unlink(missing_ok=True)
