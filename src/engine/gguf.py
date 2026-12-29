"""Read what a GGUF file says about itself. Weights are never loaded."""
from dataclasses import dataclass
from pathlib import Path
import re
import struct

SCALARS = {0: "B", 1: "b", 2: "H", 3: "h", 4: "I", 5: "i", 6: "f", 7: "?", 10: "Q", 11: "q", 12: "d"}
SHARD = re.compile(r"^(.*)-(\d{5})-of-(\d{5})\.gguf$", re.IGNORECASE)
EXPERTS = re.compile(r"^blk\.(\d+)\.ffn_\w*_(?:ch)?exps\.weight$")
# Keys of architectures whose state cannot be rolled back token by token.
PARTIAL_STATE = (".attention.sliding_window", ".ssm.", ".shortconv.", ".rwkv", ".wkv", ".full_attention_interval",
                 ".attention.recurrent_layers", ".linear_attention")
# Every nth layer sees the whole context in architectures whose files may leave the pattern out.
FULL_EVERY = {"gemma2": 2, "gemma3": 6, "gemma3n": 5, "gpt-oss": 2, "cohere2": 4, "olmo2": 4}
BATCH = 512                     # llama.cpp keeps one batch beyond the window


@dataclass(frozen=True)
class Model:
    path: Path
    arch: str
    size: int               # bytes, all shards
    layers: int
    context: int            # trained context, 0 if not stated
    vocab: int
    heads: int
    experts: int
    experts_used: int
    expert_layers: int
    expert_bytes: int       # all expert weights
    kv_bytes: int           # per token in layers that see the whole context, 16-bit keys and values
    window_bytes: int       # per token in layers that only see a recent window
    window: int             # tokens in that window
    partial_state: bool     # rollback needs checkpoints

    @property
    def one_expert(self):
        """Bytes of a single expert in one layer."""
        count = self.experts * self.expert_layers
        return self.expert_bytes // count if count else 0

    def cache_bytes(self, tokens):
        """Upper bound of the decoder's memory for this many tokens."""
        return tokens * self.kv_bytes + min(tokens, self.window + BATCH) * self.window_bytes


class Reader:
    def __init__(self, stream, size):
        self.stream, self.size = stream, size

    def take(self, n):
        if n < 0 or n > self.size - self.stream.tell():
            raise ValueError("The GGUF file is damaged or incomplete.")
        return self.stream.read(n)

    def unpack(self, form):
        return struct.unpack("<" + form, self.take(struct.calcsize("<" + form)))

    def text(self):
        return self.take(self.unpack("Q")[0]).decode("utf-8", "replace")

    def value(self, kind):
        if kind == 8:
            return self.text()
        if kind != 9:
            if kind not in SCALARS:
                raise ValueError("Unknown GGUF value type.")
            return self.unpack(SCALARS[kind])[0]
        kind, count = self.unpack("IQ")
        if kind == 8:
            for _ in range(count):
                self.take(self.unpack("Q")[0])
        elif kind in SCALARS:
            width = struct.calcsize(SCALARS[kind])
            data = self.take(count * width)
            if count <= 4096:
                return list(struct.unpack(f"<{count}{SCALARS[kind]}", data))
        else:
            raise ValueError("Unsupported GGUF array.")
        return range(count)  # long arrays and vocabularies only need a length


