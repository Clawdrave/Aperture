// Aperture Lab, opt-in instrumentation for a single text sequence.
#include <cmath>
#include <map>
#include <numeric>
extern "C" __declspec(dllimport) bool aperture_linear_cells(bool reset);

struct aperture_tap {
    bool enabled = false, deep = false;
    int layer = -1, head = 0, selected = -1, step = 0;
    std::vector<std::vector<float>> rows;

    bool atlas=false;
    int atlas_n=0;
    json grid=json::array();
    std::vector<int> sources;
    bool routes = false;
    std::map<int,std::pair<int,std::vector<int>>> routing;
    void reset() {
        routing.clear();
        step = 0;
        rows.clear();
        aperture_linear_cells(true);
    }
    static bool eval(ggml_tensor * t, bool ask, void * data) {
        auto & a = *static_cast<aperture_tap *>(data);
        int il = -1;
        if(a.deep && a.routes && a.step<1024 && std::sscanf(t->name,"ffn_moe_topk-%d",&il)==1 && il>=0) {
            // Only read selected IDs from an argsort view with a known expert axis.
            if (t->type!=GGML_TYPE_I32 || !t->src[0] || t->src[0]->op!=GGML_OP_ARGSORT ||
                t->ne[0]<1 || t->ne[0]>64 || t->ne[1]<1 || t->ne[2]!=1 || t->ne[3]!=1 ||
                t->nb[0]!=sizeof(int) || t->src[0]->ne[0]<t->ne[0] || t->src[0]->ne[0]>1024) return false;
            if(ask)return true;
            int width=(int)t->src[0]->ne[0];
            std::vector<int> ids(size_t(t->ne[0]));
            ggml_backend_tensor_get(t,ids.data(),(t->ne[1]-1)*t->nb[1],ids.size()*sizeof(int));
            for(auto id:ids)if(id<0 || id>=width)return true;
            a.routing[il]={width,std::move(ids)};
            return true;
        }
        if(a.atlas && a.grid.size()<128 && std::sscanf(t->name,"kq_soft_max-%d",&il)==1 && il>=0 &&
           t->type==GGML_TYPE_F32 && t->ne[3]==1 && t->ne[1]==1 && t->ne[2]<=128 &&
           t->ne[0]>=a.atlas_n && t->ne[0]<=8192 && ggml_is_contiguous(t)){
            if(ask)return true;
            std::vector<float> all(size_t(t->ne[0]*t->ne[2]));
            ggml_backend_tensor_get(t,all.data(),0,all.size()*sizeof(float));
            json scores=json::array();
            for(int j=0;j<t->ne[2];j++){
                double mass=0,entropy=0;
                bool ok=true;
                for(int k=0;k<t->ne[0];k++){
                    const float v=all[j*t->ne[0]+k];
                    if(!std::isfinite(v)||v<0||(k>=a.atlas_n && v!=0)){ok=false;break;}
                    if(v>0) entropy-=v*std::log(double(v));
                    mass+=v;
                }
                if(!ok || mass<=0 || mass>1.005)scores.push_back(nullptr);
                else scores.push_back(std::clamp(1.-(entropy/mass+std::log(mass))/std::log(double(std::max(a.atlas_n,2))),0.,1.));
            }
            a.grid.push_back({{"layer",il},{"scores",std::move(scores)}});
            // A false evaluation return would stop the current graph split.
            if((a.layer>=0 && il!=a.layer)||(a.layer<0 && a.selected>=0 && il!=a.selected)||t->ne[2]<=a.head)return true;
        }
        if ((!a.deep && (a.step % 4)) || a.step >= (a.deep ? 1024 : 4096)
            || std::sscanf(t->name,"kq_soft_max-%d",&il)!=1 || il<0
            || (a.layer>=0 && il!=a.layer) || (a.layer<0 && a.selected>=0 && il!=a.selected)
            || t->type!=GGML_TYPE_F32 || t->ne[3]!=1 || t->nb[0]!=sizeof(float)
            || t->ne[0]>16384 || t->ne[1]<1 || t->ne[2]<=a.head) return false;
        if (ask) return true;
        a.selected = il;
        a.rows.clear();
        for(int h=a.head; h<t->ne[2] && h<a.head+(a.deep?4:1); ++h) {
            auto & row = a.rows.emplace_back(size_t(t->ne[0]));
            ggml_backend_tensor_get(t,row.data(),(t->ne[1]-1)*t->nb[1]+h*t->nb[2],row.size()*sizeof(float));
        }
        return true;
    }

    json finish(server_slot & slot) {
        const int n = (int)slot.prompt.tokens.size();
        const int prompt = n-step;
        json out = {{"step",step},{"position",n-1},{"mode",deep?"Microscope":"Live"}};
        // Never persist the full prompt. The client splits these IDs off before storage.
        if (prompt>0 && step<3) {
            std::vector<int> ids;
            for(int i=0;i<prompt;i++) ids.push_back(slot.prompt.tokens[i]);
            out["seed_ids"]=ids;
        }
        std::vector<int> tail;
        for(int i=std::max(0,std::max(prompt,n-8));i<n;i++) tail.push_back(slot.prompt.tokens[i]);
        out["prior"]=tail;
        for(const auto & [il, group]:routing)
            out["routes"].push_back({{"layer",il},{"width",group.first},{"actual",group.second}});
        routing.clear();
        ++step;
        auto captured=std::move(rows);
        rows.clear();
        if (captured.empty() || n<1 || prompt<1) return out;
        if (!aperture_linear_cells(false)) {out["unmapped"]=true;return out;}
        auto piece=[&](int i){
            auto s=common_token_to_piece(slot.ctx_tgt,slot.prompt.tokens[i],true);
            s.resize(validate_utf8(s));
            return s;
        };
        out["layer"]=selected;
        out["query"]=piece(n-1);
        out["prompt_n"]=prompt;
        int h=head;
        for(auto & r:captured) {
            int current=h++;
            if (int(r.size())<n) continue;
            double total=0, prior=0;
            bool ok=true;
            for(int i=0;i<(int)r.size();i++){
                if (!std::isfinite(r[i]) || r[i]<0 || (i>=n && r[i]!=0)) {ok=false;break;}
                if(i<prompt)prior+=r[i];
                total+=r[i];
            }
            if(!ok || total>1.005) continue;
            std::vector<int> idx(n-1);
            std::iota(idx.begin(),idx.end(),0);
            int keep=std::min(n-1,deep?12:6);
            std::partial_sort(idx.begin(),idx.begin()+keep,idx.end(),[&](int x,int y){return r[x]!=r[y]?r[x]>r[y]:x<y;});
            idx.resize(keep);
            idx.push_back(n-1);
            json keys=json::array();
            double shown=0;
            for(int i:idx){
                if(i<n-1 && r[i]<=0)continue;
                keys.push_back({{"i",i},{"text",piece(i)},{"weight",r[i]}});
                shown+=r[i];
            }
            std::vector<double> allocation(8);
            if(int(sources.size())==prompt){
                for(int k=0;k<prompt;k++) allocation[sources[k]]+=r[k];
                allocation[7]=total-prior;
            }else allocation.clear();
            out["heads"].push_back({{"head",current},{"sources",allocation},{"prompt",prior},{"generated",total-prior},
                {"sink",std::max(0.,1.-total)},{"total",total},{"other",std::max(0.,total-shown)},{"keys",keys}});
        }
        return out;
    }
};

