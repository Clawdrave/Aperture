from pathlib import Path
import sys
src=Path(sys.argv[1])
server=src/'tools/server'
def change(file, pairs):
    text=file.read_text(encoding="utf8")
    for a,b in pairs:
        if text.count(a)!=(2 if a.startswith('data[') else 1):raise ValueError((file,a,text.count(a)))
        text=text.replace(a,b,1)
    if file.name=="server-context.cpp":text+="\n"
    file.write_text(text,encoding="utf8")
change(src/'src/llama-kv-cache.cpp',[
('#include "llama-kv-cache.h"','''#include "llama-kv-cache.h"
#include <atomic>
static std::atomic<bool> aperture_cells{true};
extern "C" __declspec(dllexport) bool aperture_linear_cells(bool reset){
    if (reset) aperture_cells.store(true);
    return aperture_cells.load();
}'''),
('data[s*sinfo.size() + i] = offs + sinfo.idxs[s][i];','''data[s*sinfo.size() + i] = offs + sinfo.idxs[s][i];
            if(s || !ubatch->pos || data[s*sinfo.size()+i]!=ubatch->pos[i]) aperture_cells.store(false);''')])
change(server/'server-task.h',[('struct completion_token_output {','struct completion_token_output {\n    json aperture;')])
change(server/'server-task.cpp',[('''                p.to_json(post_sampling_probs)
            },
        });''','''                p.to_json(post_sampling_probs)
            },
        });
        if(!p.aperture.is_null()) out.back()["aperture"]=p.aperture;''')])
change(server/'server-context.cpp',[
('struct server_context_impl {',Path(__file__).with_name("prism.inc").read_text(encoding="utf8").rstrip()+"\n\nstruct server_context_impl {\n    aperture_tap prism;"),
('        llama_init = common_init_from_params(params_base);','''        if(auto mode=std::getenv("APERTURE_PRISM")){
            prism.enabled=true;
            prism.routes=std::getenv("APERTURE_PRISM_ROUTES")!=nullptr;
            prism.deep=std::string(mode)=="Microscope";
            if(auto il=std::getenv("APERTURE_LAYER"))prism.layer=std::atoi(il);
            if(auto h=std::getenv("APERTURE_HEAD"))prism.head=std::max(0,std::atoi(h));
            params_base.cb_eval=aperture_tap::eval;
            params_base.cb_eval_user_data=&prism;
        }
        llama_init = common_init_from_params(params_base);'''),
('if (slot.task->params.cache_prompt && !slot.task->is_stateless()) {','''if (prism.enabled) {
                                llama_memory_clear(llama_get_memory(slot.ctx_tgt),true);
                                prism.reset();
                            } else if (slot.task->params.cache_prompt && !slot.task->is_stateless()) {'''),
('''            if (!process_token(result, slot)) {
                // release slot because of stop condition''','''            if(prism.enabled) result.aperture=prism.finish(slot);
            if (!process_token(result, slot)) {
                // release slot because of stop condition''')])



