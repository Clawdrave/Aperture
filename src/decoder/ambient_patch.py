"""Permit Relay without collecting, retaining or returning token replay buffers."""
from pathlib import Path
import sys
p=Path(sys.argv[1])/'tools/server/server-context.cpp'
s=p.read_text(encoding='utf8')
def change(old,new):
    global s
    if s.count(old)!=1:raise ValueError((old,s.count(old)))
    s=s.replace(old,new)
change('    aperture_score_lane lane, alternate;', '''    aperture_score_lane lane, alternate;
    bool ambient_scores=false;
    size_t ambient_rows=0;
    uint64_t ambient_checked=0;
    int ambient_errors=0;
    void ambient_count(aperture_score_lane & worker, llama_context * ctx,int row) {
        aperture_step trial;
        worker.audit(ctx,row,trial);
        ++ambient_rows;
        ambient_checked+=trial.checked;
        if(trial.mismatch!=-1) ++ambient_errors;
    }''')
change('        if(after.enabled){\n            after.clear();','''        ambient_scores=!after.enabled && slots.size()==1 && aperture_score_lane::mode()==4 &&
            task.params.res_type==TASK_RESPONSE_TYPE_OAI_CHAT && task.params.stream &&
            task.params.sampling.n_probs>0 && !task.params.post_sampling_probs;
        ambient_rows=ambient_checked=0;
        ambient_errors=0;
        if(after.enabled){
            after.clear();''')
change('const bool split=after.clock.active && options.stream', 'const bool split=(after.clock.active || ambient_scores) && options.stream')
change('const bool parallel=after.clock.active && slot.task->params.stream', 'const bool parallel=(after.clock.active || ambient_scores) && slot.task->params.stream')
change('if(split)lane.audit(','''if(split && ambient_scores)ambient_count(lane,slot.ctx_tgt,tok_idx);
            else if(split)lane.audit(''')
change('if(parallel)stream_lane.audit(','''if(parallel && ambient_scores)ambient_count(stream_lane,slot.ctx_tgt,spec_i_batch[i]);
                    else if(parallel)stream_lane.audit(''')
change('        if(after.enabled)res->aperture_after=after.save(slot);','''        if(ambient_scores)SRV_INF("ambient relay rows=%zu checked=%llu errors=%d\\n",
            ambient_rows,(unsigned long long)ambient_checked,ambient_errors);
        if(after.enabled)res->aperture_after=after.save(slot);''')
p.write_text(s,encoding='utf8')