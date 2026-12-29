"""Evict the checkpoint whose removal costs the least expected reprocessing."""
from pathlib import Path
import sys
file=Path(sys.argv[1])/'tools/server/server-context.cpp'
s=file.read_text(encoding='utf8')
if 'APERTURE_COVERAGE' in s: sys.exit(0)
a=s.index('// make room for the new checkpoint, if needed')
b=s.index('// replace an existing checkpoint at the same',a)
s=s[:a]+"""// Estimate lost reuse for uniformly distributed edit positions.
            // A snapshot at p saves (p - left) tokens for (right - p) starts.
            auto & cp = slot.prompt.checkpoints;
            auto victim = cp.begin();
            static const bool use_coverage = [] {
                const char * flag = std::getenv("APERTURE_COVERAGE");
                return flag && std::string(flag) == "1";
            }();
            if (use_coverage) {
                int64_t left = 0;
                int64_t loss = std::numeric_limits<int64_t>::max();
                for (auto it = cp.begin(); it != cp.end(); ++it) {
                    const auto next = std::next(it);
                    const int64_t p = (*it)->n_tokens;
                    const int64_t right = next == cp.end() ?
                        slot.prompt.n_tokens() - n_tokens_cur : (*next)->n_tokens;
                    if (p < left || right < p) { victim = cp.begin(); break; }
                    const int64_t cost = (p - left) * (right - p);
                    if (cost < loss) {
                        victim = it;
                        loss = cost;
                    }
                    left = p;
                }
            }
            const auto & cur = **victim;

            """+s[s.index('SLT_WRN(slot, "erasing old context checkpoint',a):b].replace('slot.prompt.checkpoints.erase(slot.prompt.checkpoints.begin());','cp.erase(victim);')+s[b:]
file.write_text(s,encoding='utf8')
