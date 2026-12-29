"""Desktop worker. Parent communicates via stdin/stdout. Inference uses a Windows AF_UNIX socket."""
import ctypes
import gguf
import harness_studio as studio
import planner
import queue
import hashlib
import http.client
import json
import os
import re
from pathlib import Path
import socket
import struct
import subprocess
import sys
import threading
import time
import uuid

sys.stdin.reconfigure(encoding="utf-8")
sys.stdout.reconfigure(encoding="utf-8")
from harness_engine import TurnEngine
from harness_decoder import Decoder
from prompt_store import PromptStore
from harness_store import Settings, SessionStore, WorkspaceNotes
from harness_tools import ToolRunner, find_download
from aperture_softspace_cpu import CPUCavity
from aperture_softspace_server import (StructuredMemoryStore, MemoryFacade, STATE_DIR, DOWNLOADS_DIR,
                                  SETTINGS_FILE, SESSIONS_DB, NOTES_DIR)

base = Path(os.environ["APERTURE_NATIVE_DIR"])
server = Path(os.environ["APERTURE_DECODER_EXE"])
address = Path(os.environ.get("APERTURE_NATIVE_SOCKET",base / (uuid.uuid4().hex[:12] + ".sock")))
folder_file = STATE_DIR / "models-folder.txt"
model_root = STATE_DIR.parent / "Models"
model_root.mkdir(exist_ok=True)
if folder_file.is_file():
    chosen=Path(folder_file.read_text(encoding="utf8"))
    if chosen.is_absolute() and chosen.is_dir():
        model_root=chosen
model = model_root / "Inkling-2-Mini-NVFP4.gguf"
profiles = {
    "Standard": (model, "thinkingmachines/Inkling-2-Mini", 65536, 7, 99, ["--reasoning-effort", "none"]),
    "Sprint": (model, "thinkingmachines/Inkling-2-Mini", 65536, 6, 99,
               ["--reasoning-effort","none","-ot",r"^blk\.19\.ffn_(up|down|gate|gate_up)_(ch|)exps=CPU",
                "--moe-cache-mib","256","--moe-cache-cpu-share","0.95"]),
    "Rewrite": (model, "thinkingmachines/Inkling-2-Mini", 65536, 6, 99,
                ["--reasoning-effort","none","-ot",r"^blk\.18\.ffn_(up|down|gate|gate_up)_(ch|)exps=CPU",
                 "--spec-type","ngram-mod","--spec-ngram-mod-n-match","16",
                 "--spec-ngram-mod-n-min","8","--spec-ngram-mod-n-max","16"]),
    "Fast": (model, "thinkingmachines/Inkling-2-Mini", 65536, 6, 99, ["--reasoning-effort", "none", "-ub", "128"]),
    "Balanced": (model, "thinkingmachines/Inkling-2-Mini", 65536, 6, 99,
                 ["--reasoning-effort","none","-ot",r"^blk\.18\.ffn_(up|down|gate|gate_up)_(ch|)exps=CPU"]),
    "Qwen4": (model_root / "Qwen4-35B-A3B-abliterated-BF16.gguf",
              "orcarouter/Qwen4-35B-A3B-abliterated", 8192, 35, 99, ["--reasoning", "off"]),
    "Qwen3.8": (model_root / "Qwen3.8-27B-Uncensored-IQ4_XS.gguf", "Qwen3.8-27B", 8192, 0, 40, []),
    "Qwen3-VL": (model_root / "Qwen3-VL-8B-Caption-V4.Q6_K.gguf",
                 "Qwen3-VL-8B-Caption", 32768, 0, 99, []),
}
profiles["Echo"] = (*profiles["Sprint"][:5], [*profiles["Sprint"][5],
                    "--spec-type","ngram-mod","--spec-ngram-mod-n-match","16",
                    "--spec-ngram-mod-n-min","8","--spec-ngram-mod-n-max","16"])
# Keep the original KV settings for both Qwen3-VL profiles.
profiles["Qwen3-VL Echo"] = (*profiles["Qwen3-VL"][:5],
    [*profiles["Qwen3-VL"][5],"--spec-type","ngram-mod","--spec-ngram-mod-n-match","16",
     "--spec-ngram-mod-n-min","8","--spec-ngram-mod-n-max","16"])
assets = Path(os.environ.get("APERTURE_ASSETS", str(base)))
research = assets / "decoder" / "llama-server.exe"
if research.is_file():
    profiles["Expert"] = (*profiles["Standard"][:5], ["--reasoning-effort","none",
                          "--moe-cache-mib","512","--moe-cache-cpu-share","0.95"])
    profiles["Qwen4 Demand"] = profiles["Qwen4"]
machine = studio.device()
pc = planner.detect(bool(machine))
predictor = assets / "predictor" / "llama-server.exe"
stream = assets / "stream" / "llama-server.exe"
stream_plus = assets / "stream-plus" / "llama-server.exe"
for key,runtime in (("Qwen4 Stream",stream),("Qwen4 Stream+",stream_plus)):
    if not runtime.is_file() or not runtime.with_name("llama.dll").is_file():
        continue
    profiles[key] = (*profiles["Qwen4"][:3],40,99,
        [*profiles["Qwen4"][5],"--moe-cache-mib","8192","--moe-cache-cpu-share","0.95"])
policies = {"Forecast": "deltaram", "Qwen4 Forecast": "pages"}

def forecast_policy():
    if active not in policies:
        return ""
    if settings.get().get("forecast_prefetch", False):
        return policies[active]
    return "delta" if active == "Forecast" else "shadow"

if predictor.is_file():
    profiles["Forecast"] = profiles["Sprint"]
    profiles["Qwen4 Forecast"] = (*profiles["Qwen4"][:3],40,99,
        [*profiles["Qwen4"][5],"--moe-cache-mib","8192","--moe-cache-cpu-share","0.95"])
profiles["Qwen3.8 Fast"] = (*profiles["Qwen3.8"][:4],99,["-ub","128"])

