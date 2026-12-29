#!/usr/bin/env python3
"""Portable NumPy CPU implementation of the Metal cavity step/stdio protocol.

This is cavity telemetry, not a neural-network decoder. Integer ARX operations
wrap at 32 bits; coordinates and arithmetic use FP32. Transcendental functions
can differ from Metal, so cross-device bitwise FP32 equivalence is not claimed.
"""
from __future__ import annotations

import argparse
import json
import math
import platform
import sys
import time

import numpy as np

U32 = np.uint32
F32 = np.float32
MASK = 0xFFFFFFFF
MAX_OVERLAYS = 1024
HARMONICS = np.array([1, 3, 5, 7, 9, 11, 13, 11, 9, 7, 5, 3], dtype=np.float32)


def rotr(x, n):
    return (x >> U32(n)) | (x << U32(32 - n))


def arx_forward(x0, x1, x2, x3):
    with np.errstate(over="ignore"):
        x0 = x0 + x1
        x3 = rotr(x3 ^ x0, 16)
        x2 = x2 + x3
        x1 = rotr(x1 ^ x2, 12)
        x0 = x0 + x1 + U32(0x9E3779B9)
        x3 = rotr(x3 ^ x0, 8)
        x2 = x2 + x3 + U32(0x85EBCA6B)
        x1 = rotr(x1 ^ x2, 7)
    return x0, x1, x2, x3


def arx_inverse(x0, x1, x2, x3):
    with np.errstate(over="ignore"):
        x1 = rotr(x1, 25) ^ x2
        x2 = x2 - x3 - U32(0x85EBCA6B)
        x3 = rotr(x3, 24) ^ x0
        x0 = x0 - x1 - U32(0x9E3779B9)
        x1 = rotr(x1, 20) ^ x2
        x2 = x2 - x3
        x3 = rotr(x3, 16) ^ x0
        x0 = x0 - x1
    return x0, x1, x2, x3


