"""The knowledge library: storage, index sync, search, validation, seeding."""

from pathlib import Path

import pytest

from five.library import (
    DEFAULT_DOCS,
    delete_doc,
    doc_count,
    list_docs,
    read_doc,
    rebuild_index,
    search_docs,
    seed_library,
    write_doc,
)
from five.state.store import Store


@pytest.fixture()
def env(tmp_path: Path) -> tuple[Path, Store]:
    store = Store(tmp_path / "state.db")
    seed_library(tmp_path)
    rebuild_index(tmp_path, store)
    return tmp_path, store


def test_seed_once_and_index(env: tuple[Path, Store]) -> None:
    ws, store = env
    assert set(d["id"] for d in list_docs(ws)) == set(DEFAULT_DOCS)
    assert doc_count(store) == len(DEFAULT_DOCS)
    (ws / "library" / "concepts.md").write_text("# edited\n")
    seed_library(ws)  # must not overwrite
    assert read_doc(ws, "concepts").startswith("# edited")
    rebuild_index(ws, store)  # stale-key cleanup + new meta
    assert store.kv_get("library/concepts/title") == "edited"


def test_search_ranking_and_snippet(env: tuple[Path, Store]) -> None:
    ws, _ = env
    hits = search_docs(ws, "how to create a tool define_tool")
    assert hits[0]["id"] == "define-tool"
    assert hits[0]["snippet"]
    assert search_docs(ws, "") == []
    assert search_docs(ws, "zzzqqq") == []


def test_read_validation_no_traversal(env: tuple[Path, Store]) -> None:
    ws, _ = env
    assert "stdin" in read_doc(ws, "define-tool")
    for bad in ("../state.db", "a/b", "..", "X"):
        with pytest.raises(ValueError):
            read_doc(ws, bad)
    with pytest.raises(ValueError):
        read_doc(ws, "no-such-doc")


def test_write_overwrite_and_delete_sync_index(env: tuple[Path, Store]) -> None:
    ws, store = env
    with pytest.raises(ValueError):
        write_doc(ws, store, "concepts", "# mine\n")
    assert write_doc(ws, store, "concepts", "# mine\n", overwrite=True).startswith("wrote")
    assert read_doc(ws, "concepts") == "# mine\n"
    assert store.kv_get("library/concepts/title") == "mine"
    n = doc_count(store)
    assert delete_doc(ws, store, "concepts").startswith("deleted")
    assert doc_count(store) == n - 1
    assert store.kv_list("library/concepts/") == {}
    with pytest.raises(ValueError):
        write_doc(ws, store, "big", "x" * 100_001)