profiles["Qwen3.8 MTP"] = (*profiles["Qwen3.8 Fast"][:5],
    [*profiles["Qwen3.8 Fast"][5],"--spec-type","draft-mtp","--spec-draft-n-max","4"])

edit_server = assets / "edit" / "llama-server.exe"
if edit_server.is_file() and edit_server.with_name("llama-server-impl.dll").is_file():
    profiles["Qwen3.8 Edit"] = (*profiles["Qwen3.8 Fast"][:5],
        [*profiles["Qwen3.8 Fast"][5], "-b","1024","--checkpoint-min-step","512","--ctx-checkpoints","8"])

    profiles["Qwen3.8 Focus"] = profiles["Qwen3.8 Edit"]

def decoder_path(name):
    if name in ("Qwen3.8 Edit","Qwen3.8 Focus","Custom Edit"):
        return edit_server
    if name == "Qwen4 Stream+":
        return stream_plus
    if name in ("Qwen4 Stream","Custom Stream"):
        return stream
    if name in policies:
        return predictor
    return research if name in ("Expert","Qwen4 Demand") else server

draft = model_root / "inkling-dspark-q8.gguf"
def draft_profile():
    return (model, profiles["Standard"][1], 65536, 6, 99,
        ["--reasoning-effort","none","-ot",r"^blk\.(18|19)\.ffn_(up|down|gate|gate_up)_(ch|)exps=CPU",
         "-md",str(draft),"--spec-type","draft-dspark","--spec-draft-n-max","2"])
if draft.is_file():
    profiles["DSpark"]=draft_profile()
settings = Settings(SETTINGS_FILE)
custom_file = STATE_DIR / "desktop-custom.txt"
custom_model, custom_options = None, []
def is_custom(name):
    return name.split(" ")[0] == "Custom"
def drop_custom():
    global custom_model, custom_options
    custom_model, custom_options = None, []
    for name in [name for name in profiles if is_custom(name)]:
        del profiles[name]
def custom_profile(path):
    p = Path(path)
    if not p.is_absolute() or str(p).startswith("\\\\") or p.suffix.lower() != ".gguf" or not p.is_file():
        raise ValueError("Select a local GGUF model file.")
    global custom_model, custom_options
    info = gguf.read(p)
    runtimes = [name for name,exe in (("stream",stream),("edit",edit_server)) if exe.is_file()]
    rows = planner.options(info, pc, runtimes, settings.get()["context_override"])
    drop_custom()
    custom_model, custom_options = info, rows
    for row in rows:
        profiles[row.key] = (p, p.stem, row.context, 0, None, list(row.args))
if custom_file.is_file() and Path(custom_file.read_text(encoding="utf8")).parent==model_root:
    try:
        custom_profile(custom_file.read_text(encoding="utf-8"))
    except (OSError,ValueError):
        pass
load_info = {}
write_lock = threading.Lock()
stop = threading.Event()
loading = threading.Event()
process = None
route_pipe = None
in_turn = threading.Event()
tuning = threading.Event()
cancel_tune = threading.Event()
bench_stop=threading.Event()
benchmarking=threading.Event()
current = None
current_custom = None
capture="Ambient"
capture_layer=-1
capture_head=0
score_lane="reference"
stride_enabled=False
flow="off"
time_fence=False
verify_scores=False
def attention_ready():
    """The analysis decoder records ordinary attention. It covers 128 layers and heads."""
    m = custom_model
    return bool(m and machine and 0<m.heads<=128 and m.layers<=128 and "." not in m.arch
                and not m.arch.startswith(("mamba","rwkv","jamba","falcon-h1","bert","t5")))

def has_experts():
    return bool(custom_model and custom_model.experts) if is_custom(active) else not active.startswith("Qwen3")

def supports_after():
    if is_custom(active):
        return active in ("Custom","Custom Cache","Custom Echo") and attention_ready()
    return active in ("Standard","Fast","Sprint","Echo","Qwen3.8","Qwen3.8 Fast")

def compatible():
    if is_custom(active):
        return attention_ready()
    return active in ("Standard","Fast","Sprint","Echo","Balanced","Qwen3.8","Qwen3.8 Fast","Qwen3.8 Focus","Qwen3.8 Edit","Qwen3-VL","Qwen3-VL Echo")
ready = False
def available():
    return [k for k,v in profiles.items() if v[0].is_file() and (machine or is_custom(k))]
def choose_default():
    global active
    if not available():
        for path in sorted(model_root.glob("*.gguf")):
            if path.name.lower().startswith(("mmproj","inkling-dspark")): continue
            try:
                custom_profile(path)
                active = planner.recommended(custom_options)
                return
            except (ValueError,OSError):
                continue
    active = next(iter(available()), "Standard")
choose_default()
fault = ""
profile_file = STATE_DIR / "desktop-profile.txt"
if profile_file.exists():
    pref = profile_file.read_text().strip()
    if pref in available():
        active = pref


def emit(event):
    with write_lock:
        print(json.dumps(event, ensure_ascii=True, allow_nan=False, separators=(",", ":")), flush=True)


class LocalConnection(http.client.HTTPConnection):
    def connect(self):
        # CPython's Windows build omits the AF_UNIX constant. Winsock supports it.
        path = os.fsencode(address)
        if len(path) > 107:
            raise OSError("The local socket path is too long")
        sock = socket.socket(1, socket.SOCK_STREAM, 0)
        ws = ctypes.WinDLL("ws2_32", use_last_error=True)
        addr = struct.pack("H108s", 1, path)
        if ws.connect(ctypes.c_size_t(sock.fileno()), addr, len(addr)):
            err = ctypes.get_last_error()
            sock.close()
            raise OSError(err, "Cannot connect to local decoder")
        sock.settimeout(self.timeout)
        self.sock = sock


class LocalDecoder(Decoder):
    def connection(self, timeout):
        return LocalConnection("localhost", timeout=timeout)


