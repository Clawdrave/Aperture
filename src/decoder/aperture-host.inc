// Optional callback for the ordinary non-cache, CPU expert placement.
// All top-k IDs used below have already been computed by the real router.
// We never take ownership of an application's existing evaluation callback.
namespace {
struct aperture_host_router {
    struct target_layer { int ig=0; int cache_owner=0; std::vector<ggml_tensor *> experts; };
    struct empty_group { moe_cache_lru lru; };
    std::vector<target_layer> layers;
    std::vector<empty_group> groups;
    std::vector<int32_t> no_slots;
    std::vector<uint8_t> raw;
    std::vector<int32_t> ids;
    int width;
    aperture_predictor predictor;
    explicit aperture_host_router(const llama_model & model) : layers(model.layers.size()),groups(1),width(model.hparams.n_expert) {
        // Host tensors have no device slots. This table has zero resident keys.
        no_slots.assign(width,0);
        groups[0].lru.n_expert=width;
        groups[0].lru.slot_map.push_back(no_slots.data());
        for (size_t il=0;il<layers.size();++il) {
            for (auto * w:llama_moe_cache_layer_experts(model.layers[il])) {
                if (w && w->buffer && ggml_backend_buffer_is_host(w->buffer) && w->ne[2]==width) layers[il].experts.push_back(w);
            }
        }
    }
    ~aperture_host_router() {
        predictor.worker.stop();
        if (predictor.dispatch) predictor.report();
    }
};
}

void * aperture_start_host(const llama_model & model) {
    const char * policy=std::getenv("APERTURE_POLICY");
    if (!policy || (strcmp(policy,"host") && strcmp(policy,"host2") && strcmp(policy,"hostshadow"))) return nullptr;
    if (!model.hparams.n_expert || model.hparams.n_expert>256 || model.layers.size()>128) return nullptr;
    return new aperture_host_router(model);
}
void aperture_stop_host(void * data) { delete static_cast<aperture_host_router *>(data); }

bool aperture_host_eval(ggml_tensor * tensor, bool ask, void * data) {
    auto & state=*static_cast<aperture_host_router *>(data);
    int il=-1;
    if (tensor->type!=GGML_TYPE_I32 || std::strncmp(tensor->name,"ffn_moe_topk-",13) ||
            std::sscanf(tensor->name,"ffn_moe_topk-%d",&il)!=1 || il<0 || il>=(int)state.layers.size() ||
            state.layers[il].experts.empty() || tensor->ne[0]<1 || tensor->ne[0]>16 ||
            tensor->ne[1]<1 || tensor->ne[1]>32 || tensor->ne[2]!=1 || tensor->ne[3]!=1 ||
            tensor->nb[0]!=sizeof(int32_t) || ggml_nbytes(tensor)>1024*1024) return !ask;
    if (ask) return true;
    state.raw.resize(ggml_nbytes(tensor));
    ggml_backend_tensor_get(tensor,state.raw.data(),0,state.raw.size());
    state.ids.resize(ggml_nelements(tensor));
    const int k=(int)tensor->ne[0];
    for (int j=0;j<tensor->ne[1];++j) {
        if (tensor->nb[1]*j+sizeof(int32_t)*k>state.raw.size()) return true;
        memcpy(state.ids.data()+j*k,state.raw.data()+tensor->nb[1]*j,sizeof(int32_t)*k);
    }
    state.predictor.train(il,(int)state.layers.size(),k,state.width,state.ids);
    state.predictor.predict(state.layers,state.groups);
    return true;
}

