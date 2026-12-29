"""Attach memory placement and host timings to opt-in Replay snapshots."""
from pathlib import Path
import sys
src=Path(sys.argv[1])
header=Path(__file__).with_name("observer.inc").read_text(encoding="utf8")+"\n"
def patch(file,*pairs):
    s=file.read_text(encoding="utf8")
    for a,b in pairs:
        if s.count(a)!=1:raise ValueError((file,a,s.count(a)))
        s=s.replace(a,b)
    file.write_text(s,encoding="utf8")
patch(src/'src/llama-moe-cache.cpp',
      ('#include <vector>','#include <vector>\n#define APERTURE_OBSERVER_SOURCE\n'+header),
      ('        ids.resize(ggml_nelements(sel));','''        const auto start_tick=observe_cache?aperture_tick():0;
        ids.resize(ggml_nelements(sel));'''),
      ('        if (trace != nullptr) {\n            write_trace(il, n_used);','''        const auto route_tick=observe_cache?aperture_tick():0;
        if (trace != nullptr) {
            write_trace(il, n_used);'''),
      ('        // upload the missing experts,','''        const auto plan_tick=observe_cache?aperture_tick():0;
        // upload the missing experts,'''),
      ('        st.bytes  += bytes;', '''        st.bytes  += bytes;
        if(observe_cache){
            const auto completed=aperture_tick();
            int64_t fence=-1;
            if(time_fence && bytes){ggml_backend_synchronize(backend); fence=aperture_tick()-completed;}
            if(!visits)origin=start_tick;
            auto & r=hist[visits++%history_size];
            r.fence=fence; r.offset=start_tick-origin; r.wait=route_tick-start_tick;
            r.plan=plan_tick-route_tick; r.submit=completed-plan_tick;
            r.layer=il; r.tokens=(int)n_tokens; r.hits=(int)n_hit; r.bytes=bytes;
            r.fills=(int)fills.size(); r.cpu=(int)cpu.size();
            r.width=g.lru.n_expert; r.slots=g.lru.n_slots;
            r.count=n_tokens==1 && ids.size()<=32?(int)ids.size():0;
            for(int j=0;j<r.count;j++){
                r.selected[j]=ids[j]; r.state[j]=0;
                for(const auto & f:fills)if(f.expert==ids[j])r.state[j]=1;
                for(const auto & c:cpu)if(c.expert==ids[j])r.state[j]=2;
            }
        }'''))
patch(src/'tools/server/server-context.cpp',
    ('struct aperture_memory {',header+'\nstruct aperture_memory {'),
    ('        return {{"serial",std::to_string(++serial)},{"boundary",boundary},{"pieces",std::move(labels)}};', '''        return {{"serial",std::to_string(++serial)},{"boundary",boundary},{"pieces",std::move(labels)},{"dispatch",aperture_report()}};'''),
    ('            after.clear();','            after.clear();\n            aperture_read(nullptr,0);'))
