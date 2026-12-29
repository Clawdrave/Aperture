"""Pinned llama.cpp b13145 patch. Modifies proposal length only, never the verifier."""
from pathlib import Path
import sys
def patch(source):
    file=source/'common/speculative.cpp'
    original=file.read_text(encoding='utf8')
    start=original.index('struct common_speculative_impl_ngram_mod :')
    end=original.index('\n};',start)
    s=original[start:end]
    def replace(old,new):
        nonlocal s
        if s.count(old)!=1:raise ValueError('Unsupported or already patched ngram implementation')
        s=s.replace(old,new)
    replace('    struct seq_info {','''    const bool aperture_stride = std::getenv("APERTURE_STRIDE") != nullptr;
    const bool aperture_stride_trace = std::getenv("APERTURE_STRIDE_TRACE") != nullptr;
    struct seq_info {
        int stride_cap = 0;''')
    replace('        sinfo.i_last = 0;\n        sinfo.n_draft_last = 0;', '''        sinfo.i_last = 0;
        sinfo.n_draft_last = 0;
        // Confidence belongs to this sequence and this request.
        sinfo.stride_cap = params.n_max;
        if (aperture_stride) {
            sinfo.n_low = 0;
            sinfo.stride_cap = std::min(int(params.n_max), std::max(8, int(params.n_min)));
        }''')
    replace('        result.resize(n + params.n_max);','''        const int cap = aperture_stride && sinfo.stride_cap > 0 ? sinfo.stride_cap : int(params.n_max);
        result.resize(n + cap);''')
    replace('for (int i = 0; i < params.n_max; ++i)', 'for (int i = 0; i < cap; ++i)')
    anchor='            if (f_acc < 0.25) {'
    replace(anchor,'''            if (aperture_stride) {
                const int old = sinfo.stride_cap;
                // Increase only after a fully verified, cap-sized proposal.
                if (n_accepted == sinfo.n_draft_last && int(n_accepted) == old) {
                    sinfo.stride_cap = std::min(int(params.n_max), old + 4);
                } else if (f_acc < 0.75) {
                    sinfo.stride_cap = std::min(int(params.n_max), std::max({1, int(params.n_min), old / 2}));
                }
                if (aperture_stride_trace) {
                    SPC_WRN("stride cap=%d proposed=%zu accepted=%d next=%d\\n", old,
                            sinfo.n_draft_last, int(n_accepted), sinfo.stride_cap);
                }
            }
''' + anchor)
    file.write_text(original[:start]+s+original[end:],encoding='utf8')
if __name__=='__main__':patch(Path(sys.argv[1]))
