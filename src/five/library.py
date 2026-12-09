"""The knowledge library (design/knowledge-library.md, ADR-001): long-form
know-how as markdown files in `<workspace>/library/<id>.md`, with a metadata
index in the state store's kv table. Facts stay in kv `memory/*`; the library
is only for documents too big or too structured for kv.

Files are the source of truth; the index is derived (rebuilt at startup and
after every write/delete) and feeds listing metadata and the self-block doc
count. Search and list read the files directly.
"""

import re
from pathlib import Path

from .state.store import Store

LIBRARY_DIR = "library"

ID_RE = re.compile(r"[a-z0-9][a-z0-9_.-]*")
WORD_RE = re.compile(r"[a-z0-9]+")

# library_write content cap: bounded so index metadata and later reads stay sane.
WRITE_CAP_CHARS = 100_000

# id -> (title, tags, body), seeded on first run only.
DEFAULT_DOCS: dict[str, tuple[str, str, str]] = {
    "concepts": (
        "The concept map: what lives where",
        "concepts,map,orientation",
        """One concept, one home, one access path.

- library/ (this directory, `library_*` tools): know-how — guides, skills, procedures. The "how".
- memory (kv `memory/*`, `memory_list` / `memory_search`): facts — the "what". Durable across conversations.
- context: this conversation — short-term memory, in the prompt, folded into a summary on overflow. Facts that must outlive it go to memory, never here.
- pages/: cached fetched pages — evidence for verification.
- tools: capabilities, called directly; new ones via `define_tool` + human approval.
- journal: what happened (append-only events) — history.
- self-model: `## Self` block in the prompt — identity and learned lessons.

A doc never stores a fact that belongs in memory; a memory never stores a
guide that belongs here. When unsure, write a doc pointing at the memory
key, not a copy.""",
    ),
    "define-tool": (
        "How to create a new tool (define_tool)",
        "tools,self-modification,define_tool",
        """Use `define_tool` to add a capability. The tool is Python: its `tool.py`
reads a JSON object on stdin and writes its result to stdout; exit 0 = ok,
non-zero = error (the error text becomes your observation).

Flow: `define_tool` stages the source, trials it on a copy of the workspace,
and returns an approval id. A human must approve it (Approvals in the UI or
POST /api/v1/approvals/{id}) before it becomes callable. Refused trials never
activate. Runtime containers get no network; declare extra packages in
`requirements` (installed at build time, which may use the network).

Keep tools small and single-purpose. After approval, call the tool by name
with JSON arguments. If a trial fails, read the error, fix the source, and
define again.""",
    ),
    "memory": (
        "Long-term memory (memory_list / memory_search)",
        "memory,facts,kv",
        """Facts that must survive the conversation live in the kv store under
`memory/`. Use `memory_search` (query) to find them, `memory_list` to
browse, and `memory_write` to store a new fact yourself. Compaction and the reflect process write here automatically. Prefer
writing a durable fact over re-deriving it: decisions made, user preferences,
file locations of important work.""",
    ),
    "verification": (
        "Verifying claims against sources",
        "verification,facts,evidence",
        """A claim is only trustworthy if code can check it. `fetch_url` caches every
page under `pages/`. To verify a claim: fetch (or read the cached) source,
quote the exact sentence containing the claim's numbers, and check the numbers
match. Only verified claims go into outputs; everything else is labelled
unverified. Never mark your own output as verified.""",
    ),
}


def library_dir(workspace: Path) -> Path:
    return workspace / LIBRARY_DIR


def _doc_files(workspace: Path) -> list[Path]:
    d = library_dir(workspace)
    if not d.is_dir():
        return []
    return sorted((p for p in d.glob("*.md") if p.is_file()), key=lambda p: p.stem)


def _parse_meta(text: str, stem: str) -> tuple[str, str, int]:
    title = next((l[2:].strip() for l in text.splitlines() if l.startswith("# ")), stem)
    tags = next((l[5:].strip() for l in text.splitlines() if l.startswith("tags:")), "")
    return title, tags, len(text)


# -- index (kv) --


def rebuild_index(workspace: Path, store: Store) -> int:
    """Scan library/*.md, upsert `library/<id>/*` keys, drop keys of deleted
    files. Returns the doc count."""
    seen = set()
    for p in _doc_files(workspace):
        title, tags, chars = _parse_meta(p.read_text(errors="replace"), p.stem)
        store.kv_set(f"library/{p.stem}/title", title)
        store.kv_set(f"library/{p.stem}/tags", tags)
        store.kv_set(f"library/{p.stem}/chars", str(chars))
        seen.add(p.stem)
    for key in store.kv_list("library/"):
        doc_id = key.split("/")[1] if key.count("/") >= 2 else ""
        if doc_id and doc_id not in seen:
            store.kv_delete_prefix(f"library/{doc_id}/")
    store.kv_set("library/indexed_at", _now())
    return len(seen)


def index_vectors(workspace: Path, store: Store, embedder) -> int:
    """Embed every doc body and store `library/<id>/vec` (JSON). Returns the
    number indexed. `embedder` is any object with embed(texts) (see llm/embed)."""
    import json as _json

    files = _doc_files(workspace)
    if not files:
        return 0
    vecs = embedder.embed([p.read_text(errors="replace")[:4000] for p in files])
    for p, v in zip(files, vecs):
        store.kv_set(f"library/{p.stem}/vec", _json.dumps(v))
    return len(files)


def _vec(store: Store, doc_id: str) -> list[float] | None:
    import json as _json

    raw = store.kv_get(f"library/{doc_id}/vec")
    if not raw:
        return None
    try:
        return _json.loads(raw)
    except ValueError:
        return None