class CPUCavity:
    def __init__(self, cavities=262144):
        if not 1 <= cavities <= 4194304:
            raise ValueError("cavities must be between 1 and 4194304")
        self.gid = np.arange(cavities, dtype=np.uint32)
        self.vessel = self.gid % U32(12)
        t = self.gid.astype(np.float32) * F32(0.000173205)
        self.state = np.empty((cavities, 4), dtype=np.float32)
        self.state[:, 0] = np.sin(t * F32(1.6180339887498948))
        self.state[:, 1] = np.cos(t * F32(3.14159265))
        self.state[:, 2] = np.sin(t * F32(2) + self.vessel.astype(np.float32) * F32(0.52359877))
        self.state[:, 3] = np.fmod(self.vessel.astype(np.float32) * F32(0.52359877), F32(6.2831853))
        self.overlays = []
        self.tick = 0

    def ready(self):
        return {"ready": True, "backend": "cpu", "device": f"CPU ({platform.machine()})",
                "precision": "fp32", "cavities": len(self.state), "state_bytes": self.state.nbytes,
                "telemetry_scope": "cavity simulation; not model inference or model expert routing"}

    def add_overlay(self, cid, delta, vid):
        if not math.isfinite(delta) or abs(delta) > 1:
            raise ValueError("overlay delta must be finite and between -1 and 1")
        if len(self.overlays) >= MAX_OVERLAYS:
            raise ValueError("overlay capacity reached (1024)")
        self.overlays.append((cid % len(self.state), F32(delta), vid % 12))
        return {"overlay_added": True, "overlays_active": len(self.overlays)}

    def pop_overlay(self):
        if self.overlays:
            self.overlays.pop()
        # Overlays are applied to a temporary projection, never to base state.
        return {"overlay_popped": True, "overlays_active": len(self.overlays), "restore_abs_err": 0.0}

    def step(self, h0=0x12345678, h1=0x9ABCDEF0, experts=384, gain=1.0, rms=0.0):
        if not all(math.isfinite(x) and abs(x) <= 100 for x in (gain, rms)):
            raise ValueError("drive gain and voice RMS must be finite with magnitude <= 100")
        if not 6 <= experts <= MASK:
            raise ValueError("experts must be between 6 and 4294967295")
        start = time.perf_counter()
        self.tick = (self.tick + 1) & MASK
        h0, h1 = h0 & MASK, h1 & MASK
        bits = self.state.view(np.uint32)
        initial = (bits[:, 0] ^ U32(h0) ^ self.gid,
                   bits[:, 1] ^ U32(h1) ^ U32(self.tick),
                   bits[:, 2] ^ (self.vessel * U32(0x9E3779B9)),
                   bits[:, 3] ^ U32((h0 + self.tick * 0x85EBCA6B) & MASK))
        forward = arx_forward(*initial)
        u = forward[0].view(np.int32).astype(np.float32) * F32(2.3283064e-10)
        v = forward[1].view(np.int32).astype(np.float32) * F32(2.3283064e-10)
        delta = np.zeros(len(self.state), dtype=np.float32)
        for cid, value, _ in self.overlays:
            delta[cid] += value
        effective = u + delta
        overlay_error = np.abs((effective - delta) - u)
        even = F32(0.5) * (effective + v)
        odd = F32(0.5) * (effective - v)
        ee, eo = even * even, odd * odd
        phase = np.fmod(self.state[:, 3] + F32(0.06283185) * HARMONICS[self.vessel] *
                        (F32(1) + F32(0.35) * F32(gain) + F32(0.5) * F32(rms)), F32(6.2831853))
        phase[phase < 0] += F32(6.2831853)
        restored = arx_inverse(*forward)
        bit_error = np.zeros(len(self.state), dtype=bool)
        for before, after in zip(initial, restored):
            bit_error |= before != after
        errors = int(np.count_nonzero(bit_error | (overlay_error > F32(1e-6))))
        self.state[:, 3] = phase
        n = min(len(self.state), 12288)
        vessels = self.vessel[:n]

        def fixed(values, scale, cap):
            return np.clip(values[:n] * F32(scale), F32(0), F32(cap)).astype(np.uint32)

        ve = np.bincount(vessels, weights=fixed(ee + eo, 10000, 50000), minlength=12).astype(np.uint64)
        vp = np.bincount(vessels, weights=fixed(phase, 1000, 6283), minlength=12).astype(np.uint64)
        even_sum = int(fixed(ee, 10000, 50000).sum(dtype=np.uint64))
        odd_sum = int(fixed(eo, 10000, 50000).sum(dtype=np.uint64))
        total = max(1, even_sum + odd_sum)
        seed = (h0 ^ (h1 * 2654435761) ^ (self.tick * 0x9E3779B9) ^ int(ve[self.tick % 12])) & MASK
        active = []
        for _ in range(6):
            seed ^= (seed << 13) & MASK
            seed ^= seed >> 17
            seed ^= (seed << 5) & MASK
            active.append(seed % experts)
        # Match upstream's fixed 1024-samples-per-vessel normalization.
        frame = self.ready()
        frame.pop("ready")
        frame.update(tick=self.tick, gpu_ms=None, wall_ms=(time.perf_counter() - start) * 1000,
                     uncompute_errors=errors, arx_uncompute_errors=int(np.count_nonzero(bit_error)),
                     overlay_max_abs_err=float(overlay_error.max()), overlays_active=len(self.overlays),
                     even_parity_pct=100 * even_sum / total, odd_parity_pct=100 * odd_sum / total,
                     engram_hilbert_slot=(seed ^ int(ve[0]) ^ int(vp[5])) & 4095,
                     active_experts=active, vessel_energy=(ve / 10240000).tolist(),
                     vessel_phase=(vp / 1024000).tolist())
        return frame


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cavities", type=int, default=262144)
    parser.add_argument("--oneshot", action="store_true")
    args = parser.parse_args()
    cavity = CPUCavity(args.cavities)

    def emit(value):
        print(json.dumps(value, allow_nan=False), flush=True)

    if args.oneshot:
        emit(cavity.step(0x41A2B3C4, 0x9E3779B9))
        return
    emit(cavity.ready())
    for line in sys.stdin:
        parts = line.split()
        if not parts:
            continue
        if parts == ["quit"]:
            break
        try:
            if parts[0] == "step" and len(parts) == 6:
                emit(cavity.step(int(parts[1]), int(parts[2]), int(parts[3]), float(parts[4]), float(parts[5])))
            elif parts[0] == "overlay_add" and len(parts) == 4:
                emit(cavity.add_overlay(int(parts[1]), float(parts[2]), int(parts[3])))
            elif parts == ["overlay_pop"]:
                emit(cavity.pop_overlay())
            else:
                raise ValueError("unknown command or incorrect argument count")
        except (ValueError, OverflowError) as exc:
            emit({"error": str(exc)})


if __name__ == "__main__":
    main()
