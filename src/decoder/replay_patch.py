"""Extend the instrumented server with a bounded on-demand inspection action."""
from pathlib import Path
import sys
server=Path(sys.argv[1])/'tools/server'

def edit(file,*pairs):
    path=server/file
    s=path.read_text(encoding='utf8')
    for old,new in pairs:
        if s.count(old)!=1:raise ValueError((file,old,s.count(old)))
        s=s.replace(old,new)
    path.write_text(s,encoding='utf8')

edit('server-task.h',
    ('    std::string           control_cmpl_id;','    std::string           control_cmpl_id;\n    json aperture_options;'),
    ('struct server_task_result_cmpl_final : server_task_result {','struct server_task_result_cmpl_final : server_task_result {\n    json aperture_after;'),
    ('struct server_task_result_control : server_task_result {','struct server_task_result_control : server_task_result {\n    json aperture_response;'),
    ('        json out = json { { "success", success } };','        json out = json { { "success", success } };\n        if(!aperture_response.is_null())out["aperture"]=std::move(aperture_response);'))
edit('server-task.cpp',
    ('    return deltas;\n}\n\njson server_task_result_cmpl_final::to_json_oaicompat_resp()',
     '''    if(!aperture_after.is_null())deltas.back()["aperture_after"]=std::move(aperture_after);
    return deltas;
}

json server_task_result_cmpl_final::to_json_oaicompat_resp()'''))
edit('server-context.cpp',
    ('        for(const auto & [il, group]:routing)', '''        return describe(slot.ctx_tgt,slot.prompt.tokens,n,prompt,std::move(out));
    }
    template<typename T>
    json describe(llama_context * context,const T & tokens,int n,int prompt,json out) {
        for(const auto & [il, group]:routing)'''),
    ('auto s=common_token_to_piece(slot.ctx_tgt,slot.prompt.tokens[i],true);','auto s=common_token_to_piece(context,tokens[i],true);'),
    ('struct server_context_impl {\n    aperture_tap prism;', Path(__file__).with_name('replay.inc').read_text(encoding='utf8')+'\nstruct server_context_impl {\n    aperture_memory after;\n    aperture_tap prism;'),
    ('        slot.task = std::make_unique<const server_task>(std::move(task));','''        if(after.enabled){
            after.clear();
            if(task.params.res_type==TASK_RESPONSE_TYPE_OAI_CHAT)task.params.return_tokens=true;
        }
        slot.task = std::make_unique<const server_task>(std::move(task));'''),
    ('        // in stream mode, content and tokens are already in last partial chunk', '''        if(after.enabled)res->aperture_after=after.save(slot);
        // in stream mode, content and tokens are already in last partial chunk'''),
    ('                    server_slot * slot = get_slot_by_cmpl_id(task.params.control_cmpl_id);','''                    if(!task.params.aperture_options.is_null()){
                        try{
                            for(auto & current:slots)if(current.is_processing())throw std::runtime_error("Wait for the reply to finish.");
                            res->aperture_response=after.inspect(model_tgt,ctx_tgt,task.params.control_cmpl_id,task.params.aperture_options);
                            res->success=true;
                        }catch(const std::exception & error){res->success=false;res->message=error.what();}
                        queue_results.send(std::move(res));
                        break;
                    }
                    server_slot * slot = get_slot_by_cmpl_id(task.params.control_cmpl_id);'''),
    ('        if (action != "reasoning_end") {','''        const bool analyze=action=="aperture_after"||action=="aperture_clear";
        if (!analyze && action != "reasoning_end") {'''),
    ('            task.params.control_action  = SERVER_CONTROL_ACTION_REASONING_END;', '''            if(analyze)task.params.aperture_options=body;
            else task.params.control_action  = SERVER_CONTROL_ACTION_REASONING_END;'''))

