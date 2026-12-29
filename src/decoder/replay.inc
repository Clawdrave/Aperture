// Private to the model worker. A snapshot is valid for the latest completed
// single-sequence chat only. Never serialize the raw prompt into a result.
struct aperture_memory {
    bool enabled = std::getenv("APERTURE_AFTER") != nullptr;
    uint64_t serial = 0;
    llama_tokens ids;
    int boundary = 0;

    void clear() {
        std::fill(ids.begin(),ids.end(),LLAMA_TOKEN_NULL);
        ids.clear();
        boundary=0;
    }
    json save(server_slot & slot) {
        clear();
        if(!enabled || slot.truncated || !slot.task->params.stream ||
           slot.task->params.res_type!=TASK_RESPONSE_TYPE_OAI_CHAT ||
           slot.generated_tokens.empty()) return nullptr;
        const int len=slot.task->n_tokens();
        if(len<1 || size_t(len)+slot.generated_tokens.size()>4096)
            return {{"error","Replay needs a complete turn within 4,096 tokens."}};
        if(int(slot.generated_tokens.size())!=slot.stats.n_gen)
            return {{"error","Missing generated IDs. Replay disabled."}};
        auto input=slot.task->tokens.get_text_tokens();
        if(int(input.size())!=len)return {{"error","Text-only replay is required."}};
        ids=std::move(input);
        boundary=len;
        auto labels=json::array();
        for(auto tok:slot.generated_tokens){
            if(tok<0){clear();return nullptr;}
            if(llama_vocab_is_eog(llama_model_get_vocab(llama_get_model(slot.ctx_tgt)),tok))break;
            ids.push_back(tok);
            auto piece=common_token_to_piece(slot.ctx_tgt,tok,true);
            if(!is_valid_utf8(piece))piece="[byte]";
            labels.push_back(piece);
        }
        if(labels.empty()){clear();return nullptr;}
        // Verify the accepted context when the server has it, including cache hits.
        // The very last ID may not have been decoded into the cache yet.
        if(slot.prompt.tokens.size()+1<ids.size()){
            clear();return {{"error","The decoder did not retain a complete prefix."}};
        }
        for(size_t i=0;i+1<ids.size();i++){
            if(slot.prompt.tokens[i]!=ids[i]){
                clear();return {{"error","The decoded prefix changed. Replay withheld."}};
            }
        }
        return {{"serial",std::to_string(++serial)},{"boundary",boundary},{"pieces",std::move(labels)}};
    }

    static bool gather(ggml_tensor * t,bool ask,void * data) {
        auto & tap=*static_cast<aperture_tap*>(data);
        return tap.enabled && aperture_tap::eval(t,ask,data);
    }

