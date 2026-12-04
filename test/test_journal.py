"""The journal: append/read/resume, high-water seq, scrub."""

import sqlite3

from five.state.journal import SCRUB_KEEP_TURNS, Journal


def make(tmp_path) -> Journal:
    return Journal(sqlite3.connect(tmp_path / "journal.db", check_same_thread=False))


def test_append_after_last_seq(tmp_path) -> None:
    j = make(tmp_path)
    s1 = j.append("five", 1, "t1", "turn_start", {"text": "a"})
    s2 = j.append("five", 1, "t1:llm", "llm_response", {"promptTokens": 5}, parent_span_id="t1")
    assert s2 == s1 + 1
    assert j.last_seq() == s2
    evs = j.after(0)
    assert [e["type"] for e in evs] == ["turn_start", "llm_response"]
    assert evs[1]["parentSpan"] == "t1" and evs[1]["promptTokens"] == 5
    assert j.after(s2) == []


def test_scrub_keeps_recent_turns_and_seq_monotonic(tmp_path) -> None:
    j = make(tmp_path)
    for turn in range(SCRUB_KEEP_TURNS + 10):
        j.append("five", turn, f"t{turn}", "turn_start")
    j2 = make(tmp_path)  # reopen: scrub runs at boot
    assert j2.last_seq() > 0
    turns = {e["turn"] for e in j2.after(0, limit=10_000)}
    assert min(turns) == 9 and len(turns) == SCRUB_KEEP_TURNS + 1  # oldest turns scrubbed, seq stayed monotonic
