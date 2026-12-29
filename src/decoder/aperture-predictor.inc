// Aperture: one dispatch ahead. Process-local only. No writes to model tensors,
// router IDs, scores, arithmetic, KV, or sampled tokens. See experiments README.
struct aperture_prefetch {
    struct span { const uint8_t * ptr; size_t bytes; };
    struct batch {
        span ranges[12];
        unsigned count = 0;
        uint64_t generation = 0;
        bool host = false;
        void append(const uint8_t * p, size_t n) {
            if (count < 12 && n) ranges[count++] = {p,n};
        }
    };
    std::thread thread;
    std::mutex mu;
    std::condition_variable cv;
    std::atomic<uint64_t> generation{0}, bytes{0}, issued{0}, fail{0};
    batch next{};
    bool closing = false;

    void loop() {
#if defined(_WIN32)
        SetThreadPriority(GetCurrentThread(), THREAD_PRIORITY_BELOW_NORMAL);
        struct memrange { void * addr; SIZE_T length; };
        using prefetch_t = BOOL (WINAPI *)(HANDLE, ULONG_PTR, memrange *, ULONG);
        auto hint = reinterpret_cast<prefetch_t>(GetProcAddress(GetModuleHandleW(L"kernel32.dll"),"PrefetchVirtualMemory"));
#endif
        for (;;) {
            batch task;
            {
                std::unique_lock<std::mutex> lk(mu);
                cv.wait(lk,[&]{return closing || next.count;});
                if (closing) return;
                task = next;
                next.count = 0;
            }
            if (generation.load(std::memory_order_relaxed) != task.generation) continue;
            ++issued;
            for (unsigned i = 0; i < task.count; ++i) {
                const auto & r = task.ranges[i];
                if (generation.load(std::memory_order_relaxed) != task.generation) break;
#if defined(_WIN32)
                if (!task.host) {
                    memrange block{const_cast<uint8_t *>(r.ptr), r.bytes};
                    if (hint && hint(GetCurrentProcess(), 1, &block, 0)) bytes += r.bytes;
                    else ++fail;
                    continue;
                }
#endif
#if defined(_M_X64) || defined(__x86_64__)
                // Host cache hints only on the memory-resident path. Throttle in 16 KiB slices.
                size_t j = 0;
                for (; j < r.bytes; j+=64) {
                    if ((j & 16383)==0 && generation.load(std::memory_order_relaxed)!=task.generation) break;
                    _mm_prefetch(reinterpret_cast<const char *>(r.ptr+j), _MM_HINT_T2);
                }
                bytes += j;
#else
                ++fail;
#endif
            }
        }
    }
    void send(batch & b) {
        if (!b.count) return;
        if (!thread.joinable()) {
            try { thread = std::thread(&aperture_prefetch::loop,this); }
            catch (const std::system_error &) { ++fail; return; }
        }
        b.generation = generation.load();
        std::unique_lock<std::mutex> lk(mu,std::try_to_lock);
        if (!lk.owns_lock()) return;
        next = b; // newest request only, no queue buildup
        lk.unlock();
        cv.notify_one();
    }
    void stop() {
        if (!thread.joinable()) return;
        ++generation;
        { std::lock_guard<std::mutex> lk(mu); closing=true; }
        cv.notify_one();
        thread.join();
    }
    ~aperture_prefetch() {stop();}
};

