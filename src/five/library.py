"""The knowledge library: discoverable documents in `<workspace>/library/`.

A generic mechanism for surfacing knowledge to the agent — facts, skills,
guides. Each document is one markdown file; the id is the file stem. The
model lists or searches the library, reads what looks relevant, and applies
it (e.g. the `define-tool` guide explains how to create tools). Anything
dropped into `library/` becomes discoverable; nothing is hardcoded.

`seed_library` writes the built-in guides only when the directory is empty,
so the person's own documents are never overwritten.
"""

import re
from pathlib import Path

LIBRARY_DIR = "library"

# id -> (title, tags, body). Written on first run only.
DEFAULT_DOCS: dict[str, tuple[str, str, str]] = {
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
        "Durable memory (memory_list / memory_search)",
        "memory,facts,kv",
        """Facts that must survive the conversation are stored in the kv store under
`memory/`. Use `memory_search` (query) to find them and `memory_list` to browse.
Compaction and the reflect process write here automatically. Prefer writing a
durable fact over re-deriving it: decisions made, user preferences, file
locations of important work.""",
    ),
    "verification": (
        "Verifying claims against sources",
        "verification,facts,news",
        """A claim is only trustworthy if code can check it. `fetch_url` caches every
page under `pages/`. To verify a claim: fetch (or read the cached) source,
quote the exact sentence containing the claim's numbers, and check the numbers
match. Only verified claims go into outputs; everything else is labelled
unverified. Never mark your own output as verified.""",
    ),
}

_WORD_RE = re.compile(r"[a-z0-9]+")


def library_dir(workspace: Path) -> Path:
    return workspace / LIBRARY_DIR


def _doc_files(workspace: Path) -> list[Path]:
    d = library_dir(workspace)
    if not d.is_dir():
        return []
    return sorted(p for p in d.glob("*.md") if p.is_file())


def list_docs(workspace: Path) -> list[dict]:
    """Every document: id, title (first heading or stem), tags, size."""
    out = []
    for p in _doc_files(workspace):
        text = p.read_text(errors="replace")
        title = next((l[2:].strip() for l in text.splitlines() if l.startswith("# ")), p.stem)
        tags = next((l[5:].strip() for l in text.splitlines() if l.startswith("tags:")), "")
        out.append({"id": p.stem, "title": title, "tags": tags, "chars": len(text)})
    return out


def search_docs(workspace: Path, query: str) -> list[dict]:
    """Text search over titles, tags and bodies; matches ranked by hits."""
    words = set(_WORD_RE.findall(query.lower()))
    if not words:
        return []
    hits = []
    for p in _doc_files(workspace):
        text = p.read_text(errors="replace")
        hay = _WORD_RE.findall(text.lower())
        score = sum(hay.count(w) for w in words)
        if score:
            # a snippet around the first matching word
            m = re.search(r"\S*" + re.escape(sorted(words, key=len)[-1]) + r"\S*", text, re.IGNORECASE)
            snippet = text[max(0, m.start() - 60): m.end() + 60].replace("\n", " ").strip() if m else ""
            hits.append({"id": p.stem, "score": score, "snippet": snippet})
    return sorted(hits, key=lambda h: -h["score"])[:10]


def read_doc(workspace: Path, doc_id: str) -> str:
    """One document's full text; the id is the file stem (no .md, no slashes)."""
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", doc_id):
        raise ValueError(f"invalid library id {doc_id!r}")
    path = library_dir(workspace) / f"{doc_id}.md"
    if not path.is_file():
        raise ValueError(f"no library document {doc_id!r} — use library_list to see what exists")
    return path.read_text(errors="replace")


def seed_library(workspace: Path) -> None:
    """Write the built-in guides, but only when the library is empty."""
    d = library_dir(workspace)
    if d.is_dir() and any(d.glob("*.md")):
        return
    d.mkdir(parents=True, exist_ok=True)
    for doc_id, (title, tags, body) in DEFAULT_DOCS.items():
        (d / f"{doc_id}.md").write_text(f"# {title}\ntags: {tags}\n\n{body}\n")
