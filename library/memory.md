# Durable memory (memory_list / memory_search)
tags: memory,facts,kv

Facts that must survive the conversation are stored in the kv store under
`memory/`. Use `memory_search` (query) to find them and `memory_list` to browse.
Compaction and the reflect process write here automatically. Prefer writing a
durable fact over re-deriving it: decisions made, user preferences, file
locations of important work.