class Field:
    def __init__(self):
        self.lock = threading.RLock()
        self.core = CPUCavity()
        self.work = queue.Queue(maxsize=1)
        threading.Thread(target=self.consume,daemon=True).start()
        self.replace_overlays([(m["hilbert_idx"], m["delta_f32"], m["vessel_id"]) for m in reversed(mem.list_active(1024))])

    def replace_overlays(self, overlays):
        with self.lock:
            self.core.overlays.clear()
            for values in overlays:
                self.core.add_overlay(*values)

    def add_overlay(self, *values):
        with self.lock:
            self.core.add_overlay(*values)

    def pulse(self, seed, gain):
        if settings.get().get("pause_visualization_while_generating") and generating.is_set():
            return
        try:
            self.work.put_nowait((seed,gain))
        except queue.Full:
            pass

    def consume(self):
        while not stop.is_set():
            seed,gain = self.work.get()
            self.render(seed,gain)

    def render(self, seed, gain):
        with self.lock:
            h0, h1 = struct.unpack("<II", hashlib.sha256(seed.encode()).digest()[:8])
            frame = self.core.step(h0, h1, gain=gain)
        emit({"type": "field", "frame": frame})


sessions = SessionStore(SESSIONS_DB)
notes = WorkspaceNotes(NOTES_DIR, settings)
mem = StructuredMemoryStore()
field = Field()
memory = MemoryFacade(mem, field)
last_forgotten = None


def search(q):
    return ([{"memory": m["subject"] + ": " + m["content"][:300]} for m in mem.search(q, 5)] +
            [{"past_chat": h["title"], "role": h["role"], "text": h["snippet"]} for h in sessions.search(q, 5)])


prompts_dir = STATE_DIR / "prompts"
tools = ToolRunner(settings, notes, search, DOWNLOADS_DIR)
decoder = LocalDecoder("localhost", 0, 3600)
prompts = PromptStore(prompts_dir, decoder, lambda: settings.get()["save_prompts"])
generating = threading.Event()
engine = TurnEngine(decoder, sessions, settings, notes, memory, tools, lambda: profiles[active][1],
                    field.pulse, generating)


def status():
    emit(dict(type="model", state="ready" if ready else "error" if fault else "loading",
              profile=active, model=profiles[active][1].split("/")[-1], context=profiles[active][2],
              info=load_info, capture=capture, compatible=compatible(), supports_after=supports_after(), layer=capture_layer, head=capture_head, error=fault, pid=process.pid if process else 0))


def unload():
    global process, ready, route_pipe
    if ready and process and process.poll() is None and not in_turn.is_set():
        prompts.save()
    prompts.detach()
    ready = False
    decoder.snapshot=None
    if process and process.poll() is None:
        process.terminate()
        process.wait(timeout=10)
    process = None
    if route_pipe:
        route_pipe.close()
        route_pipe = None
    # DeleteFileW supports Windows AF_UNIX reparse points even when pathlib
    # cannot resolve them as files.
    ctypes.WinDLL("kernel32").DeleteFileW(str(address))


def tuning_path():
    path, alias, ctx, cpu, gpu, extra = profiles[active]
    binary = decoder_path(active)
    parameters = (ctx,cpu,gpu,extra,pc)
    if active in policies:
        parameters += (forecast_policy(),)
    key = studio.fingerprint(path,binary,active,parameters,machine,[draft] if active=="DSpark" else [binary.with_name("llama-server-impl.dll")] if binary==edit_server else [])
    return STATE_DIR / "calibration" / (key + ".json")

def saved_tune():
    try:
        row=json.loads(tuning_path().read_text(encoding="utf8"))
        if machine and row.get("winner") in studio.CANDIDATES and row.get("key")==tuning_path().stem:
            return row
    except (ValueError,OSError,AttributeError):
        pass
    return {}

def store_tune(row):
    target=tuning_path()
    target.parent.mkdir(exist_ok=True,parents=True)
    temp=target.with_suffix(".tmp")
    temp.write_text(json.dumps(dict(row,key=target.stem),indent=2),encoding="utf8")
    temp.replace(target)

