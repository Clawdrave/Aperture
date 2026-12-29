// Apply a bounded, sorted hint ahead of the GPU upload cursor. Filtering
// mirrors load_all_data. Do not prefetch a mapped CPU expert or a lazy embedding.
    struct aperture_upload_ahead {
        std::vector<llama_memory_range> list;
        size_t pos=0, ahead=0, window=0, requests=0, bytes=0;
        int64_t elapsed=0;
        void request(const uint8_t * ptr, size_t length) {
            if (!window || !length) return;
            if (pos<list.size() && ahead < window) {
                llama_memory_ranges batch;
                while(pos<list.size()&&ahead<window) {
                    auto r=list[pos++];
                    batch.push_back(r);
                    ahead+=r.size; bytes+=r.size;
                }
                const int64_t t=ggml_time_us();
                llama_prefetch(std::move(batch));
                elapsed+=ggml_time_us()-t; ++requests;
            }
            ahead=length>=ahead ? 0 : ahead-length;
            (void)ptr;
        }
        ~aperture_upload_ahead() {
            if(requests)LLAMA_LOG_WARN("APQ_LOAD calls=%zu bytes=%zu elapsed_us=%lld\n",requests,bytes,(long long)elapsed);
        }
    } demand_load;
    if (const char * window=std::getenv("APQ_LOAD")) {
        demand_load.window=std::min(512,std::max(0,std::atoi(window)))*size_t(1024)*1024;
        if(demand_load.window && use_mmap){
            for (auto * item : tensors) {
                if(!item->data || lazy.has(item)) continue;
                auto * location=get_weight(ggml_get_name(item));
                if(!location) continue;
                auto & file_mapping=mappings.at(location->idx);
                const auto size=ggml_nbytes(item);
                if(!size||size>size_t(2048)*1024*1024 || location->offs>file_mapping->size() ||
                        size>file_mapping->size()-location->offs) continue;
                auto * ptr=(uint8_t *)file_mapping->addr()+location->offs;
                demand_load.list.push_back({ptr,size});
            }
        }
    }

