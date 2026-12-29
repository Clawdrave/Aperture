"""Choose decoder settings from the model file and this PC.

llama.cpp measures the final layer placement itself (--fit). This module decides
what it cannot: context size, threads, cache budgets and which decoders apply.
"""
from collections import Counter
from dataclasses import dataclass
import ctypes
import os
import struct
import subprocess

GIB = 1024 ** 3
MIB = 1024 ** 2
HEADROOM = GIB                       # left free on the GPU for the desktop and other apps
FIT = ("--fit", "on", "--fit-target", str(HEADROOM // MIB))
CONTEXTS = (65536, 32768, 16384, 8192, 4096, 2048)
ORDINARY = 32768                     # beyond this, only models whose context is cheap go further by default
CHEAP = 1 / 6                        # share of the memory pool
COMPACT = ("-ctk", "q8_0", "-ctv", "q8_0")   # half the context memory, which leaves the GPU more room for experts
LOOKUP = ("--spec-type", "ngram-mod", "--spec-ngram-mod-n-match", "16",
          "--spec-ngram-mod-n-min", "8", "--spec-ngram-mod-n-max", "16")
# The hand-placed presets were measured on one 16 GB card.
REFERENCE_GPU = (15 * GIB, 17 * GIB)


@dataclass(frozen=True)
class Machine:
    threads: int
    ram: int
    gpus: tuple = ()        # total bytes per NVIDIA GPU

    @property
    def vram(self):
        return sum(max(0, total - HEADROOM) for total in self.gpus)

    @property
    def reference(self):
        return len(self.gpus) == 1 and REFERENCE_GPU[0] <= self.gpus[0] < REFERENCE_GPU[1]


def performance_cores():
    """Physical cores of the fastest class. Hyperthreads and efficiency cores slow decoding down."""
    fallback = max(1, (os.cpu_count() or 2) // 2)
    try:
        query = ctypes.WinDLL("kernel32", use_last_error=True).GetLogicalProcessorInformationEx
        size = ctypes.c_ulong()
        query(0, None, ctypes.byref(size))
        data = ctypes.create_string_buffer(size.value)
        if not query(0, data, ctypes.byref(size)):
            return fallback
        classes, at = Counter(), 0
        while at < size.value:
            _, length = struct.unpack_from("<II", data, at)
            classes[data.raw[at + 9]] += 1
            at += length
        fastest = classes[max(classes)]
        return fastest if fastest >= 4 else sum(classes.values())
    except (OSError, AttributeError, ValueError, struct.error):
        return fallback


def memory():
    class Status(ctypes.Structure):
        _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong),
                    *((name, ctypes.c_ulonglong) for name in "total free pages freepages space freespace extra".split())]
    status = Status(length=ctypes.sizeof(Status))
    ctypes.WinDLL("kernel32").GlobalMemoryStatusEx(ctypes.byref(status))
    return status.total


def gpus():
    try:
        rows = subprocess.check_output(["nvidia-smi", "--query-gpu=memory.total", "--format=csv,noheader,nounits"],
                                       creationflags=subprocess.CREATE_NO_WINDOW, timeout=4).decode().split()
        return tuple(int(row) * MIB for row in rows)
    except (OSError, ValueError, subprocess.SubprocessError):
        return ()


def detect(use_gpu=True):
    return Machine(performance_cores(), memory(), gpus() if use_gpu else ())


def context(model, machine, wanted=0):
    """The size the user asked for, or the largest standard one that costs little or leaves the weights on the GPU."""
    limit = model.context or CONTEXTS[-3]
    if wanted:
        return min(limit, max(CONTEXTS[-1], wanted))
    choices = [n for n in CONTEXTS if n <= limit] or [limit]
    pool = machine.vram or machine.ram // 2
    for n in choices:
        cost = model.cache_bytes(n)
        cheap = cost <= pool * CHEAP and (machine.vram or n <= ORDINARY)
        if cheap or n <= ORDINARY and model.size + cost <= pool * 0.92:
            return n
    return next((n for n in choices if n <= 8192), choices[-1])


def cache_mib(model, share, pool):
    """Enough slots for four rounds of experts, or a share of the GPU when that is larger."""
    need = 4 * max(1, model.experts_used) * model.one_expert
    size = min(max(256 * MIB, need, int(pool * share)), pool // 2)
    return max(64, -(-size // (64 * MIB)) * 64)


@dataclass(frozen=True)
class Option:
    key: str
    title: str
    detail: str
    context: int
    args: tuple
    runtime: str = "stock"


def options(model, machine, runtimes=(), wanted=0):
    """Applicable ways to run this model. The first is the reference, `recommended` picks the default."""
    n = context(model, machine, wanted)
    size = f"{n // 1024}K context"
    gpu = bool(machine.vram)
    fits = model.size + model.cache_bytes(n) <= machine.vram * 0.92
    base = FIT if gpu else ()
    rows = [Option("Custom", "Auto", ("full GPU" if fits else "GPU + CPU" if gpu else "CPU") + "  ·  " + size, n, base)]
    offloaded = gpu and not fits and model.expert_layers > 0 and 0 < model.experts <= 65536
    cached = base
    if offloaded:
        cached = (*base, "--moe-cache-mib", str(cache_mib(model, 0, machine.vram)),
                  "--moe-cache-cpu-share", "0.95", *COMPACT)
        rows.append(Option("Custom Cache", "Expert cache", "keeps busy experts on the GPU", n, cached))
        if model.size - machine.vram > machine.ram * 0.6 and "stream" in runtimes:
            budget = str(cache_mib(model, 0.5, machine.vram))
            rows.append(Option("Custom Stream", "Stream", "reads experts directly from the SSD", n,
                               (*base, "--moe-cache-mib", budget, "--moe-cache-cpu-share", "0.95", *COMPACT), "stream"))
    rows.append(Option("Custom Echo", "Echo", "faster when replies repeat the prompt", n, (*cached, *LOOKUP)))
    if model.partial_state and "edit" in runtimes:
        rows.append(Option("Custom Edit", "Edit", "faster rereads of edited prompts", n,
                           (*cached, "-b", "1024", "--checkpoint-min-step", "512", "--ctx-checkpoints", "8"), "edit"))
    return rows


def recommended(rows):
    keys = [row.key for row in rows]
    return next(key for key in ("Custom Stream", "Custom Cache", "Custom") if key in keys)


def preset(machine, cpu_layers, gpu_layers, extra):
    """Keep measured placements on the card they were measured on. Fit them everywhere else."""
    if machine.reference:
        return ["-ngl", str(gpu_layers), "--n-cpu-moe", str(cpu_layers)], list(extra)
    return list(FIT), without(extra, "-ot")


def without(args, *flags):
    """Drop flags that take one value."""
    out, skip = [], False
    for arg in args:
        if skip:
            skip = False
        elif arg in flags:
            skip = True
        else:
            out.append(arg)
    return out