def launch_model(candidate=None, fitted=False):
    global ready, process, fault, load_info, route_pipe, current, current_custom
    started = time.perf_counter()
    try:
        path, alias, ctx, cpu, gpu, extra = profiles[active]
        if not path.is_file():
            raise FileNotFoundError(f"Missing weights at {path}")
        binary = decoder_path(active)
        analysis = capture in ("Live","Microscope")
        deferred = capture=="Replay"
        ambient_relay=capture=="Ambient" and score_lane=="relay" and supports_after()
        if analysis or deferred or ambient_relay:
            if not compatible():raise ValueError("Select an analysis-compatible model.")
            binary=assets/"prism"/"llama-server.exe"
            from prism_hashes import HASHES
            for name,expected in HASHES.items():
                with binary.with_name(name).open("rb") as f:
                    if hashlib.file_digest(f,"sha256").hexdigest()!=expected:raise ValueError("Analysis runtime mismatch")
        if analysis:
            ctx=4096
            if is_custom(active):
                cpu,gpu,fixed=0,None,list(planner.FIT)
            else:
                cpu,gpu=(9,99) if alias=="thinkingmachines/Inkling-2-Mini" else (0,40 if active.startswith("Qwen3.8") else 99)
                fixed=[]
            extra=[*fixed,"-ub","128","--no-context-shift","--cache-ram","0","--swa-full"]
            if cpu:extra+=["--reasoning-effort","none"]

        lab = binary in (predictor, research, stream, stream_plus)
        # No experimental instrumentation, workers or read hints inherited from a lab shell.
        env = {k:v for k,v in os.environ.items() if not k.startswith(("APQ_", "LLAMA_ARG_", "GGML_BACKEND_PATH"))}
        shared = assets / "shared"
        env["PATH"] = str(shared) + os.pathsep + os.environ["SystemRoot"] + r"\System32"
        if machine:
            env["GGML_BACKEND_PATH"] = str(shared / "ggml-cuda.dll")
        for key in ("APERTURE_POLICY","APERTURE_LIVE","APERTURE_SHARE_EXPERTS","APERTURE_DEMAND_MAP",
                    "APERTURE_NO_PIN","APERTURE_CACHE_METRICS","LLAMA_MOE_CACHE_DIRECT_IO"):
            env.pop(key,None)
        for key in ("APERTURE_EDIT_CHECKPOINTS","APERTURE_ADAPTIVE","APERTURE_COVERAGE","APERTURE_FAST_SCORES"):
            env.pop(key, None)
        for key in ("APERTURE_FLOW","APERTURE_FLOW_STATS","APERTURE_STRIDE","APERTURE_STRIDE_TRACE","APERTURE_PRISM","APERTURE_LAYER","APERTURE_HEAD","APERTURE_PRISM_ROUTES","APERTURE_AFTER","APERTURE_OBSERVE","APERTURE_FENCE","APERTURE_SCORE_LANE","APERTURE_VERIFY_SCORES"):env.pop(key,None)
        if analysis:
            if capture=="Microscope" and has_experts() and settings.get().get("record_routes",True):
                env["APERTURE_PRISM_ROUTES"]="1"
            env.update(APERTURE_PRISM=capture,APERTURE_LAYER=str(capture_layer),APERTURE_HEAD=str(capture_head))
        if ambient_relay:
            env["APERTURE_SCORE_LANE"]="relay"
            if verify_scores:env["APERTURE_VERIFY_SCORES"]="1"
        if deferred:
            env["APERTURE_AFTER"]="1"
            if flow!="off" and machine and active in ("Sprint","Echo"):env["APERTURE_FLOW"]=flow
            if stride_enabled and active=="Echo":env["APERTURE_STRIDE"]="1"
            if score_lane in ("serial","split","pipeline","relay"):
                env["APERTURE_SCORE_LANE"]=score_lane
                if verify_scores:env["APERTURE_VERIFY_SCORES"]="1"
            if "--moe-cache-mib" in extra and settings.get().get("record_routes",True):
                env["APERTURE_OBSERVE"]="1"
                if time_fence:env["APERTURE_FENCE"]="1"
        if binary == edit_server:
            from edit_hashes import EDIT_HASHES
            for filename in ("llama-server-impl.dll","llama.dll","llama-server.exe"):
                with binary.with_name(filename).open("rb") as f:
                    if hashlib.file_digest(f,"sha256").hexdigest()!=EDIT_HASHES[filename]:
                        raise ValueError("Edit runtime mismatch. Select Fast or restore the Lab build.")
            env["APERTURE_EDIT_CHECKPOINTS"]="1"
            if active == "Qwen3.8 Focus":
                env.update(APERTURE_ADAPTIVE="1", APERTURE_COVERAGE="1")
        if not binary.is_file():
            raise FileNotFoundError(f"Missing runtime at {binary}")
        if lab:
            with binary.with_name("llama.dll").open("rb") as dll:
                from decoder_hashes import DIGESTS
                expected = DIGESTS[binary.parent.name]
                if hashlib.file_digest(dll,"sha256").hexdigest() != expected:
                    raise ValueError("Unrecognized Lab library. Switch to the reference profile.")
            if binary in (stream, stream_plus):
                # Direct aligned reads only during first fill. Leave the hot path on mapped weights.
                env.update(APERTURE_DEMAND_MAP="1",APERTURE_NO_PIN="1",LLAMA_MOE_CACHE_DIRECT_IO="1",
                           APQ_FILL_DIRECT="1",APERTURE_CACHE_METRICS="1")
                if binary == stream_plus:
                    env.update(APQ_MODE="sieve",APQ_THREADS="4")
            elif active in policies:
                env.update(APERTURE_POLICY=forecast_policy(),APERTURE_CACHE_METRICS="1")
                if active == "Qwen4 Forecast":
                    env.update(APERTURE_DEMAND_MAP="1",APERTURE_NO_PIN="1",LLAMA_MOE_CACHE_DIRECT_IO="0")
            elif active == "Expert":
                env.update(APERTURE_SHARE_EXPERTS="1", APERTURE_CACHE_METRICS="1")
            else:
                env.update(APERTURE_DEMAND_MAP="1")
        if active == "DSpark":
            with draft.open("rb") as f:
                if hashlib.file_digest(f, "sha256").hexdigest() != "3da00cf7c31bbe5662b3c0d373ecf782d74d32ef43990acc158ce60c2add72e0":
                    raise ValueError("Unexpected draft weights. Restore the verified Q8 file.")
        with path.open("rb") as f:
            if f.read(4)!=b"GGUF" or path.stat().st_size<1024:
                raise ValueError("Invalid model header")
        saved = saved_tune()
        mode = "Reference" if analysis else candidate or (saved["winner"] if saved.get("apply") else "Reference")
        placement = []
        if fitted and is_custom(active):
            extra = planner.without(extra,"-ctk","-ctv")
        if gpu is not None:
            target = planner.Machine(pc.threads,pc.ram) if fitted else pc
            placement, extra = planner.preset(target,cpu,gpu,extra)
        if not machine:
            placement = ["-ngl","0"]
            extra = planner.without(extra,"--fit","--fit-target")
        args = [str(binary), "-m", str(path), "--alias", alias, "--host", str(address), "--no-ui",
                "-c", str(ctx), "-np", "1", *placement, "-fa", "off" if analysis or not machine else "auto" if is_custom(active) else "on",
                "-t", str(pc.threads), "--no-warmup", "--jinja", *extra]
        if not analysis and active in ("Standard","Fast"):
            args += ["--spec-type", "ngram-mod"]
        if not analysis and active in ("Standard","Fast","Balanced","DSpark","Expert","Sprint","Rewrite","Echo","Forecast"):
            args += ["-ctk", "q8_0", "-ctv", "q8_0"]
        args = studio.tune_args(args,mode)
        reusable = capture=="Ambient"
        if reusable:
            prompts_dir.mkdir(parents=True,exist_ok=True)
            # Relative, because the decoder opens part of the file with the ANSI code page.
            args += ["--slot-save-path", os.path.relpath(prompts_dir,base)]
        unload()
        load_info = {}
        fault = ""
        if not tuning.is_set():
            status()
        env.pop("LLAMA_MOE_CACHE_TRACE",None)
        if "--moe-cache-mib" in args and settings.get().get("record_routes",True):
            try:
                route_pipe = studio.RouteCapture(base)
                env["LLAMA_MOE_CACHE_TRACE"]=route_pipe.name
                if active in policies:
                    env["APERTURE_LIVE"]="1"
            except OSError:
                route_pipe = None
        with (base / "decoder.log").open("w") as log:
            process = subprocess.Popen(args, cwd=base, env=env, stdin=subprocess.DEVNULL,
                                       stdout=log, stderr=log, creationflags=subprocess.CREATE_NO_WINDOW)
        deadline = time.monotonic() + 600
        while not stop.wait(.25):
            if process.poll() is not None:
                raise RuntimeError(f"Decoder exited. See {base / 'decoder.log'}")
            if time.monotonic() > deadline:
                raise RuntimeError("Model loading timed out")
            if decoder.health()["ok"]:
                decoder._props = None
                decoder._tok_cache.clear()
                decoder._tokenize_ok = None
                actual = decoder.props()
                file_info = path.stat()
                fingerprint = ("measured-v2", str(path), file_info.st_size, file_info.st_mtime_ns,
                               binary.stat().st_mtime_ns, actual.get("build_info"))
                decoder.count_identity = hashlib.sha256(repr(fingerprint).encode()).hexdigest()[:24]
                if reusable:
                    # State files only load into the same weights, runtime and cache layout.
                    layout = [args[args.index(flag)+1] for flag in ("-ctk","-ctv","-fa") if flag in args]
                    prompts.attach(decoder.count_identity,binary.parent.name,layout,
                                   size=custom_model.cache_bytes if is_custom(active) else None)
                decoder.profile = active
                decoder.prism=analysis
                decoder.deferred=deferred
                decoder.snapshot=None
                decoder.replay=None
                load_info = dict(capture=capture,flow=env.get("APERTURE_FLOW","off"),stride="APERTURE_STRIDE" in env,scores=env.get("APERTURE_SCORE_LANE","reference"),fence="APERTURE_FENCE" in env,calibration=saved, tune_mode=mode, routes=bool(route_pipe), forecast=env.get("APERTURE_POLICY","") if route_pipe else "", size_gib=round(file_info.st_size / 2**30, 2), file=path.name,
                                 load_s=round(time.perf_counter()-started,2), context=actual.get("n_ctx") or ctx,
                                 draft=args[args.index("--spec-type")+1] if "--spec-type" in args else "off",
                                 engine=("Aperture Lab · " if lab else "")+str(actual.get("build_info") or "llama.cpp")[:100])
                if not tuning.is_set():
                    if is_custom(active):
                        custom_file.write_text(str(path), encoding="utf8")
                        current_custom = path
                    profile_file.write_text(active)
                    current = active
                ready = True
                return
        raise InterruptedError("Closing")
    except Exception:
        if not ready:
            unload()
            # A measured placement can fail when other apps hold GPU memory, and some models
            # cannot use compact context memory. Retry once without either.
            retry = "-ctk" in profiles[active][5] if is_custom(active) else profiles[active][4] is not None and pc.reference
            if machine and retry and not fitted and not stop.is_set() and not tuning.is_set() and capture not in ("Live","Microscope"):
                return launch_model(candidate,fitted=True)
        raise

