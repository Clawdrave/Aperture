"""Local-only calibration and bounded router telemetry for Aperture Studio."""
import ctypes
import hashlib
import json
import math
import os
import platform
import statistics
import struct
import subprocess
import threading
import time
import uuid
from collections import Counter, deque
from planner import performance_cores

class ForecastWindow:
    """Tail only complete paired predictions. Bound the pending line and history."""
    def __init__(self):
        self.offset = 0
        self.pending = b""
        self.rows = deque(maxlen=32)

    def feed(self, data):
        lines = (self.pending + data).split(b"\n")
        self.pending = lines.pop()[-1024:]
        updated = False
        for line in lines:
            _, marker, payload = line.partition(b"APERTURE_FRAME ")
            if not marker or len(payload) > 600:
                continue
            try:
                fields = dict(x.split(b"=", 1) for x in payload.split())
                row = {k:int(fields[k.encode()]) for k in
                       "step layer width proposed correct scheduled useful hinted errors".split()}
                if min(row.values()) < 0 or row["layer"] >= 128 or not 1 <= row["width"] <= 256:
                    continue
                if row["correct"] > row["proposed"] or row["useful"] > row["scheduled"]:
                    continue
                if self.rows and row["step"] <= self.rows[-1]["step"]:
                    continue
                guesses = [int(x) for x in fields[b"guess"].split(b",")]
                row["actual"] = [int(x) for x in fields[b"actual"].split(b",")]
                row["guess"] = [x for x in guesses if x != -1]
                if len(guesses)!=2 or len(row["actual"])!=8:
                    continue
                if any(x < 0 or x >= row["width"] for x in row["guess"]+row["actual"]):
                    continue
            except (KeyError,ValueError):
                continue
            self.rows.append(row)
            updated = True
        if updated:
            return dict(type="forecast", rows=list(self.rows))

    def read(self, path):
        try:
            with path.open("rb") as f:
                if f.seek(0,2) < self.offset:
                    self.__init__()
                f.seek(self.offset)
                data = f.read(131072)
                self.offset = f.tell()
        except OSError:
            return
        if data:
            return self.feed(data)


class RouteWindow:
    """Incremental little-endian MCT1. Keep the latest 128 dispatches only."""
    def __init__(self):
        self.buffer = bytearray()
        self.records = deque(maxlen=128)
        self.layers = {}
        self.count = 0

    def feed(self, chunk):
        self.buffer.extend(chunk)
        buf = self.buffer
        if not self.layers:
            if len(buf) < 16:
                return
            tag, n, k, groups = struct.unpack_from("<4sIII", buf)
            if tag != b"MCT1" or not (0 < groups <= 1024 and 0 < n <= 4096):
                raise ValueError("Unknown route trace")
            pos, layers = 16, {}
            for _ in range(groups):
                if pos+12 > len(buf):
                    return
                _, experts, length = struct.unpack_from("<III",buf,pos)
                if length>n or experts>65536:
                    raise ValueError("Bad layer count")
                pos += 12
                if pos+4*length+44 > len(buf):
                    return
                for layer in struct.unpack_from(f"<{length}I",buf,pos):
                    layers[layer] = experts
                pos += 4*length+40
                tensors, = struct.unpack_from("<I",buf,pos)
                if tensors>256:
                    raise ValueError("Bad tensor count")
                pos += 4+8*tensors
                if pos>len(buf):
                    return
            if not layers:
                raise ValueError("No routing layers")
            self.layers = layers
            del buf[:pos]
        pos = 0
        while pos+12 <= len(buf):
            layer, k, size = struct.unpack_from("<iii",buf,pos)
            if layer not in self.layers or size<1 or size>1048576 or k<1:
                raise ValueError("Invalid route")
            if len(buf)<pos+12+4*size:
                break
            ids = struct.unpack_from(f"<{size}i",buf,pos+12)
            self.records.append((layer,ids[-min(64,len(ids)):]))
            pos += 12+4*size
            self.count += 1
        del buf[:pos]

    def snapshot(self):
        rows = list(self.records)
        if not rows:
            return {}
        layer,ids = rows[-1]
        counts = Counter(i for l,v in rows if l==layer for i in v)
        return dict(type="routes", count=self.count, layer=layer, experts=self.layers[layer],
                    last=ids[-8:], hot=counts.most_common(8), window=len(rows),
                    history=[[l,list(v[-8:])] for l,v in rows[-12:]])

