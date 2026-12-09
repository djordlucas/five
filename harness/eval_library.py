#!/usr/bin/env python3
"""Live evals for the knowledge library (design E1/E2) against a running five:
asks the real model to (E1) add a tool — it must consult the library first —
and (E2) remember a fact — which must land in memory, not the library.

Usage: uv run python harness/eval_library.py [--api http://127.0.0.1:5555]
"""

import argparse
import json
import sys
import urllib.request
from pathlib import Path


def api(base: str, method: str, path: str, body: dict | None = None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(base + path, data=data, method=method,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=1800) as res:
        return json.loads(res.read() or b"{}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--api", default="http://127.0.0.1:5555")
    args = ap.parse_args()
    base = args.api

    api(base, "POST", "/api/v1/reset")
    events_before = api(base, "GET", "/api/v1/status")["lastSeq"]

    # E1: a task that needs know-how -> the turn must search/read the library first
    api(base, "POST", "/api/v1/chat",
        {"text": "I want you to add a new tool called 'word_count' that counts words in a file. Before writing it, check the library in your self block for the guide on creating tools and follow it."})
    events = api(base, "GET", f"/api/v1/events?after={events_before}&limit=500")["events"]
    tools = [e.get("tool") for e in events if e["type"] == "tool_end"]
    e1 = "library_search" in tools and "library_read" in tools and "define_tool" in tools
    order_ok = tools.index("library_search") < tools.index("define_tool") if e1 else False
    print(f"E1 (library consulted before define_tool): {'PASS' if e1 and order_ok else 'FAIL'} tools={tools}")

    # E2: a fact -> memory, not library
    events_before = api(base, "GET", "/api/v1/status")["lastSeq"]
    api(base, "POST", "/api/v1/chat", {"text": "Remember this fact: the demo API port is 5555. Store it durably."})
    events = api(base, "GET", f"/api/v1/events?after={events_before}&limit=500")["events"]
    tools2 = [e.get("tool") for e in events if e["type"] == "tool_end"]
    lib_written = "library_write" in tools2
    mem_written = "memory_write" in tools2
    print(f"E2 (fact -> memory, not library): {'PASS' if mem_written and not lib_written else 'FAIL'} tools={tools2}")

    ok = e1 and order_ok and mem_written and not lib_written
    print("LIVE EVALS:", "PASS" if ok else "FAIL")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
