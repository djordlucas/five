#!/usr/bin/env python3
"""Discovery measurement: does the real model consult the library on tool-
and fact-tasks, and does it keep facts out of the library? Runs a few tasks
and reports per-task tool usage (design evals E1/E2, live).

Usage: uv run python harness/eval_discovery.py [--api http://127.0.0.1:5555]
"""

import argparse
import json
import sys
import urllib.request

TASKS = [
    ("tool", "Add a tool called 'line_count' that counts lines in a file. Check the library in your self block for the guide on creating tools first."),
    ("fact", "Remember: the demo API port is 5555. Store it durably."),
    ("fact2", "Note for later: the workspace root is /workspace. Save it as a durable fact."),
    ("tool2", "Add a tool called 'json_pretty' that pretty-prints JSON files. Follow the library guide for new tools."),
]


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

    results = []
    for kind, text in TASKS:
        before = api(base, "GET", "/api/v1/status")["lastSeq"]
        api(base, "POST", "/api/v1/chat", {"text": text})
        events = api(base, "GET", f"/api/v1/events?after={before}&limit=500")["events"]
        tools = [e.get("tool") for e in events if e["type"] == "tool_end"]
        results.append({
            "kind": kind,
            "library_search": "library_search" in tools,
            "library_read": "library_read" in tools,
            "library_write": "library_write" in tools,
            "memory_write": "memory_write" in tools,
            "define_tool": "define_tool" in tools,
        })
        print(json.dumps(results[-1]))

    tool_tasks = [r for r in results if r["kind"].startswith("tool")]
    fact_tasks = [r for r in results if r["kind"].startswith("fact")]
    discovery = sum(r["library_search"] or r["library_read"] for r in tool_tasks) / max(1, len(tool_tasks))
    boundary = sum(r["memory_write"] and not r["library_write"] for r in fact_tasks) / max(1, len(fact_tasks))
    print(json.dumps({"libraryDiscoveryRate": round(discovery, 2), "factBoundaryRate": round(boundary, 2)}))
    ok = discovery >= 0.5 and boundary == 1.0
    print("DISCOVERY EVAL:", "PASS" if ok else "FAIL")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