class RouteCapture:
    """Tail the runtime's buffered binary trace. Never read beyond the last complete record."""
    def __init__(self,base):
        self.path=base/("routes-"+uuid.uuid4().hex+".tmp")
        self.name=str(self.path)
        self.done=threading.Event()
        self.latest={}
        self.thread=threading.Thread(target=self.drain,daemon=True)
        self.thread.start()

    def drain(self):
        window=RouteWindow()
        offset=0
        while not self.done.wait(.10):
            try:
                with self.path.open("rb") as f:
                    if f.seek(0,2)<offset:
                        offset=0
                        window=RouteWindow()
                    f.seek(offset)
                    data=f.read(262144)
                    if not data:
                        continue
                    offset=f.tell()
                window.feed(data)
                self.latest=window.snapshot()
            except OSError:
                continue
            except (ValueError,struct.error):
                return

    def close(self):
        self.done.set()
        self.thread.join(1)
        try:
            self.path.unlink(missing_ok=True)
        except OSError:
            pass

def device():
    try:
        return subprocess.check_output(["nvidia-smi","--query-gpu=name,uuid,driver_version,memory.total",
                    "--format=csv,noheader"],creationflags=subprocess.CREATE_NO_WINDOW,timeout=4).decode().strip()
    except (OSError,subprocess.SubprocessError,AttributeError):
        return ""

def fingerprint(path,binary,profile,params,gpu,extra_files=()):
    files = [path,binary,*sorted(binary.parent.glob("*.dll")),*extra_files]
    stamps = [(str(f),f.stat().st_size,f.stat().st_mtime_ns) for f in files]
    key = ("studio-v4-placement",profile,params,stamps,platform.processor(),os.cpu_count(),gpu,platform.version())
    return hashlib.sha256(repr(key).encode()).hexdigest()

