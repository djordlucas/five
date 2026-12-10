"""The tool registry: built-ins plus hot-loaded workspace tools.

A workspace tool is a directory `<workspace>/.five/tools/<name>/` with a
`tool.py` entrypoint (reads JSON args on stdin, result on stdout) and a
`manifest.json` ({name, description, parameters, language, ...}). The
registry loads them at startup; self-modification (step 6) adds them at
runtime through the same path.
"""

import json
from dataclasses import dataclass, field
from pathlib import Path

import httpx

from ..llm.client import ToolSpec

# Refuse paths that escape the workspace.
def safe_workspace_path(workspace: Path, rel: str) -> Path:
    p = (workspace / rel).resolve()
    if p != workspace and workspace not in p.parents:
        raise ValueError(f"path escapes the workspace: {rel!r}")
    return p


@dataclass
class Tool:
    spec: ToolSpec
    run_impl: object  # callable(args: dict, workspace: Path) -> str, or tool dir for executor tools
    is_file_tool: bool = False
    dir: Path | None = None


def _builtin_memory_list(args: dict, workspace: Path, store=None, ctx=None) -> str:
    if store is None:
        return "(no memory store)"
    mems = store.kv_list("memory/")
    limit = int(args.get("limit", 50))
    lines = [f"- {k}: {v}" for k, v in list(mems.items())[:limit]]
    return "\n".join(lines) + (f"\n… ({len(mems) - limit} more)" if len(mems) > limit else "") or "(no memories yet)"


def _builtin_memory_search(args: dict, workspace: Path, store=None, ctx=None) -> str:
    if store is None:
        return "(no memory store)"
    query = (args.get("query") or "").lower()
    if not query:
        raise ValueError("query is required")
    hits = {k: v for k, v in store.kv_list("memory/").items() if query in k.lower() or query in v.lower()}
    lines = [f"- {k}: {v}" for k, v in list(hits.items())[:50]]
    return "\n".join(lines) or "(no matching memories)"


def _builtin_list_files(args: dict, workspace: Path, store=None, ctx=None) -> str:
    rel = args.get("path", "")
    p = safe_workspace_path(workspace, rel) if rel else workspace
    if not p.is_dir():
        raise ValueError(f"not a directory: {rel!r}")
    out = []
    for child in sorted(p.rglob("*")):
        if ".five" in child.relative_to(workspace).parts:
            continue
        out.append(("d " if child.is_dir() else "f ") + str(child.relative_to(workspace)))
    return "\n".join(out[:500]) or "(empty)"


def _builtin_read_file(args: dict, workspace: Path, store=None, ctx=None) -> str:
    rel = args.get("path", "")
    if not rel:
        raise ValueError("path is required")
    p = safe_workspace_path(workspace, rel)
    if not p.is_file():
        raise ValueError(f"no such file: {rel!r}")
    data = p.read_bytes()
    text = data.decode(errors="replace")
    limit = int(args.get("limit", 2000))
    lines = text.splitlines()
    return "\n".join(lines[:limit]) + (f"\n… ({len(lines) - limit} more lines)" if len(lines) > limit else "")


async def _builtin_fetch_url(args: dict, workspace: Path, store=None, ctx=None) -> str:
    url = args.get("url", "")
    if not url.startswith(("http://", "https://")):
        raise ValueError("url must be http(s)")
    async with httpx.AsyncClient(timeout=30.0, follow_redirects=True) as client:
        res = await client.get(url, headers={"user-agent": "five/0.1"})
        res.raise_for_status()
        # Cache the full page in the workspace so verification (verify.py) is
        # offline and repeatable; the model sees the capped text.
        from ..verify import cache_page
        from ..state.journal import utcnow

        cache_page(workspace, url, res.text, fetched_at=utcnow())
        return res.text[:20000]


