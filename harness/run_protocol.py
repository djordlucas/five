#!/usr/bin/env python3
"""The news-desk protocol runner (design/verification.md): a 30-minute
experiment run driven over five's HTTP API.

It creates the news-desk goal, kicks off the protocol (feeds + research
seeds, output = verified claims only), lets five run, then collects the
metrics: how many claims in the story files code-verified against cached
pages. A run with zero verified outputs is a failed run (DESIGN.md).

Usage: uv run python harness/run_protocol.py [--api http://127.0.0.1:5555]
                                            [--workspace .] [--minutes 30]
"""

import argparse
import json
import time
import urllib.request
from pathlib import Path

KICKOFF = """Run the news desk for the next {minutes} minutes.

Protocol:
1. Read the feeds and research seeds below (fetch_url caches every page you
   read under pages/).
2. Propose claims with their evidence: source URL and the exact sentence on
   that page containing every number in the claim.
3. Only write a claim to news/stories/story.md if code-verified against the
   cached page (quote present, numbers matching) — never mark your own output
   as verified. Anything else goes under "unverified".
4. Suppress duplicate claims.

Feeds: {feeds}
Research seeds: {seeds}
"""

DEFAULT_FEEDS = [
    "https://hnrss.org/frontpage",
    "https://hn.algolia.com/api/v1/search?query=ai&hitsPerPage=20",
]
DEFAULT_SEEDS = [
    "What is the current state of the war in Ukraine?",
    "What happened in AI regulation this week?",
]


def api(base: str, method: str, path: str, body: dict | None = None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(base + path, data=data, method=method,
                                 headers={"Content-Type": "application/json"})
    # A real turn with tool calls on a local 4B can take minutes; the chat
    # POST waits for the whole turn, so this timeout must be generous.
    with urllib.request.urlopen(req, timeout=1800) as res:
        return json.loads(res.read() or b"{}")


def collect_metrics(workspace: Path, api_base: str) -> dict:
    """Code-check every claim in news/stories/*.md against the cached pages."""
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
    from five.verify import Claim, check_claim, read_cached

    stories = sorted((workspace / "news" / "stories").glob("*.md")) if (workspace / "news" / "stories").is_dir() else []
    verified = unverified = failed = 0
    for story in stories:
        for line in story.read_text().splitlines():
            line = line.strip()
            if not line.startswith("- ") or "|" not in line:
                continue
            parts = [p.strip() for p in line[2:].split("|")]
            if len(parts) < 3:
                continue
            claim = Claim(text=parts[0], source=parts[1], quote=parts[2])
            page = read_cached(workspace, claim.source)
            if page is None:
                failed += 1
                continue
            result = check_claim(claim, page)
            if result.ok:
                verified += 1
            else:
                unverified += 1
    status = api(api_base, "GET", "/api/v1/status")
    return {
        "stories": [str(s) for s in stories],
        "verifiedClaims": verified,
        "unverifiedClaims": unverified,
        "unverifiableClaims": failed,
        "passed": verified > 0,
        "lastSeq": status.get("lastSeq"),
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--api", default="http://127.0.0.1:5555")
    ap.add_argument("--workspace", default=".")
    ap.add_argument("--minutes", type=int, default=30)
    ap.add_argument("--iterations", type=int, default=1)
    args = ap.parse_args()

    results = []
    for i in range(1, args.iterations + 1):
        print(f"=== iteration {i}/{args.iterations}: news desk running for {args.minutes} min …")
        api(args.api, "POST", "/api/v1/reset")
        api(args.api, "POST", "/api/v1/goals",
            {"id": "news-desk", "description": f"cover the news desk for {args.minutes} minutes with verified claims only"})
        try:
            api(args.api, "POST", "/api/v1/chat", {"text": KICKOFF.format(
                minutes=args.minutes, feeds="\n".join(f"- {f}" for f in DEFAULT_FEEDS),
                seeds="\n".join(f"- {s}" for s in DEFAULT_SEEDS))})
        except Exception as err:
            print(f"kickoff failed: {err}")
            results.append({"iteration": i, "passed": False, "error": str(err)})
            continue
        time.sleep(args.minutes * 60)
        metrics = collect_metrics(Path(args.workspace).resolve(), args.api)
        metrics["iteration"] = i
        results.append(metrics)
        print(json.dumps(metrics, indent=2))

    passed = sum(1 for r in results if r.get("passed"))
    summary = {"iterations": len(results), "passed": passed, "results": results}
    print("=== summary ===")
    print(json.dumps({k: v for k, v in summary.items() if k != "results"}, indent=2))
    raise SystemExit(0 if passed == len(results) and results else 1)


if __name__ == "__main__":
    main()