THREADS = performance_cores()
FEWER, MORE = max(1,THREADS*3//4), THREADS+max(1,THREADS//4)
CANDIDATES = {"Reference":(), f"{FEWER} threads":("-t",str(FEWER)), f"{MORE} threads":("-t",str(MORE)), "128 microbatch":("-ub","128")}
CANDIDATES.update({
    '64 microbatch':('-ub','64'), '256 microbatch':('-ub','256'),
    '512 batch':('-b','512'), 'Host misses':('--moe-cache-cpu-share','1.0'),
    '128 MiB cache':('--moe-cache-mib','128'), 'Double cache':('--moe-cache-mib','x2'), 'No draft':('--spec-type','none'),
    'One more CPU layer':('--n-cpu-moe','+1'),
})

def permitted(name,active,extra,cpu,device):
    if name.endswith(" threads"):return CANDIDATES[name][1]!=str(THREADS)
    if not device and name!="Reference":return False
    if name=="128 MiB cache":return active in ("Sprint","Echo") and "--moe-cache-mib" in extra
    if name=="Host misses":return active in ("Sprint","Echo","Custom Cache","Custom Echo") and "--moe-cache-mib" in extra
    if name=="Double cache":return active in ("Custom Cache","Custom Echo") and "--moe-cache-mib" in extra
    if name=="One more CPU layer":return active in ("Sprint","Echo","Standard","Fast") and cpu>0
    if name=="No draft":return active in ("Standard","Fast","Echo","Rewrite","Custom Echo")
    if name=="512 batch":return "-b" not in extra
    if name.endswith(" microbatch") and "-ub" in extra:
        return int(name.split()[0])!=int(extra[extra.index("-ub")+1])
    return True

def tune_args(args,name):
    args = list(args)
    flag = CANDIDATES[name]
    if flag:
        option,value = flag
        if name=="No draft":
            if option not in args:raise ValueError("Draft unavailable")
            for flag in ("--spec-type","--spec-ngram-mod-n-match","--spec-ngram-mod-n-min","--spec-ngram-mod-n-max"):
                if flag in args:
                    i=args.index(flag)
                    del args[i:i+2]
            return args
        if name=="Double cache":
            value=str(2*int(args[args.index(option)+1]))
        if name=="One more CPU layer":
            value=str(int(args[args.index(option)+1])+1)
        if option in args:
            args[args.index(option)+1] = value
        else:
            args.extend(flag)
    return args

def score_signature(decoder,cancel):
    # Untimed. Logprob requests can switch sampling paths. Keep those costs
    # separate from the ordinary decode measurements.
    prompts=("def is_even(n):\n    return", "\n".join(
        f"def convert_{i}(v): return v * {i} + {i+1}" for i in range(86)
    )+"\nOnly output the coefficient multiplying v in convert_71.")
    signatures=[]
    for text in prompts:
        if cancel.is_set():
            raise InterruptedError("Calibration cancelled")
        res=decoder._request("POST","/completion",dict(prompt=text,temperature=0,seed=42,
            n_predict=1,n_probs=5,return_tokens=True,cache_prompt=False),timeout=240)
        rows=res.get("completion_probabilities") or []
        if len(rows)!=1 or len(rows[0].get("top_logprobs") or [])!=5:
            raise ValueError("Decoder did not return five candidate scores")
        values=[]
        for item in [rows[0],*rows[0]["top_logprobs"]]:
            prob=item.get("logprob")
            if type(item.get("id")) is not int or type(prob) not in (int,float) or not math.isfinite(prob):
                raise ValueError("Incomplete token score")
            values.append((item["id"],prob))
        if res.get("tokens")!=[values[0][0]]:
            raise ValueError("Selected token does not match its score")
        signatures.append(values)
    return hashlib.sha256(json.dumps(signatures,allow_nan=False).encode()).hexdigest()

def benchmark(decoder,cancel):
    # Two independent raw completions with identical prompts/seeds for all configurations.
    samples=[]
    for repeat in range(3):
        if cancel.is_set():
            raise InterruptedError("Calibration cancelled")
        prompt=("def double(n):\n    return n * 2\n" if not repeat else
                "\n".join(f"def inc_{i}(x): return x + {i}" for i in range(24))+"\ndef inc_24(x):")
        start=time.perf_counter()
        result=decoder._request("POST","/completion",dict(prompt=prompt, temperature=0,seed=42,
            n_predict=32 if repeat else 4,ignore_eos=True,return_tokens=True,cache_prompt=False),timeout=240)
        seconds=time.perf_counter()-start
        tokens=result.get("tokens") or []
        if repeat:
            if len(tokens)!=32:
                raise ValueError("Runtime did not return 32 token IDs")
            samples.append(dict(seconds=round(seconds,5),hash=hashlib.sha256(json.dumps(tokens).encode()).hexdigest(),
                      tps=round(result["timings"]["predicted_per_second"],2)))
    return dict(samples=samples, score_hash=score_signature(decoder,cancel), seconds=round(statistics.median(s["seconds"] for s in samples),4),
                tps=round(statistics.median(s["tps"] for s in samples),2))

def choose(rows):
    base=rows[0]
    if base["name"]!="Reference" or "samples" not in base:
        raise ValueError("Reference failed")
    reference=base["samples"][0]["hash"]
    for row in rows:
        row["ids_match"]=len(row.get("samples",[]))==2 and all(s["hash"]==reference for s in row["samples"])
        row["scores_match"]=bool(base.get("score_hash")) and row.get("score_hash")==base["score_hash"]
        row["match"]=row["ids_match"] and row["scores_match"]
    if not base["match"]:
        return "Reference"
    cutoff=min(s["seconds"] for s in base["samples"])*0.97
    valid=[r for r in rows if r["match"] and max(s["seconds"] for s in r["samples"])<cutoff]
    return min(valid,key=lambda row:row["seconds"])["name"] if valid else "Reference"