async def _builtin_define_tool(args: dict, workspace: Path, store=None, ctx=None) -> str:
    """Stage + trial a new tool; a human approves it before it goes live."""
    if ctx is None or getattr(ctx, "selfmod", None) is None:
        raise ValueError("self-modification is not wired")
    return await ctx.selfmod.define_tool(args)


def _builtin_library_list(args: dict, workspace: Path, store=None, ctx=None) -> str:
    from ..library import list_docs

    docs = list_docs(workspace)
    if not docs:
        return "(the library is empty)"
    return "\n".join(f"- {d['id']}: {d['title']} [{d['tags']}] ({d['chars']} chars)" for d in docs)


def _builtin_library_search(args: dict, workspace: Path, store=None, ctx=None) -> str:
    from ..library import search_docs, search_docs_vector

    query = str(args.get("query") or "").strip()
    if not query:
        raise ValueError("query is required")
    embedder = getattr(ctx, "embedder", None) if ctx is not None else None
    if embedder is not None and store is not None:
        hits = search_docs_vector(workspace, store, query, embedder)
    else:
        hits = search_docs(workspace, query)
    if not hits:
        return "(no matches)"
    lines = []
    for h in hits:
        line = f"- {h['id']} (score {h['score']})"
        if h["snippet"]:
            line += f": {h['snippet']}"
        lines.append(line)
    return "\n".join(lines)


def _builtin_library_read(args: dict, workspace: Path, store=None, ctx=None) -> str:
    from ..library import read_doc

    doc_id = str(args.get("id") or "").strip()
    if not doc_id:
        raise ValueError("id is required")
    return read_doc(workspace, doc_id)


def _builtin_library_write(args: dict, workspace: Path, store=None, ctx=None) -> str:
    from ..library import write_doc

    if store is None:
        raise ValueError("no store wired")
    doc_id = str(args.get("id") or "").strip()
    content = str(args.get("content") or "")
    if not doc_id:
        raise ValueError("id is required")
    if not content:
        raise ValueError("content is required")
    embedder = getattr(ctx, "embedder", None) if ctx is not None else None
    return write_doc(workspace, store, doc_id, content, overwrite=bool(args.get("overwrite", False)), embedder=embedder)


def _builtin_library_delete(args: dict, workspace: Path, store=None, ctx=None) -> str:
    from ..library import delete_doc

    if store is None:
        raise ValueError("no store wired")
    doc_id = str(args.get("id") or "").strip()
    if not doc_id:
        raise ValueError("id is required")
    return delete_doc(workspace, store, doc_id)


def _builtin_memory_write(args: dict, workspace: Path, store=None, ctx=None) -> str:
    """Store one durable fact under memory/. Facts go here, not the library."""
    if store is None:
        raise ValueError("no store wired")
    fact = str(args.get("fact") or "").strip()
    if not fact:
        raise ValueError("fact is required")
    if len(fact) > 4000:
        raise ValueError("a fact is at most 4000 characters")
    import re as _re

    from ..state.journal import utcnow

    slug = _re.sub(r"[^a-z0-9]+", "-", fact.lower())[:40].strip("-") or "fact"
    key = f"memory/{utcnow()}/{slug}"
    store.kv_set(key, fact)
    return f"saved {key}"


