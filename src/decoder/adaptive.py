"""Apply after checkpoint_patch.py, on pinned source only."""
from pathlib import Path
import sys
file = Path(sys.argv[1]) / 'tools/server/server-context.cpp'
s = file.read_text(encoding='utf8')
def replace(old,new):
    global s
    if s.count(old)!=1: raise RuntimeError(old)
    s=s.replace(old,new)
if 'APERTURE_ADAPTIVE' in s: sys.exit(0)
replace('struct server_slot {','''struct server_slot {
    int32_t edit_target = -1;''')
replace('int n_past = 0;', '''int n_past = 0;
                        slot.edit_target = -1;''')
anchor='n_past   = reuse.n_past;'
replace(anchor,anchor+'''
                                // After rollback, learn where this revision diverged. Only suggest
                                // a snapshot. The existing cache validation still chooses all restores.
                                static const bool adaptive = [] {
                                    const auto on = [](const char * key) {
                                        const char * v = std::getenv(key);
                                        return v && std::string(v) == "1";
                                    };
                                    return on("APERTURE_EDIT_CHECKPOINTS") && on("APERTURE_ADAPTIVE");
                                }();
                                if (adaptive && slots.size() == 1 && n_ubatch > 0 &&
                                        slot.task->type == SERVER_TASK_TYPE_COMPLETION &&
                                        !slot.task->is_parent() && !slot.task->is_child() &&
                                        slot.can_split() && !slot.can_speculate() &&
                                        !input_tokens.has_mtmd && slot.lora.empty() &&
                                        n_prefix - n_past >= 2 * n_ubatch &&
                                        n_prefix >= 512 && n_prefix + 4 + n_ubatch < slot.task->n_tokens()) {
                                    slot.edit_target = n_past + (n_prefix - n_past) / n_ubatch * n_ubatch;
                                }''')
anchor='// break at the last user message, or at user messages at least min step past the last checkpoint'
replace(anchor,'''// End this logical batch only at a complete physical microbatch.
                        if (do_checkpoint && slot.prompt.n_tokens() == slot.edit_target) {
                            if ((batch.size() - n_tokens_prev) % n_ubatch == 0) {
                                break;
                            }
                            slot.edit_target = -1;
                        }

                        '''+anchor)
replace('is_last_user_message || near_prompt_end ||','''is_last_user_message || near_prompt_end ||
                            (n_tokens_start == slot.edit_target && n_tokens_start > slot.prompt.checkpoints.back()->n_tokens) ||''')
file.write_text(s,encoding='utf8')