def load():
    global active, fault, capture
    try:
        launch_model()
    except Exception as exc:
        fault = str(exc)
        # Failures before unload leave the previous decoder running.
        capture=load_info.get("capture","Ambient") if ready else "Ambient"
        if current_custom:
            custom_profile(current_custom)
        elif is_custom(active) and current:
            drop_custom()
        if current and not stop.is_set():
            active = current
            warning = fault
            try:
                if not ready:
                    launch_model("Reference")
                fault=""
                emit(dict(type="notice",text=warning+" · Kept "+current))
            except Exception as retry:
                fault=str(retry)
        config()
    finally:
        loading.clear()
        status()

def calibrate():
    old=load_info.get("tune_mode","Reference")
    rows=[]
    result={}
    prompts.enter(None)
    try:
        starting_key=tuning_path().stem
        variants = []
        for name in studio.CANDIDATES:
            if not studio.permitted(name,active,profiles[active][-1],profiles[active][3],machine):
                continue
            variants.append(name)
        for name in variants:
            if cancel_tune.is_set() or stop.is_set():
                raise InterruptedError("Calibration cancelled")
            emit(dict(type="calibrating",name=name,rows=rows))
            try:
                if not ready or load_info.get("tune_mode")!=name:
                    launch_model(name)
                rows.append(dict(name=name,**studio.benchmark(decoder,cancel_tune)))
            except InterruptedError:
                raise
            except Exception as exc:
                if name=="Reference":
                    raise
                rows.append(dict(name=name,error=str(exc)))
        if cancel_tune.is_set() or stop.is_set():
            raise InterruptedError("Calibration cancelled")
        winner=studio.choose(rows)
        if tuning_path().stem!=starting_key:
            raise ValueError("Checkpoint or runtime changed during calibration")
        result=dict(winner=winner,rows=rows,apply=False,profile=active,measured=int(time.time()))
        if machine:
            store_tune(result)
        old="Reference"
        emit(dict(type="notice",text="Calibration complete · "+winner))
    except Exception as exc:
        emit(dict(type="notice",text=str(exc)))
    finally:
        global fault
        if not stop.is_set():
            emit(dict(type="calibrating",name="Restoring model",rows=rows))
            try:
                if not ready or load_info.get("tune_mode")!=old:
                    launch_model(old)
                load_info["calibration"]=saved_tune() if machine else result
            except Exception as exc:
                fault=str(exc)
        tuning.clear()
        loading.clear()
        status()

def monitor_routes():
    last=owner=reader=None
    while not stop.wait(.12):
        pipe=route_pipe
        if owner is not pipe:
            owner=pipe
            reader=studio.ForecastWindow() if pipe and active in policies else None
        if reader and ready and not tuning.is_set():
            sample=reader.read(base/"decoder.log")
            if sample and owner is route_pipe:
                emit(sample)
        if pipe and pipe.latest and last is not pipe.latest and not tuning.is_set():
            last=pipe.latest
            emit(last)

