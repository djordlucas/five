"""Verification: code checks what the model says (design/verification.md).

A claim the model produces is kept only if code — not the model — confirms
it against a page the agent actually read. The check is a pure function over
(claim, page text), unit-testable without a model; the test suite verifies
the checker, never the model.

Pages the agent read are cached under `<workspace>/pages/` (see
`fetch_url`'s cache) so verification is offline and repeatable.
"""

import hashlib
import re
from dataclasses import dataclass, field
from pathlib import Path

# Where fetched pages are cached inside the workspace.
PAGES_DIR = "pages"

_NUMBER_RE = re.compile(r"-?\d+(?:\.\d+)?")
_WORD_RE = re.compile(r"[a-z0-9]+")
# A claim is a duplicate when this share of its words already appear in an
# existing claim (code, not model memory).
DUPLICATE_WORD_SHARE = 0.8


@dataclass
class Claim:
    """What the model proposes: a claim, its source, and the exact sentence
    on that source's page that is supposed to contain it (with every number)."""

    text: str
    source: str  # URL, or workspace-relative path of the cached page
    quote: str


@dataclass
class CheckResult:
    ok: bool
    reason: str = ""
    numbers: list[str] = field(default_factory=list)


def normalize(text: str) -> str:
    return " ".join(text.split()).casefold()


def extract_numbers(text: str) -> list[str]:
    """Numbers in a text, normalized (thousands separators removed, trailing
    zeros stripped) for comparison."""
    text = re.sub(r"(?<=\d),(?=\d)", "", text)
    out = []
    for m in _NUMBER_RE.findall(text):
        f = float(m)
        out.append(str(int(f)) if f == int(f) else repr(f))
    return out


def check_claim(claim: Claim, page_text: str) -> CheckResult:
    """Pure check: the quoted sentence exists on the page, and every number
    in the claim appears in that sentence."""
    page = normalize(page_text)
    quote = normalize(claim.quote)
    if not quote:
        return CheckResult(False, "empty quote")
    if quote not in page:
        return CheckResult(False, "quote not found on the page")
    claim_numbers = set(extract_numbers(claim.text))
    quote_numbers = set(extract_numbers(claim.quote))
    missing = claim_numbers - quote_numbers
    if missing:
        return CheckResult(False, f"numbers not in the quoted sentence: {sorted(missing)}",
                           sorted(claim_numbers))
    return CheckResult(True, "verified", sorted(claim_numbers))


def is_duplicate(claim_text: str, existing: list[str], share: float = DUPLICATE_WORD_SHARE) -> bool:
    """True when `claim_text`'s words substantially match one already kept."""
    words = set(_WORD_RE.findall(normalize(claim_text)))
    if not words:
        return True
    for other in existing:
        other_words = set(_WORD_RE.findall(normalize(other)))
        if not other_words:
            continue
        overlap = len(words & other_words) / len(words | other_words)
        if overlap >= share or len(words & other_words) >= share * len(words):
            return True
    return False


# -- the page cache (workspace/pages/) --

def cache_path(workspace: Path, source: str) -> Path:
    """Deterministic cache path for a source (URL or path)."""
    digest = hashlib.sha256(source.encode()).hexdigest()[:16]
    safe = re.sub(r"[^A-Za-z0-9_.-]", "_", source)[:60].strip("_") or "page"
    return workspace / PAGES_DIR / f"{safe}-{digest}.txt"


def cache_page(workspace: Path, source: str, text: str, fetched_at: str = "") -> Path:
    path = cache_path(workspace, source)
    path.parent.mkdir(parents=True, exist_ok=True)
    header = f"source: {source}\nfetched_at: {fetched_at}\n\n" if fetched_at else f"source: {source}\n\n"
    path.write_text(header + text)
    return path


def read_cached(workspace: Path, source: str) -> str | None:
    """The cached page for a source, or None when it was never cached."""
    path = cache_path(workspace, source)
    if not path.is_file():
        return None
    return path.read_text()
