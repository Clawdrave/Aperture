from pathlib import Path

def read(f):return Path(f).read_text(encoding='utf-8-sig')
def save(f,s):Path(f).write_bytes(s.encode('utf8'))
def replace(s,a,b):
    assert s.count(a)==1,(a,s.count(a))
    return s.replace(a,b)
import sys
src = Path(sys.argv[1]) / 'src'
def original(n):
    return read(src / n)
s=original('llama-model-loader.cpp')
s=replace(s,'const size_t prefetch_size = prefetch && use_mmap ? -1 : 0;', '''// Aperture experiment: let Windows fault mapped regions as used. No change to tensor bytes.
            const bool demand = getenv("APERTURE_DEMAND_MAP") != nullptr;
            const size_t prefetch_size = prefetch && use_mmap && !demand ? -1 : 0;
            if (demand) LLAMA_LOG_WARN("APERTURE demand paging on for shard %u\\n", idx);''')
save(src/'llama-model-loader.cpp',s)
s=original('llama-moe-cache.cpp')
s=replace(s,'struct layer {\n        int32_t ig', '''struct layer {
        int32_t cache_owner = -1;
        int32_t ig''')
s=replace(s,'g.lru.slot_map[il] = slots;', '''g.lru.slot_map[il] = slots;
                        auto & cur = layers[il];
                        cur.cache_owner = il;
                        // Only alias identical host weight objects and scales in one bank group.
                        // Leave the graph, per-pass routing, carry, CPU maps and KV state independent.
                        if (getenv("APERTURE_SHARE_EXPERTS") && !cur.experts.empty()) {
                            for (int32_t p : g.layers) {
                                if (p == il) break;
                                const auto & prior = layers[p];
                                if (prior.cache_owner >= 0 && cur.experts == prior.experts && cur.scales == prior.scales) {
                                    cur.cache_owner = prior.cache_owner;
                                    g.lru.slot_map[il] = g.lru.slot_map[prior.cache_owner];
                                    LLAMA_LOG_WARN("APERTURE expert slots %d -> %d\\n", il, cur.cache_owner);
                                    break;
                                }
                            }
                        }''')
s=replace(s,'g.lru.plan(il, ids.data()', 'g.lru.plan(l.cache_owner, ids.data()')
s=replace(s,'ggml_backend_tensor_set_async(backend, dst, l.slot_map->data, 0, ggml_nbytes(l.slot_map));','ggml_backend_tensor_set_async(backend, dst, g.lru.slot_map[il], 0, ggml_nbytes(l.slot_map));')
s=replace(s,'newly_pinned += pins.pin(model, reg, experts, mappings);','''if (!getenv("APERTURE_NO_PIN")) {
                    newly_pinned += pins.pin(model, reg, experts, mappings);
                }''')
s=replace(s,'    struct stats {','    uint64_t aperture_events = 0;\n    const bool aperture_stats = getenv("APERTURE_CACHE_METRICS") != nullptr;\n    struct stats {')
s=replace(s,'        st.bytes  += bytes;', '''        st.bytes  += bytes;
        if (aperture_stats && (++aperture_events % 128 == 0)) {
            LLAMA_LOG_WARN("APERTURE cache lookups=%llu small_hits=%zu small_misses=%zu cpu=%zu uploaded=%zu large_hits=%zu large_misses=%zu\\\\n",
                (unsigned long long) aperture_events, stats_small.hits, stats_small.misses, stats_small.cpu, stats_small.bytes,
                stats_large.hits, stats_large.misses);
        }'''.replace('\\\\n','\\n'))
save(src/'llama-moe-cache.cpp',s)

