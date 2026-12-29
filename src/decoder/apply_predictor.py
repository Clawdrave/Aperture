from pathlib import Path
import sys,shutil
d=Path(__file__).resolve().parent
root=Path(sys.argv[1])/"src"
s=(root/'llama-moe-cache.cpp').read_text(encoding='utf-8-sig')
def change(a,b):
    global s
    assert s.count(a)==1,(a,s.count(a))
    s=s.replace(a,b)
change('#include <algorithm>','#include <algorithm>\n#include <atomic>\n#if defined(_M_X64) || defined(__x86_64__)\n#include <immintrin.h>\n#endif')
change('    int32_t n_slots  = 0;', '''    int32_t favor_layer=-1, favor[2]={-1,-1};
    int32_t n_slots  = 0;''')
change('                const float crf_a = crf[make_key(il, a)];','''                const float crf_a = crf[make_key(il, a)] + (favor_layer==il && (a==favor[0] || a==favor[1]) ? 8.0f : 0.0f);''')
change('                const float crf_b = crf[make_key(il, b)];','''                const float crf_b = crf[make_key(il, b)] + (favor_layer==il && (b==favor[0] || b==favor[1]) ? 8.0f : 0.0f);''')
change('using llama_moe_cache_scales =','''#include "aperture-predictor.inc"

using llama_moe_cache_scales =''')
change('    moe_cache_pins pins;', '    moe_cache_pins pins;\n    aperture_predictor predictor;')
change('    ~impl() {\n        log_stats();','''    ~impl() {
        predictor.worker.stop();
        if (predictor.dispatch) predictor.report();
        log_stats();''')
change('        // part of the misses is computed on the CPU once the cache is full, the carry keeps the share right on average','''        predictor.train(il, (int) layers.size(), n_used, g.lru.n_expert, ids);
        // part of the misses is computed on the CPU once the cache is full, the carry keeps the share right on average''')
change('        // upload the missing experts, consecutive experts going to consecutive slots are uploaded together','''        g.lru.favor_layer = -1;
        predictor.predict(layers,groups);
        // upload the missing experts, consecutive experts going to consecutive slots are uploaded together''')
include = 'aperture-predictor.inc'
shutil.copyfile(d/include,root/'aperture-predictor.inc')
(root/'llama-moe-cache.cpp').write_bytes(s.encode("utf-8"))

with (root/'llama-moe-cache.cpp').open('ab') as f:
    f.write(b'\n'+(d/'aperture-host.inc').read_text(encoding='utf-8-sig').encode('utf8'))
s=(root/'llama-context.cpp').read_text(encoding='utf-8-sig')
change('//\n// llama_context\n//','''void * aperture_start_host(const llama_model & model);
void aperture_stop_host(void *);
bool aperture_host_eval(ggml_tensor *, bool, void *);

// 
// llama_context
//''')
change('''    }
}

llama_context::~llama_context() {''','''    }
    if (!moe_cache && !cparams.cb_eval && !model.no_alloc()) {
        if (void * monitor = aperture_start_host(model)) {
            cparams.cb_eval_user_data=monitor;
            cparams.cb_eval=aperture_host_eval;
        }
    }
}

llama_context::~llama_context() {''')
change('''    // when training, ggml_opt allocates''','''    if (cparams.cb_eval==aperture_host_eval) {
        aperture_stop_host(cparams.cb_eval_user_data);
        cparams.cb_eval_user_data=nullptr;
        cparams.cb_eval=nullptr;
    }
    // when training, ggml_opt allocates''')
(root/'llama-context.cpp').write_bytes(s.encode('utf8'))