def startup():
    if active not in available():
        emit(dict(type="empty"))
        return
    loading.set()
    threading.Thread(target=load, daemon=True).start()


def monitor():
    global ready, fault
    while not stop.wait(2):
        if ready and process and process.poll() is not None and not loading.is_set():
            ready = False
            fault = "Decoder stopped. Select a model to reload."
            status()
        prompts.idle()
        if not generating.is_set() or not settings.get()["pause_visualization_while_generating"]:
            field.pulse(str(time.monotonic_ns()), .25)


def history(q=""):
    if q:
        rows = sessions.search(q, 100)
        seen = set()
        result = []
        for row in rows:
            sid = row["session_id"]
            if sid not in seen:
                seen.add(sid)
                result.append(dict(id=sid, title=row["title"], snippet=row["snippet"]))
    else:
        result = [dict(id=s["id"], title=s["title"], updated=s["updated_utc"]) for s in sessions.list(limit=1000)]
    emit(dict(type="history", rows=result, query=q))


def config():
    schemas = tools.schemas()
    emit(dict(type="config", settings=settings.get(), tools=tools.enabled_tools(),
              custom=profiles["Custom"][0].stem if "Custom" in profiles else "",
              custom_options=[dict(key=row.key,title=row.title,detail=row.detail,recommended=row.key==planner.recommended(custom_options))
                              for row in custom_options],
              schema_chars=len(json.dumps(schemas)) if schemas else 0,
              models=available(), model_folder=str(model_root)))


def expert_snapshot():
    # At most one read per turn, outside the token stream. Counters are cumulative samples.
    try:
        with (base/"decoder.log").open("rb") as f:
            f.seek(max(0, f.seek(0,2)-65536))
            lines = f.read().splitlines()
        for line in reversed(lines):
            if b"APERTURE cache lookups=" in line and b"large_misses=" in line:
                return {k.decode():int(v) for k,v in re.findall(rb"(\w+)=(\d+)",line)}
    except OSError:
        pass
    return {}

marker=STATE_DIR/"incomplete-turn.txt"

def interrupted():
    if marker.is_file():
        try:
            sid=marker.read_text(encoding='utf8')
            chat=sessions.get(sid,with_messages=False)
            emit(dict(type="interrupted",sid=sid,title=chat["title"]))
        except (OSError,KeyError,ValueError):pass

def turn(req):
    chat=req.get("sid")
    def relay(event):
        nonlocal chat
        if event.get("type")=="session":
            chat=event["session"]["id"]
            try:
                pending=marker.with_suffix(".tmp")
                pending.write_text(event["session"]["id"],encoding='utf8')
                pending.replace(marker)
            except OSError:pass
        emit(event)
    try:
        restored=prompts.enter(chat)
        if restored:
            emit(dict(type="status",text=f"Restored {restored:,} processed tokens from disk"))
        result=engine.run_turn(chat, req["text"], relay, remember=req.get("remember", False),
                        attachments=req.get("attachments"))
        prompts.leave(chat,result["stats"],result["totals"])
    except Exception as exc:
        prompts.displaced()
        emit(dict(type="error", error=str(exc)))
    finally:
        try:marker.unlink(missing_ok=True)
        except OSError:pass
        if active in ("Expert","Qwen4 Stream","Qwen4 Stream+","Custom Stream") or active in policies:
            emit(dict(type="cache", sample=expert_snapshot()))
        history()
        in_turn.clear()
        emit(dict(type="idle"))


def fork_turn(req):
    dest=None
    prompts.displaced()
    try:
        from prism import continue_reply
        dest=continue_reply(decoder.replay,decoder,sessions,req,engine,settings,emit)
    except Exception as exc:
        if not engine.stop_requested.is_set():emit(dict(type="error",error=str(exc)))
    finally:
        in_turn.clear()
        emit(dict(type="idle"))
        if dest:
            emit(dict(type="chat",chat=sessions.get(dest)))
            history()
        else:emit(dict(type="notice",text="Branch cancelled. Original retained."))

def inspect_later(req):
    try:
        snap=getattr(decoder,"snapshot",None)
        if not snap:raise ValueError("No complete turn is available for replay.")
        result=snap.request(decoder,req,settings.get().get('record_routes',True) and has_experts())
        emit(result)
    except Exception as exc:
        emit(dict(type="reconstruction",sid=req.get("sid"),mid=req.get("mid"),error=str(exc)))
    finally:
        in_turn.clear()
        emit(dict(type="replay_idle"))