struct aperture_predictor {
    // One matrix per observed directed edge. Edges are logical layers. Cache
    // residency is looked up via physical owners, including looped weights.
    struct edge {
        int target = -1;
        int width = 0;
        std::vector<uint16_t> counts;
        std::vector<float> coefficients;
        std::vector<uint32_t> seen;
        uint64_t examples = 0;
        void learn(int to,int n,int k,const int32_t * src,const int32_t * dst,size_t size,bool residual) {
            if (target != to || width != n) {
                if (target >= 0) return; // never relearn a different edge on an interrupted graph
                target=to; width=n;
                if (residual) coefficients.assign(size_t(n)*n,0.0f);
                else {
                    counts.assign(size_t(n)*n,0);
                    seen.assign(n,0);
                }
            }
            for (size_t t=0;t<size;t+=k) {
                if (residual) {
                    // Normalized least-mean-squares on the multi-hot input. Grade the
                    // prior guesses first. No gradient is applied to model parameters.
                    float error[256]={};
                    for (int i=0;i<k;++i) error[dst[t+i]]=1.0f;
                    for (int i=0;i<k;++i) {
                        const float * row=coefficients.data()+size_t(src[t+i])*n;
                        for (int j=0;j<n;++j) error[j]-=row[j];
                    }
                    const float gain=0.4f/k;
                    for (int j=0;j<n;++j) error[j]*=gain;
                    for (int i=0;i<k;++i) {
                        float * row=coefficients.data()+size_t(src[t+i])*n;
                        for (int j=0;j<n;++j) row[j]+=error[j];
                    }
                    ++examples;
                    continue;
                }
                for (int i=0;i<k;++i) {
                    const int from=src[t+i];
                    uint16_t * row=counts.data()+size_t(from)*n;
                    if (++seen[from] >= 8192) {
                        for (int e=0;e<n;++e) row[e] >>= 1;
                        seen[from] >>= 1;
                    }
                    for (int j=0;j<k;++j) ++row[dst[t+j]];
                }
                ++examples;
            }
        }
    };
    enum kind { OFF, OBSERVE, L3, PAGES, RETAIN, BOTH, ADMIT };
    kind mode = OFF;
    bool normalized = false, residual = false;
    int hints=1;
    bool live = std::getenv("APERTURE_LIVE") != nullptr;
    size_t max_bytes = 0;
    int min_score = 0;
    std::vector<edge> edges;
    std::vector<int32_t> prev;
    int last=-1, last_k=0, last_width=0;
    int target=-1, guesses[2]={-1,-1};
    int selected[4]={-1,-1,-1,-1};
    uint64_t dispatch=0, comparisons=0, proposed=0, correct=0, kept=0, keep_hits=0, scheduled=0, schedule_hits=0;
    int n_scheduled=0;
    aperture_prefetch worker;
    aperture_predictor() {
        const char * v=std::getenv("APERTURE_POLICY");
        if (!v) return;
        std::string name(v);
        if (name=="shadow" || name=="hostshadow") mode=OBSERVE;
        if (name=="l3" || name=="l3full") mode=L3;
        if (name=="host" || name=="host2" || name=="pages" || name=="pages2" || name=="gate") mode=PAGES;
        if (name=="retain" || name=="norm") mode=RETAIN;
        if (name=="both") mode=BOTH;
        if (name=="admit") mode=ADMIT;
        if (name=="l3full" || name=="pages2" || name=="host2") hints=2;
        if (name=="l3") max_bytes=512*1024;
        if (name=="gate") { normalized=true; min_score=400; }
        if (name=="norm") normalized=true;
        if (name=="delta"||name=="deltaram"||name=="deltapages"||name=="deltagate") {
            residual=true;
            mode=name=="delta" ? OBSERVE : name=="deltaram" ? L3 : PAGES;
            if (mode==L3) max_bytes=512*1024;
            if (name=="deltagate") min_score=450;
        }
        if (mode!=OFF) LLAMA_LOG_WARN("APERTURE policy=%s hints=%d\n",v,hints);
    }
    void report() const {
        LLAMA_LOG_WARN("APERTURE events=%llu tested=%llu proposed=%llu correct=%llu resident=%llu resident_hits=%llu scheduled=%llu scheduled_hits=%llu issued=%llu hint_bytes=%llu failures=%llu\n",
            (unsigned long long)dispatch,(unsigned long long)comparisons,(unsigned long long)proposed,
            (unsigned long long)correct,(unsigned long long)kept,(unsigned long long)keep_hits,
            (unsigned long long)scheduled,(unsigned long long)schedule_hits,(unsigned long long)worker.issued.load(),
            (unsigned long long)worker.bytes.load(),(unsigned long long)worker.fail.load());
    }
    // Called AFTER the router has selected the actual ids. Only scores the previous
    // dispatch's predictions, then trains using the pair now fully observed.
    void train(int layer,int count,int k,int n, const std::vector<int32_t> & ids) {
        if (mode==OFF) return;
        ++worker.generation;
        ++dispatch;
        if (target==layer && ids.size()==size_t(k)) {
            ++comparisons;
            auto hit=[&](int e){return std::find(ids.begin(),ids.end(),e)!=ids.end();};
            for (int i=0;i<2;++i) if (guesses[i]>=0) {
                ++proposed;correct+=hit(guesses[i]);
                if (i<n_scheduled) {++scheduled; schedule_hits+=hit(guesses[i]);}
            }
            for (int e:selected) if (e>=0) {++kept;keep_hits+=hit(e);}
            // Optional visual samples carry the prediction and its following dispatch together.
            // No token text, prompt data or model values are serialized.
            if (live && comparisons % (n==256?4:32)==0 && k==8) {
                LLAMA_LOG_WARN("APERTURE_FRAME step=%llu layer=%d width=%d guess=%d,%d actual=%d,%d,%d,%d,%d,%d,%d,%d proposed=%llu correct=%llu scheduled=%llu useful=%llu hinted=%llu errors=%llu\n",
                    (unsigned long long)dispatch, layer,n,guesses[0],guesses[1],
                    ids[0],ids[1],ids[2],ids[3],ids[4],ids[5],ids[6],ids[7],
                    (unsigned long long)proposed,(unsigned long long)correct,
                    (unsigned long long)scheduled,(unsigned long long)schedule_hits,
                    (unsigned long long)worker.bytes.load(),(unsigned long long)worker.fail.load());
            }
        }
        target=-1; n_scheduled=0;
        if (dispatch%128==0) report();
        if (count<=0 || count>128 || n>256 || n<1 || k<1 || k>16 ||
            layer<0 || layer>=count || ids.size()%k!=0 || ids.size()>size_t(k)*32 ||
            std::any_of(ids.begin(),ids.end(),[&](int e){return e<0 || e>=n;})) {
            last=-1;return;
        }
        if (edges.empty()) edges.resize(count);
        if (size_t(count)!=edges.size()) {last=-1;return;}
        if (last>=0 && last!=layer && k==last_k && n==last_width && prev.size()==ids.size())
            edges[last].learn(layer,n,k,prev.data(),ids.data(),ids.size(),residual);
        prev=ids; last=layer;last_width=n;last_k=k;
    }

