"""Patch the pinned server in a disposable build directory only."""
from pathlib import Path
import sys
src=Path(sys.argv[1])/'tools/server/server-context.cpp'
s=src.read_text(encoding="utf8")
old='if (!is_user_start && !near_prompt_end) {'
new='''// Enable ordinary mid-prompt snapshots on request, without changing
                        // prompt tokens, batch splits, sampling or the sequence rollback rules.
                        static const bool edit_checkpoints = [] {
                            const char * flag = std::getenv("APERTURE_EDIT_CHECKPOINTS");
                            return flag && std::string(flag) == "1";
                        }();
                        if (!edit_checkpoints && !is_user_start && !near_prompt_end) {'''
if new not in s:
    if s.count(old)!=1: raise RuntimeError('Changed server source')
    src.write_text('#include <cstdlib>\n'+s.replace(old,new),encoding="utf8")
