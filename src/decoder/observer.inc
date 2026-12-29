// Bounded recorder. Decoder scheduler is the only producer. Read after decode
// on the server queue. A host fence is available for explicit diagnostics only.
#include <chrono>
struct aperture_dispatch {
    int64_t offset, wait, plan, submit, bytes, fence;
    int layer, tokens, hits, fills, cpu, width, count, slots;
    int selected[32], state[32];
};
#ifdef APERTURE_OBSERVER_SOURCE
static bool observe_cache=std::getenv("APERTURE_OBSERVE")!=nullptr;
static bool time_fence=std::getenv("APERTURE_FENCE")!=nullptr;
static constexpr size_t history_size=1024;
static aperture_dispatch hist[history_size];
static size_t visits=0;
extern "C" __declspec(dllexport) size_t aperture_visits(){return visits;}
static int64_t origin=0;
static int64_t aperture_tick(){
    return std::chrono::duration_cast<std::chrono::microseconds>(
        std::chrono::steady_clock::now().time_since_epoch()).count();
}
extern "C" __declspec(dllexport) size_t aperture_read(aperture_dispatch * dst, size_t max){
    const size_t size=std::min(visits,std::min(max,history_size));
    for(size_t j=0;j<size;j++)dst[j]=hist[(visits-size+j)%history_size];
    const auto total=visits; visits=0; origin=0;
    return total;
}
#else
extern "C" __declspec(dllimport) size_t aperture_read(aperture_dispatch *,size_t);
extern "C" __declspec(dllimport) size_t aperture_visits();
static json aperture_report(){
    std::vector<aperture_dispatch> recent(1024);
    const size_t total=aperture_read(recent.data(),recent.size());
    auto list=json::array();
    for(size_t i=0;i<std::min(total,recent.size());i++){
        const auto & d=recent[i];
        auto states=json::array();
        for(int j=0;j<d.count;j++)states.push_back(json::array({d.selected[j],d.state[j]}));
        list.push_back({{"offset",d.offset},{"wait",d.wait},{"plan",d.plan},{"submit",d.submit},
            {"fence",d.fence},{"bytes",d.bytes},{"layer",d.layer},{"batch",d.tokens},{"hits",d.hits},
            {"fills",d.fills},{"cpu",d.cpu},{"width",d.width},{"states",std::move(states)},{"slots",d.slots}});
    }
    return {{"total",total},{"events",std::move(list)}};
}
#endif