    json inspect(llama_model * model,llama_context * primary,const std::string & key,const json & options){
        if(!enabled || boundary<1 || key!=std::to_string(serial))throw std::runtime_error("That snapshot expired.");
        if(options.at("action")=="aperture_clear"){clear();return json::object();}
        const int start=options.value("start",-1), count=options.value("count",1);
        const int layer=options.value("layer",-1), head=options.value("head",0);
        if(start<0||start>=int(ids.size())-boundary||count<1||count>16||
            layer< -1||layer>127||head<0||head>127)throw std::runtime_error("Invalid replay window.");
        const int stop=std::min(start+count,int(ids.size())-boundary);
        aperture_tap tap;
        tap.deep=true;
        tap.layer=layer;
        tap.head=head;
        tap.routes=options.value("routes",false);
        tap.reset();
        auto p=llama_context_default_params();
        p.n_ctx=std::max(256,((boundary+stop+255)/256)*256);
        p.n_batch=p.n_ubatch=128;
        p.n_seq_max=1;
        p.n_threads=llama_n_threads(primary);
        p.n_threads_batch=llama_n_threads_batch(primary);
        p.swa_full=true;
        p.flash_attn_type=LLAMA_FLASH_ATTN_TYPE_DISABLED;
        p.cb_eval=gather;
        p.cb_eval_user_data=&tap;
        std::unique_ptr<llama_context,decltype(&llama_free)> context(llama_init_from_model(model,p),llama_free);
        if(!context)throw std::runtime_error("No room for a separate replay context.");
        auto ctx=context.get();
        const int nv=llama_vocab_n_tokens(llama_model_get_vocab(model));
        auto decode=[&](int pos,int n){
            auto batch=llama_batch_get_one(ids.data()+pos,n);
            if(llama_decode(ctx,batch))throw std::runtime_error("Replay decoding failed.");
        };
        // Match only unique contiguous payloads and fully covered token byte spans.
        // Ambiguous, rewritten or mixed-source tokens remain unassigned.
        std::string rendered;
        std::vector<size_t> edges={0};
        for(int k=0;k<boundary;k++){
            rendered+=common_token_to_piece(ctx,ids[k],true);
            edges.push_back(rendered.size());
        }
        tap.sources.assign(boundary,0);
        auto spans=options.value("spans",json::array());
        std::vector<int> tags(rendered.size());
        if(spans.is_array() && spans.size()<=256)for(const auto & x:spans){
            const auto text=x.value("text",std::string());
            int kind=x.value("kind",0);
            auto off=rendered.find(text);
            if(kind<1||kind>6||text.empty()||off==std::string::npos||
                rendered.find(text,off+1)!=std::string::npos)continue;
            for(size_t k=off;k<off+text.size();k++)tags[k]=tags[k]==0||tags[k]==kind?kind:-1;
        }
        for(int j=0;j<boundary;j++){
            auto a=edges[j],b=edges[j+1];
            if(a<b&&tags[a]>0&&std::all_of(tags.begin()+a,tags.begin()+b,[&](int v){return v==tags[a];}))tap.sources[j]=tags[a];
        }
        const int omit=options.value("omit",-1);
        if(omit!= -1 && (omit<=0||omit>=boundary-1||count!=1||!tap.sources[omit]))
            throw std::runtime_error("Choose a single token inside a mapped prompt source.");
        const int prefill=boundary+start-1;
        for(int i=0;i<prefill;i+=128)decode(i,std::min(128,prefill-i));
        tap.enabled=true;
        json rows=json::array();
        for(int i=start;i<stop;i++){
            const int pos=boundary+i-1;
            tap.step=i-start;
            tap.atlas=count==1&&options.value("atlas",false);
            tap.atlas_n=pos+1;
            decode(pos,1);
            const float * logits=llama_get_logits_ith(ctx,-1);
            if(!logits||!aperture_linear_cells(false))throw std::runtime_error("Unable to verify replay positions.");
            int best=0;
            int tok=ids[pos+1];
            int rank=1;
            for(int j=0;j<nv;j++){
                if(!std::isfinite(logits[j]))throw std::runtime_error("Non-finite replay logits.");
                if(logits[j]>logits[best])best=j;
                rank+=logits[j]>logits[tok];
            }
            auto safe_piece=[&](int t){
                auto s=common_token_to_piece(ctx,t,true);
                return is_valid_utf8(s)?s:std::string("[byte]");
            };
            auto sample=tap.describe(ctx,ids,pos+1,boundary,{{"step",i},{"position",pos},{"mode","Replay"}});
            if(!sample.contains("heads") || sample.at("heads").empty())
                throw std::runtime_error("No compatible attention row. Try Auto and head 0.");
            if(tap.atlas)sample["atlas"]=std::move(tap.grid);
            for(auto & h:sample["heads"])for(auto & k:h["keys"]){
                const int idx=k["i"].get<int>();
                k["source"]=idx<boundary?tap.sources[idx]:7;
            }
            auto logp=[&](const float * scores){
                const float peak=*std::max_element(scores,scores+nv);
                double sum=0;
                for(int j=0;j<nv;j++)sum+=std::exp(double(scores[j])-peak);
                double v=double(scores[tok])-peak-std::log(sum);
                if(!std::isfinite(v))throw std::runtime_error("Invalid probability.");
                return v;
            };
            rows.push_back({{"logp",logp(logits)},{"channel","content"},{"token",safe_piece(tok)},{"rank",rank},
                            {"best",safe_piece(best)},{"same",best==tok},
                            {"gap",double(logits[best])-logits[tok]},{"attention",std::move(sample)}});
        }
        if(omit>=0){
            // Intervention on a disposable context, with one source token removed.
            // Recompute the complete shortened prefix, including shifted positions.
            context.reset();
            tap.enabled=false;
            p.cb_eval=nullptr; p.cb_eval_user_data=nullptr;
            context.reset(llama_init_from_model(model,p));
            if(!context)throw std::runtime_error("Insufficient memory for intervention.");
            auto reduced=ids;
            reduced.erase(reduced.begin()+omit);
            const int len=boundary+start-1;
            for(int j=0;j<len-1;j+=128){
                auto batch=llama_batch_get_one(reduced.data()+j,std::min(128,len-1-j));
                if(llama_decode(context.get(),batch))throw std::runtime_error("Intervention failed.");
            }
            auto last=llama_batch_get_one(reduced.data()+len-1,1);
            if(llama_decode(context.get(),last))throw std::runtime_error("Intervention failed.");
            auto scores=llama_get_logits_ith(context.get(),-1);
            if(!scores)throw std::runtime_error("Missing altered scores.");
            const float peak=*std::max_element(scores,scores+nv);
            double sum=0;
            for(int j=0;j<nv;j++)sum+=std::exp(double(scores[j])-peak);
            double lp=double(scores[ids[boundary+start]])-peak-std::log(sum);
            if(!std::isfinite(lp))throw std::runtime_error("Invalid altered scores.");
            rows[0]["intervention"]={{"removed",omit},{"logp",lp}};
        }
        return {{"serial",key},{"records",std::move(rows)}};
    }
};
