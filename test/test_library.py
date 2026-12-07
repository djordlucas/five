"""The knowledge library: list/search/read, seeding, and the builtin tools."""

from pathlib import Path

from five.library import list_docs, read_doc, search_docs, seed_library
from five.tools.registry import BUILTINS


def test_seed_writes_guides_once(tmp_path: Path) -> None:
    seed_library(tmp_path)
    ids = [d["id"] for d in list_docs(tmp_path)]
    assert "define-tool" in ids and "memory" in ids and "verification" in ids
    # Seeding again does not overwrite the person's edits.
    (tmp_path / "library" / "define-tool.md").write_text("# my own version\n")
    seed_library(tmp_path)
    assert "my own version" in read_doc(tmp_path, "define-tool")


def test_search_ranks_and_reads(tmp_path: Path) -> None:
    seed_library(tmp_path)
    (tmp_path / "library" / "cooking.md").write_text("# Pasta\ntags: food\n\nBoil water, add salt.\n")
    hits = search_docs(tmp_path, "how to create a tool")
    assert hits[0]["id"] == "define-tool"
    assert search_docs(tmp_path, "pasta boil") [0]["id"] == "cooking"
    assert search_docs(tmp_path, "") == []
    assert "stdin" in read_doc(tmp_path, "define-tool")
    try:
        read_doc(tmp_path, "../secret")
        raise AssertionError("path traversal must be refused")
    except ValueError:
        pass


def test_builtin_tools_dispatch_signature(tmp_path: Path) -> None:
    seed_library(tmp_path)
    for name in ("library_list", "library_search", "library_read"):
        impl = BUILTINS[name][1]
        args = {"query": "tool"} if name == "library_search" else ({"id": "memory"} if name == "library_read" else {})
        out = impl(args, tmp_path, None, None)
        assert isinstance(out, str) and out
