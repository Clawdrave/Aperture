"""Download the pinned build inputs and verify every SHA-256. No model weights are fetched."""
import hashlib
import json
import shutil
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEPS = ROOT / ".work/deps"
STOCK = ROOT / ".work/stock"
LLAMA_REVISION = "efa8709c5421c9c9303aeab8e3a30efa5534c118"
LLAMA_RELEASE = "https://github.com/ggml-org/llama.cpp/releases/download/b13145/"

ARCHIVES = {
    "source.zip": (
        "https://codeload.github.com/ggml-org/llama.cpp/zip/" + LLAMA_REVISION,
        "0b71927731ff0dc4d4d4f0e3815b962fec93997029e6d80e3fdb7eb4d70af2dd",
    ),
    "python.zip": (
        "https://www.python.org/ftp/python/3.13.12/python-3.13.12-embed-amd64.zip",
        "76f238f606250c87c6beac75dccd35ee99070a13490555936abb6cb64ecce3d0",
    ),
}
WHEELS = {
    "numpy-2.3.5-cp313-cp313-win_amd64.whl":
        "00dc4e846108a382c5869e77c6ed514394bdeb3403461d25a829711041217d5b",
    "pypdf-6.12.0-py3-none-any.whl":
        "a8e104ab950e655d0bcf5fa5e71317c06474bc707987335da44a210f73a8883b",
}
STOCK_ARCHIVES = {
    "llama-b13145-bin-win-cuda-12.4-x64.zip":
        "6f442388f1c6c97cebe249298d46b9b3dd34314b48532a1a2ab3c569b2c8d5ed",
    "cudart-llama-bin-win-cuda-12.4-x64.zip":
        "8c79a9b226de4b3cacfd1f83d24f962d0773be79f1e7b75c6af4ded7e32ae1d6",
}


def matches(path, expected):
    if not path.is_file():
        return False
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest() == expected


def fetch(name, url, expected):
    path = DEPS / name
    if matches(path, expected):
        return path
    partial = path.with_name(name + ".download")
    print("Downloading", name, flush=True)
    with urllib.request.urlopen(url, timeout=120) as source, partial.open("wb") as target:
        shutil.copyfileobj(source, target, 1024**2)
    if not matches(partial, expected):
        raise SystemExit(f"Checksum mismatch: {name}")
    partial.replace(path)
    return path


def fetch_wheel(name, expected):
    if matches(DEPS / name, expected):
        return
    package, version, *_ = name.split("-")
    with urllib.request.urlopen(f"https://pypi.org/pypi/{package}/{version}/json", timeout=30) as reply:
        url = next(item["url"] for item in json.load(reply)["urls"] if item["filename"] == name)
    fetch(name, url, expected)


def fetch_stock():
    pins = json.loads((ROOT / "build/stock.json").read_text(encoding="utf-8"))
    if not all(matches(STOCK / name, digest) for name, digest in pins.items()):
        for name, digest in STOCK_ARCHIVES.items():
            with zipfile.ZipFile(fetch(name, LLAMA_RELEASE + name, digest)) as archive:
                for member in archive.infolist():
                    filename = Path(member.filename).name
                    if filename in pins:
                        with archive.open(member) as source, (STOCK / filename).open("wb") as target:
                            shutil.copyfileobj(source, target, 1024**2)
    for name, digest in pins.items():
        if not matches(STOCK / name, digest):
            raise SystemExit(f"Checksum mismatch: {name}")


if __name__ == "__main__":
    DEPS.mkdir(parents=True, exist_ok=True)
    STOCK.mkdir(parents=True, exist_ok=True)
    for name, (url, digest) in ARCHIVES.items():
        fetch(name, url, digest)
    for name, digest in WHEELS.items():
        fetch_wheel(name, digest)
    fetch_stock()
    print("Pinned dependencies verified.")
