"""Apply after Stride. Live, single-token cache admission for the pinned runtime."""
from pathlib import Path
import sys
file=Path(sys.argv[1])/'src/llama-moe-cache.cpp'
s=file.read_text(encoding='utf8')
def change(a,b):
    global s
    if s.count(a)!=1:raise ValueError((a,s.count(a)))
    s=s.replace(a,b)
change('    int32_t n_filled = 0;', '''    // A bank spans several physical layers. Retain the last 32 single-token
    // visits per layer. Distinct keys only, including those computed on CPU.
    enum class mode { off, direct, window, decay, hybrid };
    const static inline mode policy=[]{
        const char * v=std::getenv("APERTURE_FLOW");
        if(v && !strcmp(v,"window")) return mode::window;
        if(v && !strcmp(v,"decay")) return mode::decay;
        if(v && !strcmp(v,"hybrid")) return mode::hybrid;
        if(v && !strcmp(v,"direct")) return mode::direct;
        return mode::off;
    }();
    struct window32 {
        std::array<std::vector<int32_t>,32> ring;
        size_t next=0;
        void record(std::vector<uint8_t> & counts,int32_t base,const std::vector<int32_t> & selected) {
            auto & row=ring[next++%32];
            for(int32_t e:row) --counts[base+e];
            row=selected;
            for(int32_t e:row) ++counts[base+e];
        }
    };
    std::vector<window32> recent;
    std::vector<uint8_t> counts;
    size_t flow_veto=0;
    int32_t n_filled = 0;''')
change('        seen.assign(n_expert, 0);','''        seen.assign(n_expert, 0);
        if(policy==mode::window || policy==mode::hybrid) {
            recent.resize(n_layer);
            counts.assign(crf.size(),0);
        }''')
change('int32_t n_zero, F && n_cpu,','int32_t n_zero, bool allow_gate, F && n_cpu,')
change('n_used, n_zero, n_cpu, fills','n_used, n_zero, share_q>0 && share_q<65536, n_cpu, fills')
change('        const size_t n_c = std::min(n_cpu(misses.size()), misses.size());\n        if (n_c > 0) {','''        size_t n_c = std::min(n_cpu(misses.size()), misses.size());
        const bool one = n_tokens==1 && n_used<=n_zero && n_ids==(size_t)n_used;
        const bool track = one && !recent.empty();
        // The carry is paid once. Only consider a single budgeted replacement,
        // never an extra upload. CPU gets a distinct zero slot for each reject.
        const bool gate = one && allow_gate && n_filled==n_slots &&
            misses.size()==n_c+1 && (track || policy==mode::decay);
        if (n_c > 0 || gate) {''')
change('                return crf_a != crf_b ? crf_a < crf_b : a < b;', '''                if(gate && policy==mode::window) {
                    const auto x=counts[make_key(il,a)], y=counts[make_key(il,b)];
                    if(x!=y) return x<y;
                }
                return crf_a != crf_b ? crf_a < crf_b : a < b;''')
change('            token_zero.assign(n_tokens, 0);','''            if(gate) {
                const int32_t cold=key_of[victim(il)], hot=make_key(il,misses.back());
                GGML_ASSERT(cold>=0 && !is_selected(il,cold));
                const bool admit = policy==mode::window ? counts[hot]>counts[cold] :
                    policy==mode::hybrid ? counts[hot]>=counts[cold] && counts[hot]>0 :
                    crf[hot]-1.0f > decayed_crf(key_layer(cold),cold);
                if(!admit) { ++n_c; ++flow_veto; }
            }
            if(one && policy!=mode::off) {
                // One token uses every distinct miss. Its first free zero
                // is always the next integer in the upstream sorted order.
                for(size_t i=0;i<n_c;++i) {
                    const auto e=misses[i];
                    slots[e]=n_slots+(int32_t)i;
                    cpu.push_back({e,slots[e]});
                }
                misses.erase(misses.begin(),misses.begin()+n_c);
            } else {
            token_zero.assign(n_tokens, 0);''')
change('            misses.erase(misses.begin(), misses.begin() + n_keep);\n        }','''            misses.erase(misses.begin(), misses.begin() + n_keep);
            }
        }
        if(track) recent[il].record(counts,make_key(il,0),uniq);''')
change('        st.bytes  += bytes;', '''        st.bytes  += bytes;
        static const bool stats=std::getenv("APERTURE_FLOW_STATS")!=nullptr;
        if(stats && n_tokens==1) {
            ++flow_calls; flow_hits+=n_hit; flow_cpu+=cpu.size(); flow_bytes+=bytes; flow_fills+=fills.size();
            if(flow_calls%256==0) {
                size_t veto=0;
                for(const auto & grp:groups) veto+=grp.lru.flow_veto;
                LLAMA_LOG_WARN("flow calls=%zu hits=%zu cpu=%zu fills=%zu bytes=%zu veto=%zu\\n",
                    flow_calls,flow_hits,flow_cpu,flow_fills,flow_bytes,veto);
            }
        }''')
change('    int32_t  n_zero    = 0;', '    size_t flow_calls=0,flow_hits=0,flow_cpu=0,flow_fills=0,flow_bytes=0;\n    int32_t  n_zero    = 0;')
file.write_text(s,encoding='utf8')