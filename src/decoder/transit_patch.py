"""Instrument the existing single-slot server boundary after observer_patch."""
import sys
from pathlib import Path
file=Path(sys.argv[1])/'tools/server/server-context.cpp'
s=file.read_text(encoding="utf8")
def change(a,b):
    global s
    if s.count(a)!=1:raise RuntimeError((a,s.count(a)))
    s=s.replace(a,b)
change('#include <thread>','#include <thread>\n#include <condition_variable>\n#include <mutex>\n#include <cstring>')
change('struct aperture_memory {',Path(__file__).with_name("transit.inc").read_text(encoding="utf8")+
       '\nstruct aperture_memory {\n    aperture_clock clock;')
change('{"dispatch",aperture_report()}', '{"dispatch",clock.report(int(ids.size())-boundary)}')
change('    aperture_memory after;', '    aperture_memory after;\n    aperture_score_lane lane, alternate;')
change('            aperture_read(nullptr,0);','''            aperture_read(nullptr,0);
            after.clock.reset(slots.size()==1 && task.params.res_type==TASK_RESPONSE_TYPE_OAI_CHAT);''')
anchor='        queue_tasks.yield_to_queue([&]() {\n            ret = llama_process(ctx_tgt, LLAMA_PROCESS_TYPE_DECODE, batch.view.get());'
change(anchor,'''        if(after.clock.active){
            int prompts=0;
            for(int i=off;i<off+batch.view.size();++i)prompts+=batch.tokens[i].is_prompt?1:0;
            after.clock.begin(batch.view.size(),prompts,has_output,slots[0].stats.n_gen);
        }
'''+anchor)
anchor='        if (ret != 0) {\n            {\n                std::string err;'
change(anchor,'        if(after.clock.active)after.clock.decoded(ret);\n'+anchor)
change('bool post_sampling, bool special, int idx) const {',
       'bool post_sampling, bool special, int idx, aperture_score_lane * parallel=nullptr) const {')
change('cur = get_token_probabilities(ctx_tgt, idx, n_probs_request);',
       'cur = parallel?parallel->finish(result):get_token_probabilities(ctx_tgt, idx, n_probs_request);')
anchor='            const int tok_idx = slot.i_batch - off;'
change(anchor,anchor+'''
            const auto & options=slot.task->params;
            const bool split=after.clock.active && options.stream && !options.post_sampling_probs &&
                lane.start(slot.ctx_tgt,tok_idx,options.sampling.n_probs);''')
change('            const int64_t t_now = ggml_time_us();\n\n            slot.stats.n_gen += 1;',
'''            const int64_t t_now = ggml_time_us();
            if(after.clock.active)after.clock.sampled();

            slot.stats.n_gen += 1;''')
change('params_base.special, tok_idx);\n            }\n\n            if(prism.enabled)',
       '''params_base.special, tok_idx,split?&lane:nullptr);
            }
            if(split)lane.audit(slot.ctx_tgt,tok_idx,after.clock.steps.back());
            if(after.clock.active)after.clock.steps.back().finish(1);

            if(prism.enabled)''')
anchor='            const size_t n_draft = slot.spec_draft.size();'
change(anchor,anchor+'''
            if(after.clock.active){
                auto & d=after.clock.steps.back();
                d.repeated=slot.spec_is_replay;
                if(!d.repeated)d.tested=int(n_draft);
            }''')
change('                        common_sampler_copy(smpl_save.get(), slot.smpl.get());',
'''                        common_sampler_copy(smpl_save.get(), slot.smpl.get());
                        if(after.clock.active){
                            after.clock.sampled();
                            after.clock.steps.back().restore=true;
                        }''')
anchor='            slot.stats.n_draft_accepted += n_accepted;'
change(anchor,anchor+'''
            if(after.clock.active){
                after.clock.sampled();
                after.clock.steps.back().accepted=int(n_accepted);
            }''')
change('                slot.stats.n_gen += 1;\n\n                if (!process_token(result, slot)) {',
'''                slot.stats.n_gen += 1;
                if(after.clock.active)after.clock.steps.back().finish(int(i)+1);
                if (!process_token(result, slot)) {''')
# Two independent contexts let adjacent draft rows normalize concurrently.
# Only sampler-verified rows are scheduled. The original slot still owns output order.
change('                    populate_token_probs(slot, result, false, params_base.special, spec_i_batch[i]);',
"""                    auto & stream_lane=(i%2==0?lane:alternate);
                    const bool parallel=after.clock.active && slot.task->params.stream &&
                        aperture_score_lane::mode()==4 && stream_lane.start(slot.ctx_tgt,spec_i_batch[i],slot.task->params.sampling.n_probs);
                    populate_token_probs(slot, result, false, params_base.special, spec_i_batch[i],parallel?&stream_lane:nullptr);
                    if(parallel)stream_lane.audit(slot.ctx_tgt,spec_i_batch[i],after.clock.steps.back());""")
file.write_text(s,encoding="utf8")

# The response reader waits for normalization while the server proceeds.
# Copies in the per-slot final response share the same small completion state.
file=file.with_name('server-task.h')
s=file.read_text(encoding="utf8")
change('#pragma once','#pragma once\n#include <future>')
change('    json aperture;', '''    json aperture;
    std::shared_future<float> denominator;
    void aperture_resolve(){
        if(!denominator.valid())return;
        const float sum=denominator.get();
        prob/=sum;
        for(auto & t:probs)t.prob/=sum;
        denominator=std::shared_future<float>();
    }''')
change('        oaicompat_msg = state.update_chat_msg(content, false, oaicompat_msg_diffs);',
'''        for(auto & p:probs_output)p.aperture_resolve();
        oaicompat_msg = state.update_chat_msg(content, false, oaicompat_msg_diffs);''')
file.write_text(s,encoding="utf8")
file=file.with_name('server-task.cpp')
s=file.read_text(encoding="utf8")
anchor='void server_task_result_cmpl_partial::update(task_result_state & state) {'
change(anchor,anchor+'\n    prob_output.aperture_resolve();')
file.write_text(s,encoding="utf8")
