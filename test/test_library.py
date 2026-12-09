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


class FakeEmbedder:
    """Deterministic vectors: one-hot per distinctive word, so cosine works."""

    def embed(self, texts: list[str]) -> list[list[float]]:
        out = []
        for t in texts:
            v = [0.0] * 8
            low = t.lower()
            for i, w in enumerate(["tool", "memory", "verif", "pasta", "port", "claim", "skill", "other"]):
                if w in low:
                    v[i] = 1.0
            if not any(v):
                v[7] = 1.0
            out.append(v)
        return out


def test_vector_search_ranks_by_embedding(tmp_path: Path) -> None:
    from five.library import index_vectors, search_docs_vector

    store = Store(tmp_path / "state.db")
    seed_library(tmp_path)
    (tmp_path / "library" / "pasta.md").write_text("# Pasta\ntags: food\n\nBoil the pasta.\n")
    assert index_vectors(tmp_path, store, FakeEmbedder()) == 5
    hits = search_docs_vector(tmp_path, store, "how do I verify a claim", FakeEmbedder())
    assert hits[0]["id"] == "verification"
    hits = search_docs_vector(tmp_path, store, "boil pasta", FakeEmbedder())
    assert hits[0]["id"] == "pasta"
    # no vectors at all -> falls back to word search
    store2 = Store(tmp_path / "state2.db")
    hits = search_docs_vector(tmp_path, store2, "verification protocol", FakeEmbedder())
    assert hits and hits[0]["id"] == "verification"


def test_write_reembeds_when_embedder_wired(tmp_path: Path) -> None:
    from five.library import index_vectors, write_doc

    store = Store(tmp_path / "state.db")
    seed_library(tmp_path)
    emb = FakeEmbedder()
    index_vectors(tmp_path, store, emb)
    write_doc(tmp_path, store, "pasta", "# Pasta\n\nBoil the pasta.\n", embedder=emb)
    assert store.kv_get("library/pasta/vec") is not None
    hits = __import__("five.library", fromlist=["search_docs_vector"]).search_docs_vector(
        tmp_path, store, "boil pasta", emb)
    assert hits[0]["id"] == "pasta"


def test_hybrid_ranking_blends_vector_and_word(tmp_path: Path) -> None:
    from five.library import search_docs_vector

    store = Store(tmp_path / "state.db")
    seed_library(tmp_path)
    (tmp_path / "library" / "pasta.md").write_text("# Pasta\ntags: food\n\nBoil the pasta.\n")
    emb = FakeEmbedder()
    __import__("five.library", fromlist=["index_vectors"]).index_vectors(tmp_path, store, emb)
    hits = search_docs_vector(tmp_path, store, "verify a claim", emb)
    assert hits[0]["id"] == "verification"


def test_prune_memory_dedups_and_caps(tmp_path: Path) -> None:
    from five.library import prune_memory

    store = Store(tmp_path / "state.db")
    for i in range(5):
        store.kv_set(f"memory/t{i}/a", "same fact")
    store.kv_set("memory/t6/b", "unique fact")
    out = prune_memory(store, keep=200)
    assert out["duplicates"] == 4
    assert len(store.kv_list("memory/")) == 2
    for i in range(250):
        store.kv_set(f"memory/x{i}/k", f"fact {i}")
    out = prune_memory(store, keep=200)
    assert out["evicted"] == 52  # 252 total - 200 kept
    assert len(store.kv_list("memory/")) == 200


def test_library_search_endpoint_query(tmp_path: Path) -> None:
    pass  # covered in test_api