def measure_profile(req):
    from relay import run,Invalid
    def update(result):
        # Only the last row is needed for intermediate progress.
        if result.get('state') in ('warming','running'):
            emit(dict(type='bench_progress',receipt=dict(result,rows=result['rows'][-1:])))
    final=dict(state='failed',complete=False,problem='Unable to start benchmark.')
    try:
        prompts.enter(None)
        path,alias,*_=profiles[active]
        info=path.stat()
        digest=hashlib.sha256()
        with path.open("rb") as file:
            for start in (0,info.st_size//2,max(0,info.st_size-1048576)):
                file.seek(start)
                digest.update(file.read(1048576))
        hardware=machine.splitlines()[0].split(',') if machine else []
        gpu=hardware[0].strip() if len(hardware)==4 else 'Unavailable'
        driver=hardware[2].strip() if len(hardware)==4 else ''
        meta=dict(version="1.4.2",flow=load_info.get("flow","off"),stride=bool(load_info.get("stride")),profile=active,capture=capture,scorer=load_info.get('scores','reference'),
            draft=load_info.get('draft'),tune=load_info.get('tune_mode'),context=load_info.get('context'),
            gpu=gpu,driver=driver,model_bytes=info.st_size,model_sample=digest.hexdigest(),
            routes=bool(load_info.get("routes")),engine=load_info.get("engine",""))
        final=run(decoder,alias,assets/'benchmarks',req,meta,bench_stop,update)
    except Invalid as err:final['problem']=str(err)
    except Exception:pass
    finally:
        decoder.snapshot=None
        decoder.replay=None
        benchmarking.clear()
        in_turn.clear()
        if is_custom(active):final['model']='Local GGUF'
        emit(dict(type='bench_done',receipt=final))

def command(req):
    global capture,capture_layer,capture_head,score_lane,time_fence,verify_scores,stride_enabled,flow
    global active, last_forgotten, model_root, draft, model, current, current_custom, fault
    op, sid = req["op"], req.get("sid")
    if op=="benchmark":
        if benchmarking.is_set():return
        if not ready or in_turn.is_set() or loading.is_set() or generating.is_set() or not (supports_after() or (is_custom(active) and capture=='Ambient')) or capture not in ('Ambient','Replay') or load_info.get('fence'):
            emit(dict(type="bench_done",receipt=dict(complete=False,state='failed',problem='Choose an idle compatible Ambient or Replay profile without extra waits.')))
            return
        bench_stop.clear()
        in_turn.set()
        benchmarking.set()
        decoder.snapshot=decoder.replay=None
        threading.Thread(target=measure_profile,args=(req,),daemon=True).start()
        return
    if op=="cancel_benchmark" or (op=="stop" and benchmarking.is_set()):
        if benchmarking.is_set():
            bench_stop.set()
            decoder.abort()
        return
    if benchmarking.is_set() and op not in ("history","trace","open","lab_list","compare","memory"):
        emit(dict(type="notice",text="Finish or cancel the benchmark first."))
        return
    if op in ("turn","fork") and (load_info.get("stride") or load_info.get("flow") in ("window","decay","hybrid")):
        emit(dict(type="error",error="This experiment is restricted to benchmarks. Restore the standard policy in Lens or select Ambient to chat."))
        emit(dict(type="idle"))
        return
    if op=="budget":
        from observatory import budget
        snap=getattr(decoder,'snapshot',None)
        if not snap or (snap.sid,snap.mid)!=(sid,req["mid"]):raise ValueError("This snapshot expired.")
        emit(dict(type="budget",sid=sid,mid=req["mid"],rows=budget(snap.dispatch)))
        return
    if op=="lab_list":
        from observatory import catalog
        emit(dict(type="lab_rows",rows=catalog(sessions)))
        return
    if op=="compare":
        from observatory import comparison
        emit(comparison(sessions,req.get("a"),req.get("b")))
        return
    if op=="cancel_tune":
        cancel_tune.set()
        return
    if (in_turn.is_set() or loading.is_set()) and op in ("folder","custom","load","tune","apply_tune","branch","delete"):
        raise ValueError("Wait for the current operation to finish")
    if op=="reconstruct":
        if not ready or capture!="Replay" or loading.is_set() or in_turn.is_set():
            emit(dict(type="reconstruction",sid=sid,mid=req.get("mid"),error="Finish the active operation first."))
            emit(dict(type="replay_idle"))
            return
        in_turn.set()
        threading.Thread(target=inspect_later,args=(req,),daemon=True).start()
        return
    if op=="fork":
        if not ready or in_turn.is_set() or loading.is_set() or not getattr(decoder,"replay",None):
            emit(dict(type="error",error="No active recording to continue."))
            emit(dict(type="idle"))
            return
        engine.stop_requested.clear()
        in_turn.set()
        threading.Thread(target=fork_turn,args=(req,),daemon=True).start()
        return
    if op=="capture":
        if loading.is_set() or in_turn.is_set():raise ValueError("Finish the current operation first.")
        if req["mode"]=="Replay" and not supports_after():raise ValueError("Choose a compatible replay preset.")
        if req["mode"] not in ("Ambient","Live","Microscope","Replay") or (req["mode"]!="Ambient" and not compatible()):
            raise ValueError("This model or preset does not support attention capture.")
        lane=req.get("scores","reference")
        if lane not in ("reference","serial","split","pipeline","relay"):raise ValueError("Unknown score strategy.")
        from flow import select
        flow=select(req,active,bool(machine))
        stride_enabled=active=="Echo" and req["mode"]=="Replay" and req.get("stride") is True
        capture=req["mode"]
        score_lane=lane if capture=="Replay" or capture=="Ambient" and supports_after() and lane=="relay" else "reference"
        verify_scores=req.get("verify_scores") is True
        time_fence=capture=="Replay" and req.get("fence") is True
        capture_layer=max(-1,min(127,int(req.get("layer",-1))))
        capture_head=max(0,min(127,int(req.get("head",0))))
        startup()
        return
    if op in ("tune","apply_tune") and capture!="Ambient":
        raise ValueError("Switch to Ambient before calibration.")
    if op=="tune" and ready:
        loading.set()
        tuning.set()
        cancel_tune.clear()
        threading.Thread(target=calibrate,daemon=True).start()
    elif op=="apply_tune" and ready:
        saved=saved_tune()
        if not saved:
            raise ValueError("Calibration has expired")
        saved["apply"]=bool(req["apply"])
        store_tune(saved)
        startup()
    elif op == "turn":
        if not ready or loading.is_set() or in_turn.is_set() or generating.is_set():
            emit(dict(type="error", error="Decoder is not ready"))
            emit(dict(type="idle"))
        else:
            in_turn.set()
            threading.Thread(target=turn, args=(req,), daemon=True).start()
    elif op=="steer":
        text=req.get("text","")
        if not in_turn.is_set() or not engine.steer(text):
            emit(dict(type="unapplied",text=text))
        else:emit(dict(type="notice",text="Guidance queued for the next tool round."))
    elif op == "stop":
        engine.stop()
    elif op=="rollback" and not in_turn.is_set():
        try:tools.rollback(req["key"],req["paths"])
        finally:emit(dict(type="checkpoint",**tools.checkpoint()))
        emit(dict(type="undo_done"))
    elif op == "decision":
        engine.decide(req["id"], req["allow"])
    elif op in ("folder","custom") and not generating.is_set() and not loading.is_set():
        path=Path(req["path"])
        root=path.parent if op=="custom" else path
        if not root.is_absolute() or str(root).startswith("\\\\") or not root.is_dir():
            raise ValueError("Select a local folder.")
        if op=="custom":
            custom_profile(path)
        folder_file.write_text(str(root),encoding="utf8")
        capture="Ambient"
        stride_enabled=False
        flow="off"
        score_lane="reference"
        verify_scores=False
        if root != model_root or op=="folder":
            unload()
            current=current_custom=None
            fault=""
            model_root=root
            model=root / model.name
            draft=root / draft.name
            drop_custom()
            profiles.pop("DSpark",None)
            for key,row in list(profiles.items()):
                profiles[key]=(root / row[0].name,*row[1:])
            if draft.is_file():
                profiles["DSpark"] = draft_profile()
        if op=="custom":
            custom_profile(path)
            active = planner.recommended(custom_options)
        else:
            custom_file.unlink(missing_ok=True)
            choose_default()
        config()
        startup()
    elif op == "load" and not generating.is_set() and not loading.is_set():
        if req["profile"] not in available():
            raise ValueError("Unknown profile")
        capture="Ambient"
        stride_enabled=False
        flow="off"
        score_lane="reference"
        verify_scores=False
        active = req["profile"]
        startup()
    elif op == "history":
        history(req.get("query",""))
    elif op == "open":
        emit(dict(type="chat", chat=sessions.get(sid)))
    elif op == "rename":
        sessions.rename(sid, req["title"])
        history()
    elif op == "delete":
        decoder.replay=None
        snapshot=getattr(decoder,"snapshot",None)
        if snapshot and snapshot.sid==sid:
            decoder.snapshot=None
            try:snapshot.forget(decoder)
            except Exception:pass
        sessions.delete(sid)
        prompts.forget(sid)
        history()
        emit(dict(type="deleted", sid=sid))
    elif op == "trace":
        rep=getattr(decoder,"replay",None)
        from observatory import trace_signals
        trace=sessions.token_trace(sid,req["mid"])
        trace["signals"]=trace_signals(trace.get("records",[]))
        emit(dict(type="trace",trace=trace,mid=req["mid"],sid=sid,
                  replay=bool(rep and rep.matches(sid,req["mid"],decoder))))
    elif op == "settings":
        if in_turn.is_set() and any(k in req["values"] for k in ("workspace","tools_mode","tool_groups")):
            raise ValueError("Wait for the current turn before changing permissions.")
        previous,size=(settings.get()[key] for key in ("workspace","context_override"))
        resized=req["values"].get("context_override",size)!=size and bool(custom_options)
        if resized and (in_turn.is_set() or loading.is_set() or generating.is_set()):
            raise ValueError("Wait for the current work to finish before changing the context size.")
        settings.update(req["values"])
        if resized:
            custom_profile(custom_model.path)
            if active not in profiles:
                active=planner.recommended(custom_options)
            if is_custom(active) and capture not in ("Live","Microscope"):
                startup()
        if not settings.get()["save_prompts"]:
            prompts.clear()
        if settings.get()["workspace"]!=previous:
            tools.forget_checkpoint()
            emit(dict(type="undo_done",reset=True))
        config()
    elif op == "memory":
        emit(dict(type="memory", brief=notes.brief(), project=notes.project_key(), workspace=settings.get().get("workspace"),
                  can_restore=last_forgotten is not None, rows=mem.search(req.get("query",""), 1024),
                  user="\n\n".join(notes.entries("user")), memory="\n\n".join(notes.entries("memory"))))
    elif op == "brief":
        notes.brief(req["text"], req["key"])
        emit(dict(type="notice", text="Project brief saved for new chats"))
    elif op == "note":
        notes.replace_all(req["target"],req["text"])
        emit(dict(type="notice",text="Saved for new chats"))
    elif op == "forget":
        memory.forget(req["id"])
        last_forgotten = req["id"]
        command({"op":"memory"})
    elif op == "undo_forget" and last_forgotten is not None:
        memory.restore(last_forgotten)
        last_forgotten = None
        command({"op":"memory"})
    elif op == "save":
        memory.add("semantic", req["text"][:50], req["text"])
        command({"op":"memory"})
    elif op=="library_backup":
        if in_turn.is_set() or loading.is_set():raise ValueError("Finish the current operation first.")
        from library_backup import write_library
        count=write_library(sessions,req["file"])
        emit(dict(type="notice",text=f"Verified backup of {count} chats."))
    elif op == "export":
        kind = req["format"]
        if kind == "txt":
            data = sessions.transcript(sid)
        elif kind == "md":
            data = sessions.export_markdown(sid)
        elif kind == "memory":
            data = json.dumps(dict(format="aperture.memory.v1", user=notes.entries("user"),
                notes=notes.entries("memory"), project=notes.brief(), active=[r for r in mem.export() if r["active"]]),indent=2)
        else:
            data = json.dumps(sessions.export_json(sid),indent=2)
        emit(dict(type="export", data=data, format=kind))
    elif op == "branch" and not generating.is_set():
        source = sessions.export_json(sid)
        row = sessions.import_json(source)
        sessions.rename(row["id"], "Branch · " + source["session"]["title"][:100])
        history()
        emit(dict(type="chat",chat=sessions.get(row["id"])))
    elif op == "import":
        row = sessions.import_json(req["data"])
        history()
        emit(dict(type="chat",chat=sessions.get(row["id"])))
    elif op == "file":
        path = find_download(DOWNLOADS_DIR, req["id"])
        if not path:
            raise ValueError("The file is no longer available")
        emit(dict(type="download", path=str(path)))


if __name__ == "__main__":
    config()
    history()
    interrupted()
    startup()
    threading.Thread(target=monitor, daemon=True).start()
    threading.Thread(target=monitor_routes,daemon=True).start()
    try:
        for line in sys.stdin:
            try:
                req = json.loads(line)
                if req["op"] == "quit":
                    break
                command(req)
            except Exception as exc:
                emit(dict(type="error", error=str(exc)))
    finally:
        stop.set()
        bench_stop.set()
        decoder.abort()
        engine.stop()
        cancel_tune.set()
        unload()



