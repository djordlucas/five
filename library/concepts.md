# The concept map: what lives where
tags: concepts,map,orientation

One concept, one home, one access path.

- library/ (this directory, `library_*` tools): know-how — guides, skills, procedures. The "how".
- memory (kv `memory/*`, `memory_list` / `memory_search`): facts — the "what". Durable across conversations.
- context: this conversation — short-term memory, in the prompt, folded into a summary on overflow. Facts that must outlive it go to memory, never here.
- pages/: cached fetched pages — evidence for verification.
- tools: capabilities, called directly; new ones via `define_tool` + human approval.
- journal: what happened (append-only events) — history.
- self-model: `## Self` block in the prompt — identity and learned lessons.

A doc never stores a fact that belongs in memory; a memory never stores a
guide that belongs here. When unsure, write a doc pointing at the memory
key, not a copy.
