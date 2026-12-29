"""Run after patchcpp and apply_predictor on an isolated Windows build tree."""
from pathlib import Path
import sys,shutil
w=Path(__file__).resolve().parent
target=Path(sys.argv[1])/'src'
s=(target/'llama-moe-cache.cpp').read_text(encoding="utf-8-sig")
def sub(a,b):
    global s
    assert s.count(a)==1, a
    s=s.replace(a,b)
sub('struct llama_moe_cache::impl {','''#include "aperture-demand.inc"
struct llama_moe_cache::impl {
    aperture_demand demand;''')
sub('        predictor.worker.stop();\n        if (predictor.dispatch) predictor.report();\n        log_stats();','''        demand.stop();
        predictor.worker.stop();
        if (predictor.dispatch) predictor.report();
        log_stats();''')
sub('        ids.resize(ggml_nelements(sel));','''        demand.begin(il,(int)n_tokens);
        ids.resize(ggml_nelements(sel));''')
sub('        if (trace != nullptr) {\n            write_trace', '''        demand.synced();
        if (trace != nullptr) {
            write_trace''')
sub('        predictor.predict(layers,groups);','''        predictor.predict(layers,groups);
        demand.stage(l.experts,cpu,fills);''')
sub('        stats & st = ids.size()', '''        demand.uploaded(bytes);
        stats & st = ids.size()''')
sub('        ggml_backend_tensor_set_async(backend, dst, g.lru.slot_map[il], 0, ggml_nbytes(l.slot_map));','''        ggml_backend_tensor_set_async(backend, dst, g.lru.slot_map[il], 0, ggml_nbytes(l.slot_map));
        demand.finish();''')
(target/'llama-moe-cache.cpp').write_bytes(s.encode())
if '--plus' in sys.argv:
    sub('demand.stage(l.experts,cpu,fills);','demand.stage(l.experts,cpu,fills,read_direct && bool(reader));')
    (target/'llama-moe-cache.cpp').write_bytes(s.encode())
    shutil.copyfile(w/'stream-demand.inc',target/'aperture-demand.inc')
else:
    shutil.copyfile(w/'aperture-demand.inc',target/'aperture-demand.inc')
s=(target/'llama-model-loader.cpp').read_text(encoding="utf-8-sig")
sub("    ggml_backend_buffer_ptr read_buf;\n    for (struct ggml_tensor * cur : tensors) {","    "+(w/'ahead-loader.inc').read_text(encoding="utf-8-sig")+"\n    ggml_backend_buffer_ptr read_buf;\n    for (struct ggml_tensor * cur : tensors) {")
sub("                ggml_backend_tensor_set(cur, data, 0, n_size);\n            }\n        } else {","                if (!lazy.has(cur)) demand_load.request(data,n_size);\n                ggml_backend_tensor_set(cur, data, 0, n_size);\n            }\n        } else {")
(target/'llama-model-loader.cpp').write_bytes(s.encode())


file=target/'llama-moe-cache.cpp'
s=file.read_text(encoding='utf8')
def patch(a,b):
    global s
    assert s.count(a)==1,a
    s=s.replace(a,b)
patch("    aperture_demand demand;",'''    aperture_demand demand;
    const bool initial_direct_only = std::getenv("APQ_FILL_DIRECT") != nullptr;''')
patch('        const uint32_t share_q = has_cpu', '''        // Snapshot this before plan() assigns the final free slot.
        const bool read_direct = !initial_direct_only || g.lru.n_filled < g.lru.n_slots;
        const uint32_t share_q = has_cpu''')
patch('const bool use_reader    = reader && !pins.has(w);','const bool use_reader    = read_direct && reader && !pins.has(w);')
file.write_bytes(s.encode())
