// Host measurements only. One server slot. No new sync in the normal path.
struct aperture_step {
    int64_t start=0, graph=0, sample=0, scores=0;
    size_t first=0, end=0;
    int token=0, batch=0, prompt=0, count=0, tested=0, accepted=0;
    int lane=0, checked=0, mismatch=-1;
    bool synced=false, restore=false, repeated=false;
    void finish(int n) {
        count=n;
        scores=ggml_time_us()-start-graph-sample;
    }
};
struct aperture_clock {
    std::deque<aperture_step> steps;
    size_t total=0;
    bool active=false;
    void reset(bool enable) {active=enable; total=0; steps.clear();}
    void begin(int batch, int prompt, bool synced, int token){
        if(steps.size()==1024)steps.pop_front();
        ++total;
        steps.emplace_back();
        auto & d=steps.back();
        d.batch=batch; d.prompt=prompt; d.synced=synced; d.token=token;
        d.first=aperture_visits();
        d.start=ggml_time_us();
    }
    void decoded(int code){
        if(code){ steps.pop_back(); --total; return; }
        auto & d=steps.back();
        d.graph=ggml_time_us()-d.start;
        d.end=aperture_visits();
    }
    void sampled(){
        auto & d=steps.back();
        d.sample=ggml_time_us()-d.start-d.graph;
    }
    json report(int length) {
        json out=aperture_report();
        auto rows=json::array();
        int64_t start=steps.empty()?0:steps.front().start;
        for(const auto & d:steps){
            // Exclude EOG and any extra accepted tokens beyond the response.
            const int n=std::max(0,std::min(d.count,length-d.token));
            rows.push_back({{"at",d.start-start},{"graph",d.graph},{"sample",d.sample},
                {"lane",d.lane},{"checked",d.checked},{"mismatch",d.mismatch},{"scores",d.scores},{"from",d.first},{"until",d.end},{"token",d.token},
                {"prompt",d.prompt},{"batch",d.batch},{"count",n},{"tested",d.tested},
                {"accepted",d.accepted},{"sync",d.synced},{"restore",d.restore},{"repeat",d.repeated}});
        }
        out["steps"]=std::move(rows); out["passes"]=total;
        reset(false);
        return out;
    }
};

// Exactly one outstanding row. The worker sees private values only and never
// touches the sampler, model, llama_context or queue. It finishes before send.
struct aperture_score_lane {
    std::mutex lock;
    std::condition_variable signal;
    std::thread worker;
    bool job=false, stop=false, ranked_ready=false;
    std::vector<float> logits;
    std::vector<llama_token_data> cur;
    std::promise<float> denominator;
    std::shared_future<float> pending;
    std::vector<llama_token_data> ranked;
    size_t k=0;
    float total=0;
    static int mode(){
        static int value=[](){
            const auto * flag=std::getenv("APERTURE_SCORE_LANE");
            if(!flag)return 0;
            if(std::string(flag)=="split")return 2;
            if(std::string(flag)=="pipeline")return 3;
            if(std::string(flag)=="relay")return 4;
            return std::string(flag)=="serial"?1:0;
        }();
        return value;
    }
    void rank(){
        for(size_t i=0;i<cur.size();++i)cur[i]={int(i),logits[i],0.0f};
        std::partial_sort(cur.begin(), cur.begin()+k, cur.end(),
            [](const llama_token_data & a,const llama_token_data & b){return a.logit>b.logit;});
    }
    void compute(){
        if(mode()!=3)rank();
        if(mode()==4){
            // Publish the tiny immutable leading slice while the server is sampling.
            // Assignment only touches preallocated, trivially copyable storage.
            std::copy_n(cur.begin(),k,ranked.begin());
            const float max_logit=ranked.front().logit;
            for(auto & t:ranked)t.p=expf(t.logit-max_logit);
            std::lock_guard<std::mutex> guard(lock);
            ranked_ready=true;
            signal.notify_all();
        }
        const float peak=cur.front().logit;
        float sum=0;
        for(auto & t:cur){t.p=expf(t.logit-peak); sum+=t.p;}
        total=sum;
        if(mode()>=3)denominator.set_value(sum);
    }
    void run(){
        std::unique_lock<std::mutex> guard(lock);
        for(;;){
            signal.wait(guard,[this]{return job || stop;});
            if(stop && !job)return;
            guard.unlock();
            compute();
            guard.lock();
            job=false;signal.notify_one();
        }
    }
    bool start(llama_context * ctx,int row,int top){
        if(!mode() || top<=0 || top>32 || llama_get_sampled_candidates_count_ith(ctx,row)!=0)return false;
        const auto n=llama_get_sampled_logits_count_ith(ctx,row);
        if(n<32768 || n>1048576 || n!=uint32_t(llama_vocab_n_tokens(llama_model_get_vocab(llama_get_model(ctx)))))return false;
        const float * data=llama_get_logits_ith(ctx,row);
        if(!data)return false;
        try {
            std::unique_lock<std::mutex> guard(lock);
            signal.wait(guard,[this]{return !job;});
            logits.assign(data,data+n);
            cur.resize(n);
            k=top;
            if(mode()>=3){
                denominator=std::promise<float>();
                pending=denominator.get_future().share();
                ranked.resize(k);
                ranked_ready=false;
            }
            if(mode()==3){
                rank();
                ranked.assign(cur.begin(),cur.begin()+k);
                const float peak=ranked.front().logit;
                for(auto & t:ranked)t.p=expf(t.logit-peak);
            }
            if(mode()>=2){
                if(!worker.joinable())worker=std::thread(&aperture_score_lane::run,this);
                job=true; signal.notify_one();
            }else compute();
            return true;
        }catch(const std::exception &){return false;}
    }
    std::vector<llama_token_data> finish(completion_token_output & output){
        const auto id=output.tok;
        auto & prob=output.prob;
        if(mode()>=3 && id>=0 && size_t(id)<logits.size()){
            if(mode()==4){
                std::unique_lock<std::mutex> guard(lock);
                signal.wait(guard,[this]{return ranked_ready;});
            }
            output.denominator=pending;
            prob=expf(logits[id]-ranked.front().logit);
            return ranked;
        }
        std::unique_lock<std::mutex> guard(lock);
        signal.wait(guard,[this]{return !job;});
        for(const auto & t:cur)if(t.id==id){prob=t.p/total;break;}
        std::vector<llama_token_data> top(cur.begin(),cur.begin()+k);
        for(auto & t:top)t.p/=total;
        return top;
    }
    void audit(llama_context * ctx,int row,aperture_step & d){
        d.lane=mode();
        static const bool verify=std::getenv("APERTURE_VERIFY_SCORES")!=nullptr;
        if(!verify)return;
        std::unique_lock<std::mutex> guard(lock);
        signal.wait(guard,[this]{return !job;});
        const auto ref=get_token_probabilities(ctx,row,k);
        if(ref.size()!=cur.size()){d.mismatch=-2;return;}
        for(size_t j=0;j<ref.size();++j){
            const auto & t=cur[j];
            const float v=t.p/total;
            if(ref[j].id!=t.id || std::memcmp(&ref[j].logit,&t.logit,sizeof(float)) ||
                std::memcmp(&ref[j].p,&v,sizeof(float))){
                d.mismatch=ref[j].id;
                return;
            }
            ++d.checked;
        }
    }
    ~aperture_score_lane(){
        if(!worker.joinable())return;
        {std::lock_guard<std::mutex> guard(lock);stop=true;signal.notify_one();}
        worker.join();
    }
};