"""Add a bounded top-score softmax to the pinned server. No sampler changes."""
import sys
from pathlib import Path
directory=Path(sys.argv[1])/'tools/server'
context=directory/'server-context.cpp'
s=context.read_text(encoding='utf8')
if 'APERTURE_FAST_SCORES' in s: sys.exit(0)
anchor='std::vector<llama_token_data> cur = get_token_probabilities(ctx_tgt, idx, n_probs_request);'
assert s.count(anchor)==1
begin=s.index(anchor)
end=s.index('// set probability for top n_probs tokens',begin)
original=s[begin:end]
assert 'result.prob = cur[i].p;' in original and original.count('result.')==2
new="""static const bool score_fast = [] {
                const char * flag = std::getenv("APERTURE_FAST_SCORES");
                return flag && std::string(flag) == "1";
            }();
            std::vector<llama_token_data> cur;
            if (score_fast && n_probs_request > 0 && n_probs_request <= 32 &&
                    std::fegetround() == FE_TONEAREST) {
                // Scratch belongs to this thread only. Never retain pointers to the decoder.
                static thread_local std::vector<llama_token_data> scratch;
                const auto * logits = llama_get_logits_ith(ctx_tgt, idx);
                const auto * ids = llama_get_sampled_candidates_ith(ctx_tgt, idx);
                const int count = llama_get_sampled_logits_count_ith(ctx_tgt, idx);
                scratch.resize(count);
                if (ids) {
                    for (int i = 0; i < count; ++i) {
                        scratch[i] = {ids[i], logits[i], 0.0f};
                    }
                } else {
                    for (int i = 0; i < count; ++i) {
                        scratch[i] = {i, logits[i], 0.0f};
                    }
                }
                cur = aperture_scores(scratch, n_probs_request, result.tok, result.prob);
            } else {
                cur = get_token_probabilities(ctx_tgt, idx, n_probs_request);
                for (const auto & token : cur) {
                    if (token.id == result.tok) {
                        result.prob = token.p;
                        break;
                    }
                }
            }
            const size_t n_probs = std::min(cur.size(), n_probs_request);

            """
helper="""#include <cfenv>
#include <cmath>
// Keep the ordinary partial_sort (including ties) and float accumulation order.
// Only the requested scores and the actual selected token leave this function.
static std::vector<llama_token_data> aperture_scores(
        std::vector<llama_token_data> & data, size_t k, llama_token selected, float & probability) {
    static_assert(std::numeric_limits<float>::is_iec559 && std::numeric_limits<float>::digits == 24);
    k = std::min(data.size(), k);
    if (k == 0) { return {}; }
    std::partial_sort(data.begin(), data.begin() + k, data.end(),
        [](const llama_token_data & a, const llama_token_data & b) { return a.logit > b.logit; });
    const float peak = data.front().logit;
    float total = 0.0f;
    bool found = false;
    float weight = 0.0f;
    for (size_t i = 0; i < k; ++i) {
        auto & t = data[i];
        t.p = expf(t.logit - peak);
        total += t.p;
        if (!found && t.id == selected) {
            found = true;
            weight = t.p;
        }
    }
    // For finite peak, total >= 1. exp(-17) < 2^-24, half the minimum
    // float step above 1. With round-to-nearest those additions cannot
    // change total. The selected token can still need its exact tiny weight.
    for (size_t i = k; i < data.size(); ++i) {
        const auto & t = data[i];
        const float delta = t.logit - peak;
        if (!(delta < -17.0f)) {
            total += expf(delta);
        }
        if (!found && t.id == selected) {
            found = true;
            weight = expf(delta);
        }
    }
    if (found) { probability = weight / total; }
    std::vector<llama_token_data> top(data.begin(), data.begin() + k);
    for (auto & t : top) { t.p /= total; }
    return top;
}

"""
anchor='struct server_slot;'
assert s.count(anchor)==1
context.write_text(s.replace(original,new).replace(anchor,helper+anchor),encoding='utf8')
