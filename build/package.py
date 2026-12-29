"""Assemble the portable application folder and check that its private runtime starts."""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WORK = ROOT / ".work"
STOCK = WORK / "stock"
SHARED = ("cublas64_12.dll", "cublasLt64_12.dll", "cudart64_12.dll", "ggml-cuda.dll")
CRT = ("concrt140.dll", "msvcp140.dll", "msvcp140_1.dll", "msvcp140_2.dll", "msvcp140_atomic_wait.dll",
       "msvcp140_codecvt_ids.dll", "vcruntime140.dll", "vcruntime140_1.dll", "vcruntime140_threads.dll")
VARIANTS = ("stock", "decoder", "predictor", "stream", "stream-plus", "edit", "prism")
NOTICE = """Aperture
THIRD-PARTY NOTICES

The project's CC BY-SA 4.0 license applies only to original Aperture work.
Bundled software keeps its own license. No model weights are included.

llama.cpp and ggml b13145, with modifications by Aperture: MIT
Python 3.13.12: Python Software Foundation License
NumPy 2.3.5: BSD and included component licenses
pypdf 6.12.0: BSD
.NET 10 and Windows Desktop: MIT and third-party licenses
LLVM OpenMP: Apache 2.0 with LLVM exceptions
Microsoft Visual C++ runtime: Microsoft redistributable terms
NVIDIA CUDA 12.4 runtime libraries: proprietary, for use only as part of this application
https://docs.nvidia.com/cuda/archive/12.4.1/eula/index.html
"""


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def add_runtime(out):
    runtime = out / "runtime"
    for archive in [WORK / "deps/python.zip", *sorted((WORK / "deps").glob("*.whl"))]:
        with zipfile.ZipFile(archive) as source:
            for name in source.namelist():
                if "/tests/" not in name and not name.endswith((".pyi", ".cat")):
                    source.extract(name, runtime)
    (runtime / "python313._pth").write_text("python313.zip\n.\n../engine.pyz\nimport site\n", encoding="ascii")
    return runtime


def add_decoders(assets):
    pins = json.loads((ROOT / "build/stock.json").read_text(encoding="utf-8"))
    shared = assets / "shared"
    shared.mkdir(parents=True)
    for name in SHARED:
        shutil.copyfile(STOCK / name, shared / name)
    for variant in VARIANTS:
        folder = assets / variant
        folder.mkdir()
        for name in (*pins, *CRT):
            if name not in SHARED:
                shutil.copyfile(STOCK / name, folder / name)
        if variant != "stock":
            for library in (WORK / "native" / variant).glob("*.dll"):
                shutil.copyfile(library, folder / library.name)


def add_engine(out, assets):
    """Pin the libraries built in this run so the worker can reject mismatched files."""
    decoders = {name: digest(assets / name / "llama.dll")
                for name in ("stock", "decoder", "predictor", "stream", "stream-plus")}
    if len(set(decoders.values())) != len(decoders):
        raise SystemExit("Two decoder variants are identical. Remove .work/native and rebuild.")

    def pins(variant, *names):
        return {name: digest(assets / variant / name) for name in names}

    edit = pins("edit", "llama-server-impl.dll", "llama.dll", "llama-server.exe")
    prism = pins("prism", "llama.dll", "llama-server-impl.dll", "llama-common.dll", "llama-server.exe")
    with zipfile.ZipFile(out / "engine.pyz", "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("decoder_hashes.py", f"DIGESTS = {decoders!r}\n")
        archive.writestr("edit_hashes.py", f"EDIT_HASHES = {edit!r}\n")
        archive.writestr("prism_hashes.py", f"HASHES = {prism!r}\n")
        for path in sorted((ROOT / "src/engine").glob("*.py")):
            compile(path.read_bytes(), path.name, "exec")
            archive.write(path, "__main__.py" if path.name == "native.py" else path.name)


def add_notices(out, runtime):
    packages = WORK / "packages"
    licenses = [ROOT / "src/decoder/LICENSE-llama.cpp", STOCK / "LICENSE-LLVM-OpenMP", runtime / "LICENSE.txt",
                *sorted(p for p in runtime.glob("*.dist-info/**/LICEN*") if p.is_file()),
                ROOT / "src/benchmarks/GSM8K-LICENSE.txt"]
    for package in ("microsoft.netcore.app.runtime.win-x64", "microsoft.windowsdesktop.app.runtime.win-x64"):
        found = [p for p in sorted((packages / package).glob("*/*"))
                 if p.name.upper().startswith(("LICENSE", "THIRD-PARTY"))]
        if not found:
            raise SystemExit(f"Missing license files for {package}")
        licenses += found
    sections = [NOTICE, *(f"{p.name}\n\n{p.read_text(encoding='utf-8-sig')}" for p in licenses)]
    (out / "THIRD-PARTY-NOTICES.txt").write_text(f"\n\n{'-' * 40}\n\n".join(sections), encoding="utf-8")
    shutil.copyfile(ROOT / "LICENSE", out / "LICENSE.txt")


def check_startup(out, assets):
    """Launch the worker with empty state. No model or GPU is needed."""
    with tempfile.TemporaryDirectory(dir=WORK) as folder:
        env = {k: v for k, v in os.environ.items()
               if not k.startswith(("APERTURE_", "LLAMA_", "GGML_", "PYTHON"))}
        env.update(PATH=f"{assets / 'shared'};{os.environ['SystemRoot']}\\System32",
                   APERTURE_NATIVE_DIR=folder, APERTURE_SOFTSPACE_STATE=str(Path(folder) / "state"),
                   APERTURE_ASSETS=str(assets), APERTURE_DECODER_EXE=str(assets / "stock/llama-server.exe"))
        worker = subprocess.run([out / "runtime/python.exe", "-IB", "-X", "utf8", "-u", out / "engine.pyz"],
                                input='{"op":"quit"}\n', cwd=folder, env=env, capture_output=True,
                                timeout=60, encoding="utf-8")
        if worker.returncode:
            raise SystemExit("Worker failed to start:\n" + worker.stderr[-2000:])
        if not any(json.loads(line)["type"] == "config" for line in worker.stdout.splitlines()):
            raise SystemExit("Worker did not report its configuration.")
        for variant in VARIANTS:
            subprocess.run([assets / variant / "llama-server.exe", "--version"], cwd=folder, env=env,
                           capture_output=True, timeout=60, check=True)


def main(destination):
    out = Path(destination).resolve()
    if out.exists():
        raise SystemExit(f"{destination} already exists. Choose a new destination or remove it first.")
    assets = out / "Aperture-assets"
    runtime = add_runtime(out)
    add_decoders(assets)
    shutil.copytree(ROOT / "src/benchmarks", assets / "benchmarks")
    add_engine(out, assets)
    shutil.copyfile(WORK / "app/Aperture.exe", out / "Aperture.exe")
    add_notices(out, runtime)
    check_startup(out, assets)
    print("Ready:", destination)


if __name__ == "__main__":
    main(sys.argv[1])