def search_docs_vector(workspace: Path, store: Store, query: str, embedder, limit: int = 10) -> list[dict]:
    """Hybrid search: 0.7 * cosine over `library/<id>/vec` + 0.3 * normalized
    word score. Falls back to pure word search when no vectors are indexed."""
    from .llm.embed import cosine

    qv = embedder.embed([query])[0]
    word = {h["id"]: h["score"] for h in search_docs(workspace, query, limit=1000)}
    max_word = max(word.values()) if word else 1
    scored = []
    for p in _doc_files(workspace):
        v = _vec(store, p.stem)
        cos = cosine(qv, v) if v else 0.0
        w = (word.get(p.stem, 0) / max_word) if word else 0.0
        score = 0.7 * cos + 0.3 * w
        scored.append({"id": p.stem, "score": round(score, 4), "snippet": ""})
    scored.sort(key=lambda h: -h["score"])
    out = [h for h in scored if h["score"] > 0][:limit]
    return out or search_docs(workspace, query, limit)


def doc_count(store: Store) -> int:
    return sum(1 for k in store.kv_list("library/") if k.count("/") == 2 and k.endswith("/title"))


def _now() -> str:
    from .state.journal import utcnow

    return utcnow()


# -- read / search / list --


def list_docs(workspace: Path) -> list[dict]:
    out = []
    for p in _doc_files(workspace):
        title, tags, chars = _parse_meta(p.read_text(errors="replace"), p.stem)
        out.append({"id": p.stem, "title": title, "tags": tags, "chars": chars})
    return out


def search_docs(workspace: Path, query: str, limit: int = 10) -> list[dict]:
    words = set(WORD_RE.findall(query.lower()))
    if not words:
        return []
    hits = []
    for p in _doc_files(workspace):
        text = p.read_text(errors="replace")
        low = text.lower()
        hay_title = WORD_RE.findall(low.split("\n", 1)[0])
        hay_tags = WORD_RE.findall(next((l[5:] for l in text.splitlines() if l.startswith("tags:")), ""))
        hay_body = WORD_RE.findall(low)
        score = 3 * sum(hay_title.count(w) for w in words) + 2 * sum(hay_tags.count(w) for w in words) + sum(hay_body.count(w) for w in words)
        if score:
            m = re.search(r"\S*" + re.escape(max(words, key=len)) + r"\S*", text, re.IGNORECASE)
            snippet = (text[max(0, m.start() - 60): m.end() + 60].replace("\n", " ").strip() if m else "")
            hits.append({"id": p.stem, "score": score, "snippet": snippet})
    return sorted(hits, key=lambda h: -h["score"])[:limit]


def read_doc(workspace: Path, doc_id: str) -> str:
    if not ID_RE.fullmatch(doc_id):
        raise ValueError(f"invalid library id {doc_id!r}")
    path = library_dir(workspace) / f"{doc_id}.md"
    if not path.is_file():
        raise ValueError(f"no library document {doc_id!r} — use library_list to see what exists")
    return path.read_text(errors="replace")


# -- write / delete / seed --


def write_doc(workspace: Path, store: Store, doc_id: str, content: str, overwrite: bool = False,
              embedder=None) -> str:
    if not ID_RE.fullmatch(doc_id):
        raise ValueError(f"invalid library id {doc_id!r}")
    if len(content) > WRITE_CAP_CHARS:
        raise ValueError(f"content is at most {WRITE_CAP_CHARS} characters")
    path = library_dir(workspace) / f"{doc_id}.md"
    if path.exists() and not overwrite:
        raise ValueError(f"library/{doc_id}.md exists — pass overwrite to replace it")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content)
    rebuild_index(workspace, store)
    if embedder is not None:
        import json as _json

        store.kv_set(f"library/{doc_id}/vec", _json.dumps(embedder.embed([content[:4000]])[0]))
    return f"wrote library/{doc_id}.md ({len(content)} chars)"


def delete_doc(workspace: Path, store: Store, doc_id: str) -> str:
    if not ID_RE.fullmatch(doc_id):
        raise ValueError(f"invalid library id {doc_id!r}")
    path = library_dir(workspace) / f"{doc_id}.md"
    if not path.is_file():
        raise ValueError(f"no library document {doc_id!r}")
    path.unlink()
    rebuild_index(workspace, store)
    return f"deleted library/{doc_id}.md"


def seed_library(workspace: Path) -> None:
    """Write the built-in guides, but only when the library is empty."""
    d = library_dir(workspace)
    if d.is_dir() and any(d.glob("*.md")):
        return
    d.mkdir(parents=True, exist_ok=True)
    for doc_id, (title, tags, body) in DEFAULT_DOCS.items():
        (d / f"{doc_id}.md").write_text(f"# {title}\ntags: {tags}\n\n{body}\n")


def prune_memory(store: Store, keep: int = 200) -> dict:
    """Memory hygiene: drop exact-duplicate facts and cap the count (newest
    keys kept). Returns what was removed."""
    mems = store.kv_list("memory/")
    seen: dict[str, str] = {}
    dups = []
    for key in sorted(mems):
        if mems[key] in seen:
            dups.append(key)
        else:
            seen[mems[key]] = key
    for key in dups:
        store.kv_delete_prefix(key)
    remaining = sorted(store.kv_list("memory/"))
    excess = remaining[:-keep] if len(remaining) > keep else []
    for key in excess:
        store.kv_delete_prefix(key)
    return {"duplicates": len(dups), "evicted": len(excess)}