BUILTINS: dict[str, tuple[ToolSpec, object]] = {
    "library_list": (
        ToolSpec("library_list", "List the knowledge library (long-form guides in library/): id, title, tags, size. Facts live in memory_*, not here.",
                 {"type": "object", "properties": {}, "required": []}),
        _builtin_library_list,
    ),
    "library_search": (
        ToolSpec("library_search", "Search the knowledge library (vector when embeddings are configured, else word match); ranked ids with snippets. Read one with library_read.",
                 {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]}),
        _builtin_library_search,
    ),
    "library_read": (
        ToolSpec("library_read", "Read one library document in full by id (from library_list / library_search). Output is capped like any tool result.",
                 {"type": "object", "properties": {"id": {"type": "string"}}, "required": ["id"]}),
        _builtin_library_read,
    ),
    "library_write": (
        ToolSpec("library_write", "Write a library document (markdown) by id. Refuses to overwrite unless overwrite=true. For long-form know-how — facts belong in memory.",
                 {"type": "object", "properties": {"id": {"type": "string"}, "content": {"type": "string"},
                                 "overwrite": {"type": "boolean"}}, "required": ["id", "content"]}),
        _builtin_library_write,
    ),
    "library_delete": (
        ToolSpec("library_delete", "Delete a library document by id.",
                 {"type": "object", "properties": {"id": {"type": "string"}}, "required": ["id"]}),
        _builtin_library_delete,
    ),
    "memory_write": (
        ToolSpec("memory_write", "Store one durable fact in long-term memory (kv memory/*). Facts go here, not the library.",
                 {"type": "object", "properties": {"fact": {"type": "string"}}, "required": ["fact"]}),
        _builtin_memory_write,
    ),
    "memory_list": (
        ToolSpec("memory_list", "List durable memories and facts persisted by compaction/reflection (most recent keys first).",
                 {"type": "object", "properties": {"limit": {"type": "integer"}}, "required": []}),
        _builtin_memory_list,
    ),
    "memory_search": (
        ToolSpec("memory_search", "Search durable memories and facts by text.",
                 {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]}),
        _builtin_memory_search,
    ),
    "define_tool": (
        ToolSpec("define_tool", "Define a new tool (Python source + manifest). It is trialed in a workspace copy, then needs human approval before it is callable.",
                 {"type": "object",
                  "properties": {"name": {"type": "string"}, "source": {"type": "string"},
                                 "description": {"type": "string"}, "test_input": {"type": "object"},
                                 "requirements": {"type": "string"}},
                  "required": ["name", "source"]}),
        _builtin_define_tool,
    ),
    "list_files": (
        ToolSpec("list_files", "List workspace files under a path (dotfiles and .five are hidden).",
                 {"type": "object", "properties": {"path": {"type": "string"}}, "required": []}),
        _builtin_list_files,
    ),
    "read_file": (
        ToolSpec("read_file", "Read a workspace file (text), optionally the first `limit` lines.",
                 {"type": "object", "properties": {"path": {"type": "string"}, "limit": {"type": "integer"}},
                  "required": ["path"]}),
        _builtin_read_file,
    ),
    "fetch_url": (
        ToolSpec("fetch_url", "Fetch a http(s) URL as text (host-side; tool containers have no network).",
                 {"type": "object", "properties": {"url": {"type": "string"}}, "required": ["url"]}),
        _builtin_fetch_url,
    ),
}


@dataclass
class ToolRegistry:
    workspace: Path
    store: object | None = None  # Store (kv access for the memory tools)
    selfmod: object | None = None  # SelfModification (define_tool)
    tools: dict[str, Tool] = field(default_factory=dict)

    def __post_init__(self) -> None:
        for name, (spec, impl) in BUILTINS.items():
            self.tools[name] = Tool(spec=spec, run_impl=impl)
        self.reload_workspace_tools()

    def reload_workspace_tools(self) -> None:
        """Hot-load `<workspace>/.five/tools/*/manifest.json`."""
        root = self.workspace / ".five" / "tools"
        for d in sorted(root.glob("*/")) if root.is_dir() else []:
            manifest = d / "manifest.json"
            if not manifest.is_file():
                continue
            m = json.loads(manifest.read_text())
            self.tools[m["name"]] = Tool(
                spec=ToolSpec(m["name"], m.get("description", ""), m.get("parameters", {"type": "object"})),
                run_impl=None, is_file_tool=True, dir=d,
            )

    def specs(self) -> list[ToolSpec]:
        return [t.spec for t in self.tools.values()]

    def get(self, name: str) -> Tool | None:
        return self.tools.get(name)