def header(path):
    """Return metadata and the stored size of each tensor in one file."""
    size = path.stat().st_size
    with path.open("rb") as stream:
        reader = Reader(stream, size)
        if reader.take(4) != b"GGUF":
            raise ValueError("Invalid GGUF file header")
        version, tensors, pairs = reader.unpack("IQQ")
        if version not in (2, 3) or tensors > 1_000_000 or pairs > 100_000:
            raise ValueError("Unsupported GGUF version.")
        meta = {}
        for _ in range(pairs):
            key = reader.text()
            meta[key] = reader.value(reader.unpack("I")[0])
        offsets = []
        for _ in range(tensors):
            name = reader.text()
            dims = reader.unpack("I")[0]
            if dims > 8:
                raise ValueError("The GGUF file is damaged or incomplete.")
            reader.take(8 * dims + 4)
            offsets.append((reader.unpack("Q")[0], name))
        align = meta.get("general.alignment", 32) or 32
        start = -(-stream.tell() // align) * align
    offsets.sort()
    ends = [offset for offset, _ in offsets[1:]] + [size - start]
    if offsets and offsets[-1][0] > size - start:
        raise ValueError("The GGUF file is damaged or incomplete.")
    return meta, {name: end - offset for (offset, name), end in zip(offsets, ends)}


def shards(path):
    match = SHARD.match(path.name)
    if not match:
        return [path]
    stem, number, total = match.groups()
    if int(number) != 1:
        raise ValueError(f"This model is split into {int(total)} files. Open the one ending in 00001-of-{total}.")
    files = [path.with_name(f"{stem}-{i:05}-of-{total}.gguf") for i in range(1, int(total) + 1)]
    missing = sum(not file.is_file() for file in files)
    if missing:
        raise ValueError(f"{missing} of {len(files)} files of this split model are missing.")
    return files


def largest(value):
    return max(value, default=0) if isinstance(value, (list, range)) else value or 0


def window_layers(arch, pattern, layers):
    """Which layers only see a recent window. Unknown layouts count as seeing everything."""
    if isinstance(pattern, list) and len(pattern) >= layers:
        return [bool(short) for short in pattern[:layers]]
    every = pattern if type(pattern) is int else FULL_EVERY.get(arch, 0)
    return [every > 0 and i % every != every - 1 for i in range(layers)]


def read(path):
    path = Path(path)
    files = shards(path)
    meta, sizes = header(files[0])
    for file in files[1:]:
        sizes.update(header(file)[1])
    arch = meta.get("general.architecture")
    if not isinstance(arch, str) or meta.get("general.type", "model") != "model" or arch == "clip":
        raise ValueError("This GGUF is an add-on, not a chat model.")

    def field(name, default=0):
        return meta.get(f"{arch}.{name}", default)

    layers = int(largest(field("block_count")))
    if layers < 1:
        raise ValueError("This GGUF does not describe a language model.")
    heads = int(largest(field("attention.head_count")))
    width = int(largest(field("embedding_length")))
    window = int(largest(field("attention.sliding_window")))
    per_head = width // heads if heads else 0
    key = int(field("attention.key_length", per_head) or 0)
    value = int(field("attention.value_length", per_head) or 0)
    kv_heads = field("attention.head_count_kv", heads)
    kv_heads = kv_heads if isinstance(kv_heads, list) else [kv_heads] * layers
    windowed = window_layers(arch, field("attention.sliding_window_pattern", None), layers) if window else [False] * layers
    start, end, loops = (int(field(f"loop.{name}") or 0) for name in ("start", "end", "count"))
    repeats = [max(1, loops) if start <= i < end else 1 for i in range(len(kv_heads))]  # looped layers keep one cache per pass
    full_heads, window_heads = (sum(count * repeat for count, repeat, short in zip(kv_heads, repeats, windowed) if short == kind)
                                for kind in (False, True))
    groups = {name: EXPERTS.match(name) for name in sizes}
    groups = {name: int(match[1]) for name, match in groups.items() if match}
    vocab = meta.get("tokenizer.ggml.tokens")
    if not vocab:
        raise ValueError("This GGUF has no vocabulary. Draft and add-on files cannot chat by themselves.")
    return Model(
        path=path, arch=arch, size=sum(file.stat().st_size for file in files), layers=layers,
        context=int(largest(field("context_length"))), vocab=len(vocab), heads=heads,
        experts=int(largest(field("expert_count"))), experts_used=int(largest(field("expert_used_count"))),
        expert_layers=len(set(groups.values())), expert_bytes=sum(sizes[name] for name in groups),
        kv_bytes=int(2 * full_heads * (key + value)), window_bytes=int(2 * window_heads * (key + value)), window=window,
        partial_state=any(name.startswith(arch + part) and bool(value) for name, value in meta.items()
                          for part in PARTIAL_STATE) or any(".ssm_" in name for name in sizes))
