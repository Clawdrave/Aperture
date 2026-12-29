// Aperture Q4: host-memory diagnostics and demand hints for verified selections.
// This never mutates a tensor, ID or slot. Disabled unless explicitly requested.
struct aperture_demand {
    enum kind { NONE, BATCH, PARALLEL, TOUCH, CPU, GPU, ASYNC, FIRST };
    kind mode=NONE;
    struct range {void * ptr; SIZE_T size;};
    using hint_t=BOOL(WINAPI *)(HANDLE,ULONG_PTR,range*,ULONG);
    hint_t hint=(hint_t)GetProcAddress(GetModuleHandleW(L"kernel32.dll"),"PrefetchVirtualMemory");
    struct ws_entry {void * ptr; ULONG_PTR state;};
    using query_t=BOOL(WINAPI *)(HANDLE, PVOID,DWORD);
    query_t query=(query_t)GetProcAddress(GetModuleHandleW(L"kernel32.dll"),"K32QueryWorkingSetEx");
    struct counts {DWORD size=sizeof(counts),faults=0; SIZE_T rest[9]={};};
    bool detail=std::getenv("APQ_METRICS")!=nullptr;
    bool res=std::getenv("APQ_RES")!=nullptr;
    bool active=false;
    bool selective=false, screen=false, cpu_only=false, split=false, prefill_only=false;
    uint64_t waits=0, requests=0, issued_bytes=0, skipped_bytes=0, direct_bytes=0, lookups=0;
    std::vector<range> filtered;
    int threads=4;
    size_t stride=128*1024;
    std::vector<range> spans;
    std::vector<ws_entry> samples;
    std::vector<std::thread> workers;
    std::mutex mu;
    std::condition_variable start,done;
    bool closing=false;
    uint64_t epoch=0;
    int running=0;
    std::atomic<size_t> next{0};
    std::atomic<uint64_t> errors{0};
    struct row {
        int layer=0, nt=0, cpu=0, gpu=0;
        int64_t begin=0,sync=0,plan=0,sampled=0,hint=0,upload=0,end=0;
        uint32_t f0=0,f1=0,f2=0,f3=0;
        size_t bytes=0, points=0,valid=0,spans=0;
    } cur;
    static int64_t now(){return ggml_time_us();}
    static uint32_t faults(){
        static const auto get=(query_t)GetProcAddress(GetModuleHandleW(L"kernel32.dll"),"K32GetProcessMemoryInfo");
        counts m; if(get)get(GetCurrentProcess(),&m,sizeof(m)); return m.faults;
    }
    static int setting(const char *key,int d,int maxval){
        auto v=std::getenv(key);return v?std::max(1,std::min(maxval,std::atoi(v))):d;
    }
    aperture_demand(){
        auto s=std::getenv("APQ_MODE"); if(!s)return;
        const std::string name(s);
        if(name=="batch") mode=BATCH;
        if(name=="cpu") mode=CPU;
        if(name=="gpu") mode=GPU;
        if(name=="pool") mode=PARALLEL;
        if(name=="async") mode=ASYNC;
        if(name=="touch") mode=TOUCH;
        if(name=="first") mode=FIRST;
        selective=name=="relay"||name=="sieve"||name=="stripe"||name=="host"||name=="prompt";
        if(selective){
            mode=ASYNC; screen=name!="relay" && name!="prompt";
            cpu_only=name=="host"; split=name=="stripe"; prefill_only=name=="prompt";
        }
        active=detail||mode!=NONE;
        threads=setting("APQ_THREADS",4,16);
        stride=setting("APQ_STRIDE",128,2048)*1024;
        if(mode==PARALLEL||mode==TOUCH||mode==ASYNC){
            try {for(int i=0;i<threads;++i)workers.emplace_back(&aperture_demand::work,this);}
            catch(const std::system_error &){if(workers.empty())mode=BATCH;}
        }
    }
    void join(){
        if(workers.empty())return;
        {std::unique_lock<std::mutex> lock(mu); done.wait(lock,[&]{return running==0;});}
    }
    void stop(){
        if(workers.empty())return;
        join();
        {std::lock_guard<std::mutex> lock(mu);closing=true;}
        start.notify_all();for(auto & t:workers)t.join();workers.clear();
    }
    ~aperture_demand(){stop();}
    void work(){
        uint64_t seen=0;
        for(;;){
            {
                std::unique_lock<std::mutex> lock(mu);
                start.wait(lock,[&]{return closing||seen!=epoch;});
                if(closing)return;
                seen=epoch;
            }
            for(;;){
                size_t j=next.fetch_add(1,std::memory_order_relaxed);
                if(j>=spans.size())break;
                range & r=spans[j];
                if(mode==TOUCH){
                    const volatile unsigned char * p=(const volatile unsigned char *)r.ptr;
                    for(size_t i=0;i<r.size;i+=stride) { (void)p[i]; }
                }else if(!hint||!hint(GetCurrentProcess(),1,&r,0)){ ++errors; }
            }
            {std::lock_guard<std::mutex> lock(mu);if(--running==0)done.notify_one();}
        }
    }
    int cur_batch=0;
    void begin(int il,int nt){
        cur_batch=nt;
        if(!detail)return;
        auto t=now();const auto f=faults();
        if(cur.end) {
            const row &r=cur;
            // CSV columns in analyze.py. Gap goes to the preceding layer.
            LLAMA_LOG_WARN("APQ %d,%d,%d,%d,%lld,%lld,%lld,%lld,%lld,%lld,%lld,%u,%u,%u,%u,%zu,%zu,%zu,%zu,%llu\n",
                 r.layer,r.nt,r.cpu,r.gpu,(long long)(r.sync-r.begin),(long long)(r.plan-r.sync),
                 (long long)(r.sampled-r.plan),(long long)(r.hint-r.sampled),(long long)(r.upload-r.hint),
                 (long long)(r.end-r.upload),(long long)(t-r.end),
                 r.f1-r.f0,r.f2-r.f1,r.f3-r.f2,f-r.f3,r.bytes,r.points,r.valid,r.spans,(unsigned long long)errors.load());
        }
        cur=row{};cur.begin=t;cur.f0=f;cur.layer=il;cur.nt=nt;
    }
    void synced(){if(detail){cur.sync=now();cur.f1=faults();}}
    template<class T,class V>
    void stage(const T & weights,const V & cpu,const V & fills,bool direct) {
        if(!active)return;
        if(detail) {cur.plan=now();cur.cpu=(int)cpu.size();cur.gpu=(int)fills.size();}
        if(mode==ASYNC){
            auto t=now();join();waits+=now()-t;
        }
        if(mode!=NONE||res){
            spans.clear();
            auto add=[&](const V & list){
                for(auto w:weights){
                    if(!w||!w->buffer||!ggml_backend_buffer_is_host(w->buffer)||!w->data||!w->nb[2])continue;
                    for(auto & x:list){
                        if(x.expert<0 || x.expert>=w->ne[2] || size_t(x.expert+1)>ggml_nbytes(w)/w->nb[2])continue;
                        spans.push_back({(uint8_t*)w->data+size_t(x.expert)*w->nb[2],w->nb[2]});
                    }
                }
            };
            if(mode!=CPU && !(selective && (direct || cpu_only)))add(fills);
            if(selective && direct && detail)for(auto w:weights)if(w)direct_bytes+=fills.size()*w->nb[2];
            if(mode!=GPU)add(cpu);
            if(prefill_only && cur_batch==1)spans.clear();
            if(((detail&&res)||screen)&&query&&!spans.empty()){
                samples.clear();
                for(auto &s:spans)for(size_t i=0;i<s.size;i+=128*1024)samples.push_back({(uint8_t*)s.ptr+i,0});
                if(!samples.empty()&&query(GetCurrentProcess(),samples.data(),DWORD(samples.size()*sizeof(ws_entry)))){
                    cur.points=samples.size();
                    cur.valid=0;
                    for(auto s:samples)cur.valid+=s.state&1;
                    if(screen){
                        size_t at=0;
                        filtered.clear();
                        for(auto r:spans){
                            bool cold=false;
                            for(size_t i=0;i<r.size;i+=128*1024){
                                if(!(samples[at++].state&1))cold=true;
                            }
                            if(!cold){skipped_bytes+=r.size;continue;}
                            if(!split)filtered.push_back(r);
                            else for(size_t i=0;i<r.size;i+=stride)
                                filtered.push_back({(uint8_t*)r.ptr+i,std::min(stride,r.size-i)});
                        }
                        spans.swap(filtered);
                    }
                }
            }
        }
        if(detail){
            cur.sampled=now();cur.spans=spans.size();
            requests+=spans.size();
            for(auto r:spans)issued_bytes+=r.size;
            if((++lookups%128)==0 && selective)
                LLAMA_LOG_WARN("APQ_STAGE n=%llu wait_us=%llu spans=%llu hinted=%llu resident_skip=%llu direct_skip=%llu errors=%llu\n",
                (unsigned long long)lookups,(unsigned long long)waits,(unsigned long long)requests,
                (unsigned long long)issued_bytes,(unsigned long long)skipped_bytes,(unsigned long long)direct_bytes,
                (unsigned long long)errors.load());
        }
        if(mode!=NONE&&!spans.empty()){
            if(workers.empty()){
                if(mode==FIRST)for(auto & r:spans)r.size=std::min(stride,r.size);
                if(!hint||!hint(GetCurrentProcess(),spans.size(),spans.data(),0))++errors;
            }else{
                {std::lock_guard<std::mutex> lock(mu);next=0;running=(int)workers.size();++epoch;}
                start.notify_all();
                if(mode!=ASYNC)join();
            }
        }
        if(detail){cur.hint=now();cur.f2=faults();}
    }
    void uploaded(size_t bytes){if(detail){cur.upload=now();cur.bytes=bytes;cur.f3=faults();}}
    void finish(){if(detail)cur.end=now();}
};