    template<class Layers,class Groups>
    void predict(const Layers & layers, Groups & groups) {
        if (mode==OFF || last<0 || prev.size()!=size_t(last_k)) return;
        const edge & model=edges[last];
        if (model.target<0 || model.examples<4 || last_width!=model.width) return;
        const auto & layer=layers[model.target];
        if (layer.ig<0 || layer.cache_owner<0) return;
        auto & cache=groups[layer.ig].lru;
        const int n=model.width;
        if (cache.n_expert!=n || !cache.slot_map[layer.cache_owner]) return;
        const int32_t * slots=cache.slot_map[layer.cache_owner];
        float score[256]={};
        for (int x:prev) {
            if (residual) {
                const float * coeff=model.coefficients.data()+size_t(x)*n;
                for (int i=0;i<n;++i) score[i]+=coeff[i];
                continue;
            }
            const uint16_t * row=model.counts.data()+size_t(x)*n;
            if (normalized) {
                const uint32_t factor=65536u/(8+model.seen[x]);
                for (int i=0;i<n;++i) score[i]+=row[i]*factor;
            } else {
                for (int i=0;i<n;++i) score[i]+=row[i];
            }
        }
        target=model.target;
        std::fill(guesses,guesses+2,-1);
        std::fill(selected,selected+4,-1);
        for (int i=0;i<n;++i) {
            if (!(score[i]>0.0f)) continue;
            const bool resident=slots[i]>=0 && slots[i]<cache.n_slots;
            int * top=resident ? selected : guesses;
            int left=i;
            for (int j=0;j<(resident?4:2) && left>=0;++j)
                if (top[j]<0 || score[left]>score[top[j]]) std::swap(top[j],left);
        }
        if (mode==RETAIN || mode==BOTH || mode==ADMIT) {
            for (int i=3;i>=0;--i) {
                const int e=selected[i];
                if (e<0) continue;
                int s=slots[e];
                // Reorder existing valid entries only. The normal planner still protects
                // every current selection and chooses/stages all real misses.
                cache.move(s,std::min(moe_cache_lru::n_class-1,cache.class_of(cache.key_of[s])+1));
            }
        }
        if (mode==ADMIT) {
            cache.favor_layer=layer.cache_owner;
            cache.favor[0]=guesses[0];cache.favor[1]=guesses[1];
        }
        if (mode!=L3 && mode!=PAGES && mode!=BOTH) return;
        aperture_prefetch::batch b{};
        b.host=mode==L3;
        for (int j=0;j<hints;++j) {
            int e=guesses[j];
            if (e<0 || (normalized && score[e]*1000.0f<min_score*float(last_k)*65536.0f)
                    || (residual && score[e]*1000.0f<min_score)) break;
            for (const ggml_tensor * w:layer.experts) {
                if (!w || !w->data || !w->buffer || w->ne[2]!=n || !ggml_backend_buffer_is_host(w->buffer)) continue;
                size_t len=w->nb[2];
                if (len==0 || size_t(e+1)>ggml_nbytes(w)/len) continue;
                b.append(static_cast<const uint8_t *>(w->data)+size_t(e)*len,max_bytes?std::min(len,max_bytes):len);
            }
            if (b.count) ++n_scheduled;
        }
        worker.send(b);
    }
};
