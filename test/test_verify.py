"""The verification checker — pure functions, no model (design/verification.md).
The test suite verifies the checker, never the model."""

from pathlib import Path

from five.verify import Claim, cache_page, check_claim, extract_numbers, is_duplicate, read_cached

PAGE = """Markets rallied on Tuesday. The index rose 3.5 percent to 4,120 points,
while unemployment fell to 4.1 percent. Analysts at Example Corp expected 3.4 percent.
"""


def test_verified_claim() -> None:
    claim = Claim(text="The index rose 3.5 percent to 4,120 points",
                  source="http://x", quote="The index rose 3.5 percent to 4,120 points,")
    res = check_claim(claim, PAGE)
    assert res.ok, res.reason
    assert set(res.numbers) == {"3.5", "4120"}


def test_quote_must_be_on_the_page() -> None:
    claim = Claim(text="Unemployment fell to 4.1 percent", source="http://x",
                  quote="Unemployment fell to 9.9 percent")
    res = check_claim(claim, PAGE)
    assert not res.ok and "quote not found" in res.reason


def test_numbers_must_match_the_quote() -> None:
    # 4.1 is on the page, but the quote cites a different sentence's number.
    claim = Claim(text="Unemployment fell to 4.1 percent", source="http://x",
                  quote="Analysts at Example Corp expected 3.4 percent.")
    res = check_claim(claim, PAGE)
    assert not res.ok and "4.1" in res.reason


def test_empty_quote_rejected() -> None:
    assert not check_claim(Claim(text="x", source="s", quote="  "), PAGE).ok


def test_extract_numbers_normalizes() -> None:
    assert extract_numbers("4,120 and 3.50 and 4.1") == ["4120", "3.5", "4.1"]


def test_duplicate_suppression() -> None:
    existing = ["The index rose 3.5 percent to 4,120 points on Tuesday"]
    assert is_duplicate("the index rose 3.5 percent to 4120 points", existing)
    assert not is_duplicate("unemployment fell to 4.1 percent", existing)


def test_page_cache_roundtrip(tmp_path: Path) -> None:
    path = cache_page(tmp_path, "https://example.com/a", "hello page", fetched_at="2026-01-01T00:00:00+00:00")
    assert path.parent == tmp_path / "pages"
    cached = read_cached(tmp_path, "https://example.com/a")
    assert cached is not None and "hello page" in cached
    assert read_cached(tmp_path, "https://example.com/never-fetched") is None
